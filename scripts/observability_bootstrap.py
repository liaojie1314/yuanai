"""为自建观测栈初始化桶和 GlitchTip 项目，凭据只保存在本地配置文件。"""

import argparse
import json
import os
import re
import subprocess
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / ".codex/observability/config.env"


def read_config() -> dict[str, str]:
    """读取脚本生成的受限配置，不加载用户项目环境变量。"""
    return dict(line.split("=", 1) for line in CONFIG.read_text().splitlines() if "=" in line)


def docker_command(values: dict[str, str], *arguments: str) -> subprocess.CompletedProcess[str]:
    """固定到启动器检查过的本机端点，环境里的context不能改变初始化目标。"""
    endpoint = values["OBS_DOCKER_ENDPOINT"]
    if re.match(r"^(unix:///|npipe:////\./pipe/)", endpoint) is None:
        raise RuntimeError("只允许本机 Docker")
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in {"DOCKER_CONTEXT", "DOCKER_HOST", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"}
    }
    return subprocess.run(
        ["docker", "--host", endpoint, *arguments],
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )


def require_owned_service(values: dict[str, str], service: str) -> None:
    """初始化前检查服务仍属于当前观测栈。"""
    name = f"yuanai-observability-{service}-1"
    container = json.loads(docker_command(values, "inspect", name).stdout)[0]
    if container["Config"]["Labels"].get("org.yuanai.observability") != values["OBS_RUN_ID"]:
        raise RuntimeError("拒绝初始化不属于当前观测栈的服务")


def initialize_bucket(values: dict[str, str]) -> None:
    """创建仅属于观测服务的事件桶，不枚举或修改其他桶。"""
    require_owned_service(values, "telemetry-minio")
    client = boto3.client(
        "s3",
        endpoint_url="http://127.0.0.1:19008",
        aws_access_key_id="observability",
        aws_secret_access_key=values["OBS_MINIO_PASSWORD"],
        region_name="us-east-1",
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}, proxies={}),
    )
    try:
        client.head_bucket(Bucket="langfuse")
    except ClientError as error:
        if error.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
            raise
        client.create_bucket(Bucket="langfuse")
    client.close()


def sentry_public_key(value: object) -> str:
    """把 GlitchTip 的 UUID 公钥规范为 Sentry SDK 接受的 32 位十六进制。"""
    public_key = str(value).replace("-", "").lower()
    if re.fullmatch(r"[0-9a-f]{32}", public_key) is None:
        raise RuntimeError("GlitchTip 返回了无效的项目公钥")
    return public_key


def initialize_glitchtip(values: dict[str, str]) -> None:
    """通过容器内 Django 管理接口创建合成项目，返回值只含本地摄入公钥。"""
    require_owned_service(values, "glitchtip")
    code = """
import json, os
from django.contrib.auth import get_user_model
from django.apps import apps
Organization = apps.get_model('organizations_ext', 'Organization')
OrganizationUser = apps.get_model('organizations_ext', 'OrganizationUser')
Project = apps.get_model('projects', 'Project')
ProjectKey = apps.get_model('projects', 'ProjectKey')
User = get_user_model()
user, created = User.objects.get_or_create(email='observability@example.invalid',
    defaults={'is_staff':True, 'is_superuser':True})
if created:
    user.set_password(os.environ['OBS_ADMIN_PASSWORD'])
    user.save()
organization, _ = Organization.objects.get_or_create(slug='yuanai-local',
    defaults={'name':'YuanAI Local'})
OrganizationUser.objects.get_or_create(organization=organization, user=user, defaults={'role':0})
project, _ = Project.objects.get_or_create(organization=organization, slug='yuanai-local',
    defaults={'name':'YuanAI Local', 'platform':'python-fastapi'})
key = ProjectKey.objects.filter(project=project).first()
if key is None: key = ProjectKey.objects.create(project=project)
print(json.dumps({'project_id':project.id, 'public_key':str(key.public_key)}))
"""
    command = [
        "compose",
        "-p",
        "yuanai-observability",
        "--env-file",
        str(CONFIG),
        "-f",
        str(ROOT / "docker-compose.observability.yml"),
        "exec",
        "-T",
        "glitchtip",
        "python",
        "manage.py",
        "shell",
        "-c",
        code,
    ]
    result = docker_command(values, *command)
    data = json.loads(result.stdout.strip().splitlines()[-1])
    public_key = sentry_public_key(data["public_key"])
    dsn = f"http://{public_key}@127.0.0.1:3003/{data['project_id']}"
    target = CONFIG.parent / "glitchtip.json"
    target.write_text(json.dumps({**data, "public_key": public_key, "dsn": dsn}, indent=2) + "\n")
    os.chmod(target, 0o600)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--bucket", action="store_true")
    group.add_argument("--glitchtip", action="store_true")
    args = parser.parse_args()
    config = read_config()
    if args.bucket:
        initialize_bucket(config)
    else:
        initialize_glitchtip(config)
