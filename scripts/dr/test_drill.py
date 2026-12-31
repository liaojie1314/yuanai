"""隔离边界在接触 Docker 或业务数据之前拒绝不属于本轮的目标。"""

import asyncio
import json
import subprocess

import drill
import pytest
from drill import LABEL, Resources, require_local_docker, require_owned, run

RUN_ID = "yuanai-dr-123456abcdef"


@pytest.mark.parametrize(
    "name,labels",
    [
        ("yuanai-postgres-1", {LABEL: RUN_ID}),
        (f"{RUN_ID}-redis", {}),
        (f"{RUN_ID}-redis", {LABEL: "yuanai-dr-aaaaaaaaaaaa"}),
    ],
)
def test_unowned_resources_are_rejected(name: str, labels: dict[str, str]) -> None:
    """名字碰巧相同或只有标签都不足以授权删除。"""
    with pytest.raises(RuntimeError, match="拒绝操作"):
        require_owned(RUN_ID, name, labels)


def test_owned_resource_is_accepted() -> None:
    """本轮随机前缀与标签同时一致才通过。"""
    require_owned(RUN_ID, f"{RUN_ID}-postgres", {LABEL: RUN_ID})


@pytest.mark.parametrize("endpoint", ["tcp://localhost:2375", "ssh://production", "https://host"])
def test_remote_docker_is_rejected(endpoint: str) -> None:
    """即使目标主机看起来本地，也不接受可重定向到生产的远程 Docker 协议。"""
    with pytest.raises(RuntimeError, match="本机 Docker"):
        require_local_docker(endpoint)


def test_cleanup_rechecks_live_labels_before_removing(monkeypatch: pytest.MonkeyPatch) -> None:
    """资源被替换后清理必须拒绝，不能凭进程内名字直接 rm。"""
    resources = Resources.__new__(Resources)
    resources.run_id = RUN_ID
    resources.owned = [("container", f"{RUN_ID}-redis")]
    resources.results = {}
    commands: list[tuple[str, ...]] = []

    def docker(*args: str) -> str:
        commands.append(args)
        return json.dumps([{"Config": {"Labels": {LABEL: "foreign"}}}])

    monkeypatch.setattr(resources, "docker", docker)
    with pytest.raises(RuntimeError, match="未清理"):
        resources.cleanup()
    assert len(commands) == 1
    assert commands[0][1] == "inspect"
    assert resources.results["cleanup_errors"]


def test_external_target_is_rejected_before_any_docker_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """旧脚本 PG_CONTAINER 的调用方式默认失败，不能意外演练业务实例。"""
    monkeypatch.setenv("PG_CONTAINER", "business-postgres")
    with pytest.raises(RuntimeError, match="拒绝外部演练目标"):
        asyncio.run(run("pitr"))


def test_context_wins_over_local_host_and_remote_context_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """DOCKER_CONTEXT 优先级更高，不能用本地 DOCKER_HOST 掩盖远程上下文。"""
    monkeypatch.setattr(drill, "ROOT", tmp_path)
    monkeypatch.setenv("DOCKER_HOST", "unix:///var/run/docker.sock")
    monkeypatch.setenv("DOCKER_CONTEXT", "production")

    def execute(args, **kwargs):
        return subprocess.CompletedProcess(
            args, 0, json.dumps([{"Endpoints": {"docker": {"Host": "ssh://production"}}}]), ""
        )

    monkeypatch.setattr(subprocess, "run", execute)
    with pytest.raises(RuntimeError, match="本机 Docker"):
        Resources()


def test_docker_commands_and_readiness_pin_the_checked_endpoint(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """检查后切换context和host也不能改变命令与就绪检查的目标。"""
    monkeypatch.setattr(drill, "ROOT", tmp_path)
    monkeypatch.setenv("DOCKER_CONTEXT", "local-fixture")
    monkeypatch.setenv("DOCKER_HOST", "ssh://ignored-by-context")
    commands = []

    def execute(args, **kwargs):
        commands.append((args, kwargs.get("env", {})))
        output = (
            json.dumps([{"Endpoints": {"docker": {"Host": "unix:///tmp/dr-docker.sock"}}}])
            if "context" in args
            else "ok"
        )
        return subprocess.CompletedProcess(args, 0, output, "")

    monkeypatch.setattr(subprocess, "run", execute)
    resources = Resources()
    monkeypatch.setenv("DOCKER_CONTEXT", "production")
    monkeypatch.setenv("DOCKER_HOST", "ssh://production")
    resources.docker("version")
    asyncio.run(resources.ready("fixture", ["true"]))
    operational = [(args, env) for args, env in commands if "context" not in args]
    assert len(operational) == 2
    for args, env in operational:
        assert args[:3] == ["docker", "--host", "unix:///tmp/dr-docker.sock"]
        assert "DOCKER_CONTEXT" not in env and "DOCKER_HOST" not in env
