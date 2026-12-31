"""在自动创建并标记的本地容器中恢复合成数据，绝不接受现有服务作为演练目标。"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from types import FrameType

    from botocore.client import BaseClient

ROOT = Path(__file__).resolve().parents[2]
LABEL = "org.yuanai.dr-run"
IMAGES = {
    "postgres": "pgvector/pgvector:0.8.6-pg16-bookworm@sha256:"
    "ccc6e83d6e35e931dc7c5def2022729d5a6c370318d099181995567ff1fb4d6b",
    "redis": "redis:7.4.9-alpine@sha256:"
    "6ab0b6e7381779332f97b8ca76193e45b0756f38d4c0dcda72dbb3c32061ab99",
    "minio": "minio/minio:RELEASE.2025-09-07T16-13-09Z@sha256:"
    "14cea493d9a34af32f524e538b8346cf79f3321eff8e708c1e2960462bd8936e",
}


def require_owned(run_id: str, name: str, labels: dict[str, str]) -> None:
    """名字与不可变标签必须同时匹配，缺少任一证据都拒绝破坏性操作。"""
    if (
        re.fullmatch(r"yuanai-dr-[0-9a-f]{12}", run_id) is None
        or not name.startswith(f"{run_id}-")
        or labels.get(LABEL) != run_id
    ):
        raise RuntimeError("拒绝操作：资源不属于本次隔离演练")


def require_local_docker(endpoint: str) -> None:
    """只允许本机 Docker socket，避免误用远程生产 Docker context。"""
    if not endpoint.startswith(("unix:///", "npipe:////./pipe/")):
        raise RuntimeError("隔离演练只允许本机 Docker socket")


class Resources:
    """记录本轮创建的资源，并在使用或清理前重新核验 Docker 标签。"""

    def __init__(self) -> None:
        self._docker_env = {
            key: value
            for key, value in os.environ.items()
            if key not in {"DOCKER_CONTEXT", "DOCKER_HOST", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"}
        }
        selected_context = os.environ.get("DOCKER_CONTEXT")
        endpoint = os.environ.get("DOCKER_HOST")
        # CLI 的 context 优先于 host；解析一次之后所有命令固定到同一本机 socket。
        if selected_context or not endpoint:
            command = ["docker", "context", "inspect"]
            if selected_context:
                command.append(selected_context)
            result = subprocess.run(
                command,
                env=self._docker_env,
                capture_output=True,
                text=True,
                check=True,
                timeout=10,
            )
            endpoint = json.loads(result.stdout)[0]["Endpoints"]["docker"]["Host"]
        require_local_docker(endpoint)
        self._endpoint = endpoint
        self.run_id = f"yuanai-dr-{secrets.token_hex(6)}"
        self.directory = ROOT / ".codex" / "dr-drills" / self.run_id
        self.directory.mkdir(parents=True, mode=0o700)
        self.owned: list[tuple[str, str]] = []
        self.password = secrets.token_hex(24)
        self.database = self.run_id.replace("-", "_")
        self.results: dict[str, object] = {
            "run_id": self.run_id,
            "started_at": datetime.now(UTC).isoformat(),
            "scope": "isolated synthetic data; local Docker only",
            "images": IMAGES,
            "drills": {},
        }

    def _execute_docker(
        self, *args: str, timeout: float = 60, input_text: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        """普通操作和健康检查共用已固定端点，运行中环境切换无法改写目标。"""
        return subprocess.run(
            ["docker", "--host", self._endpoint, *args],
            env=self._docker_env,
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def docker(self, *args: str, timeout: float = 60, input_text: str | None = None) -> str:
        """执行有界 Docker 命令；诊断文本只写本轮本地目录。"""
        result = self._execute_docker(*args, timeout=timeout, input_text=input_text)
        if result.returncode:
            message = result.stderr.replace(self.password, "[redacted]")
            with (self.directory / "errors.log").open("a") as log:
                log.write(f"docker {args[0]} exited {result.returncode}\n{message}\n")
            raise RuntimeError(f"docker {args[0]} 失败，详见本轮 errors.log")
        return result.stdout.strip()

    def check(self, kind: str, name: str) -> None:
        """破坏性操作前从 Docker 回读标签，不能仅相信进程内清单。"""
        if (kind, name) not in self.owned:
            raise RuntimeError("拒绝操作：资源未在本轮创建清单中")
        inspected = json.loads(self.docker(kind, "inspect", name))[0]
        labels = (
            inspected["Config"].get("Labels", {})
            if kind == "container"
            else inspected.get("Labels", {})
        )
        require_owned(self.run_id, name, labels or {})

    def remember(self, kind: str, name: str) -> str:
        """保存不含凭据的资源清单，失败后仍能精确识别遗留对象。"""
        self.owned.append((kind, name))
        (self.directory / "resources.json").write_text(
            json.dumps({"run_id": self.run_id, "created": self.owned}, indent=2) + "\n"
        )
        return name

    def volume(self, suffix: str) -> str:
        """创建带本轮标签的新卷；随机名字不允许复用已有卷。"""
        name = f"{self.run_id}-{suffix}"
        existing = self.docker(
            "volume", "ls", "--filter", f"name=^{name}$", "--format", "{{.Name}}"
        )
        if existing:
            raise RuntimeError("隔离卷名已存在，拒绝复用")
        self.docker("volume", "create", "--label", f"{LABEL}={self.run_id}", name)
        return self.remember("volume", name)

    def container(self, suffix: str, image: str, args: list[str], command: list[str]) -> str:
        """先登记再启动；启动失败时 finally 仍能清理本轮容器。"""
        name = f"{self.run_id}-{suffix}"
        self.docker(
            "container",
            "create",
            "--pull=never",
            "--name",
            name,
            "--label",
            f"{LABEL}={self.run_id}",
            "--network",
            "bridge",
            *args,
            image,
            *command,
        )
        self.remember("container", name)
        self.docker("container", "start", name)
        return name

    def port(self, name: str, container_port: int) -> int:
        """只返回 Docker 为本轮容器分配的环回端口。"""
        self.check("container", name)
        inspected = json.loads(self.docker("container", "inspect", name))[0]
        binding = inspected["NetworkSettings"]["Ports"][f"{container_port}/tcp"][0]
        if binding["HostIp"] != "127.0.0.1":
            raise RuntimeError("演练服务必须只绑定环回地址")
        return int(binding["HostPort"])

    def sql(self, name: str, statement: str, database: str | None = None) -> str:
        """只在本轮 PostgreSQL 容器中执行演练 SQL。"""
        self.check("container", name)
        return self.docker(
            "exec",
            "-i",
            name,
            "psql",
            "-X",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "dr_owner",
            "-d",
            database or self.database,
            "-At",
            input_text=statement,
        )

    async def ready(self, name: str, command: list[str], timeout: float = 60) -> None:
        """等待明确健康结果；超时直接失败，不把循环结束当作就绪。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            result = self._execute_docker("exec", name, *command, timeout=5)
            if result.returncode == 0:
                return
            await asyncio.sleep(0.25)
        raise TimeoutError(f"演练服务 {name} 未在 {timeout} 秒内就绪")

    def cleanup(self) -> None:
        """只删除本轮创建且标签仍匹配的容器和卷，不执行 prune 或 FLUSH 共享服务。"""
        errors = []
        for kind, name in reversed(self.owned):
            try:
                self.check(kind, name)
                if kind == "container":
                    self.docker("container", "rm", "-f", name)
                else:
                    self.docker("volume", "rm", name)
            except (RuntimeError, subprocess.TimeoutExpired) as exc:
                errors.append(f"{name}: {type(exc).__name__}")
        self.results["cleanup_errors"] = errors
        if errors:
            self.results["passed"] = False
            raise RuntimeError("有演练资源未清理，资源清单已保留；未触碰不匹配资源")


async def postgres(resources: Resources) -> tuple[str, int, str, str]:
    """建立新 PostgreSQL 实例并为本轮基础备份启用 WAL 归档。"""
    data, archive, backup = (resources.volume(x) for x in ("pg-data", "wal", "backup"))
    # Docker 的自动发布端口在重启后会变化；提前选择环回端口，重启后地址保持一致。
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        pg_port = reserved.getsockname()[1]
    name = resources.container(
        "postgres",
        IMAGES["postgres"],
        [
            "-p",
            f"127.0.0.1:{pg_port}:5432",
            "-e",
            f"POSTGRES_PASSWORD={resources.password}",
            "-e",
            "POSTGRES_USER=dr_owner",
            "-e",
            f"POSTGRES_DB={resources.database}",
            "-v",
            f"{data}:/var/lib/postgresql/data",
            "-v",
            f"{archive}:/wal_archive",
            "-v",
            f"{backup}:/wal_backup",
            "--entrypoint",
            "bash",
        ],
        [
            "-c",
            'chown postgres:postgres /wal_archive /wal_backup && exec docker-entrypoint.sh "$@"',
            "--",
            "postgres",
            "-c",
            "archive_mode=on",
            "-c",
            "wal_level=replica",
            "-c",
            "archive_command=test ! -f /wal_archive/%f && cp %p /wal_archive/%f",
        ],
    )
    await resources.ready(name, ["pg_isready", "-U", "dr_owner", "-d", resources.database])
    return name, resources.port(name, 5432), archive, backup


def configure_app(resources: Resources, pg_port: int, redis_port: int) -> str:
    """应用模块导入前用新容器地址覆盖环境；从不读取业务凭据。"""
    url = f"postgresql+asyncpg://dr_owner:{resources.password}@127.0.0.1:{pg_port}/{resources.database}"
    os.environ.update(
        {
            "DATABASE_URL": url,
            "REDIS_URL": f"redis://127.0.0.1:{redis_port}/0",
            "JWT_SECRET_KEY": secrets.token_hex(32),
            "EXECUTION_NODE_ENCRYPTION_KEY": secrets.token_hex(32),
            "STORAGE_BACKEND": "local",
            "LOCAL_UPLOADS_DIR": str(resources.directory / "uploads"),
            "OTEL_EXPORTER_OTLP_ENDPOINT": "",
            "SENTRY_DSN": "",
            "DEBUG": "false",
        }
    )
    for key in list(os.environ):
        if key.endswith("_API_KEY") or key.lower() in {
            "all_proxy",
            "http_proxy",
            "https_proxy",
            "pythonpath",
        }:
            os.environ.pop(key, None)
    sys.path.insert(0, str(ROOT / "backend"))
    return url


async def pitr(
    resources: Resources, source: str, archive: str, backup: str, url: str
) -> dict[str, object]:
    """恢复到灾难事务之前，重算审计链并断言已确认事务存在、灾难事务不存在。"""
    from sqlalchemy import make_url, select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core.database import AsyncSessionLocal, engine
    from app.models.audit import AuditEvent
    from app.services.governance.audit_service import record, verify_chain

    async def append(action: str) -> None:
        async with AsyncSessionLocal() as db:
            await record(db, action=action, resource_type="dr", resource_id=resources.run_id)
            await db.commit()

    await append("dr.base")
    backup_started = time.monotonic()
    resources.docker(
        "exec",
        "--user",
        "postgres",
        "-e",
        f"PGPASSWORD={resources.password}",
        source,
        "pg_basebackup",
        "-h",
        "127.0.0.1",
        "-U",
        "dr_owner",
        "-D",
        "/wal_backup/base",
        "-Fp",
        "-X",
        "stream",
        "-c",
        "fast",
        timeout=180,
    )
    backup_seconds = time.monotonic() - backup_started
    await append("dr.acknowledged")
    target = resources.sql(source, "SELECT clock_timestamp()::text;")
    await asyncio.sleep(0.1)
    await append("dr.disaster")
    wal_file = resources.sql(source, "SELECT pg_walfile_name(pg_current_wal_lsn());")
    resources.sql(source, "SELECT pg_switch_wal();")
    await resources.ready(source, ["test", "-s", f"/wal_archive/{wal_file}"])
    await engine.dispose()
    failure_started = time.monotonic()
    resources.check("container", source)
    resources.docker("container", "stop", "-t", "10", source)
    restored_data = resources.volume("pg-restored")
    restored = resources.container(
        "pitr-restored",
        IMAGES["postgres"],
        [
            "-p",
            "127.0.0.1::5432",
            "-e",
            f"POSTGRES_PASSWORD={resources.password}",
            "-e",
            f"DR_RECOVERY_TARGET={target}",
            "-v",
            f"{restored_data}:/var/lib/postgresql/data",
            "-v",
            f"{archive}:/wal_archive:ro",
            "-v",
            f"{backup}:/wal_backup:ro",
            "--entrypoint",
            "bash",
        ],
        [
            "-ceu",
            "cp -a /wal_backup/base/. /var/lib/postgresql/data/\n"
            "chown -R postgres:postgres /var/lib/postgresql/data\n"
            "chmod 700 /var/lib/postgresql/data\n"
            "printf \"restore_command = 'cp /wal_archive/%%f %%p'\\nrecovery_target_time = '%s'\\n"
            'recovery_target_action = \'promote\'\\n" "$DR_RECOVERY_TARGET" '
            ">> /var/lib/postgresql/data/postgresql.auto.conf\n"
            "touch /var/lib/postgresql/data/recovery.signal\nexec docker-entrypoint.sh postgres",
        ],
    )
    await resources.ready(restored, ["pg_isready", "-U", "dr_owner", "-d", resources.database])
    deadline = time.monotonic() + 30
    while resources.sql(restored, "SELECT pg_is_in_recovery();") != "f":
        if time.monotonic() > deadline:
            raise TimeoutError("PITR 未达到目标时间或未提升为可写实例")
        await asyncio.sleep(0.2)
    restored_url = (
        make_url(url).set(port=resources.port(restored, 5432)).render_as_string(hide_password=False)
    )
    recovered_engine = create_async_engine(restored_url)
    try:
        async with async_sessionmaker(recovered_engine)() as db:
            events = list((await db.scalars(select(AuditEvent).order_by(AuditEvent.id))).all())
            assert [row.action for row in events] == ["dr.base", "dr.acknowledged"]
            assert await verify_chain(db)
            lag = (datetime.fromisoformat(target) - events[-1].occurred_at).total_seconds()
    finally:
        await recovered_engine.dispose()
    rto = time.monotonic() - failure_started
    resources.docker("container", "start", source)
    await resources.ready(source, ["pg_isready", "-U", "dr_owner", "-d", resources.database])
    return {
        "passed": True,
        "base_backup_seconds": round(backup_seconds, 3),
        "rto_seconds": round(rto, 3),
        "rpo_seconds": round(lag, 6),
        "rpo_definition": "target time minus last restored acknowledged audit event timestamp",
        "lost_acknowledged_events": 0,
        "restored_events": 2,
        "disaster_events": 0,
        "target_time": target,
        "audit_chain_valid": True,
        "archived_wal": wal_file,
    }


async def redis_loss(resources: Resources, redis_name: str) -> dict[str, object]:
    """清空独立 Redis 的全部库，再调用真实 RecoveryWorker 从 PostgreSQL 幂等重建队列。"""
    from redis.asyncio import Redis
    from sqlalchemy import select

    from app.core.database import AsyncSessionLocal
    from app.core.redis import redis_client
    from app.models.agent_run import AgentEvent, AgentRun, AgentRunStatus
    from app.models.assistant import Assistant
    from app.models.tenant import Tenant
    from app.models.user import User
    from app.services.agent.queue import AgentQueue
    from app.workers.recovery_worker import RecoveryWorker

    async with AsyncSessionLocal() as db:
        tenant = Tenant(
            name="dr synthetic tenant", namespace=secrets.token_hex(16), kind="personal"
        )
        db.add(tenant)
        await db.flush()
        user = User(
            tenant_id=tenant.id,
            email=f"{resources.run_id}@example.invalid",
            username=resources.run_id,
            hashed_password="dr-disabled-login",
        )
        db.add(user)
        await db.flush()
        assistant = Assistant(
            tenant_id=tenant.id,
            user_id=user.id,
            name="dr synthetic assistant",
            default_model="dr-synthetic",
        )
        db.add(assistant)
        await db.flush()
        runs = [
            AgentRun(
                tenant_id=tenant.id,
                user_id=user.id,
                assistant_id=assistant.id,
                goal="synthetic recovery fixture",
                model="dr-synthetic",
                status=status,
            )
            for status in (
                AgentRunStatus.running,
                AgentRunStatus.queued,
                AgentRunStatus.succeeded,
                AgentRunStatus.cancelled,
            )
        ]
        db.add_all(runs)
        await db.flush()
        for run in runs:
            db.add(
                AgentEvent(
                    run_id=run.id, sequence=1, event_type="run.created", payload={"synthetic": True}
                )
            )
        await db.commit()
        expected = {run.id for run in runs[:2]}
        owner_id = user.id
        before_ids = {run.id for run in runs}
    queue = AgentQueue(redis_client)
    for run_id in expected:
        assert await queue.enqueue(owner_id, run_id)
    assert await queue.dequeue() is not None
    other_db = Redis.from_url(f"redis://127.0.0.1:{resources.port(redis_name, 6379)}/15")
    await other_db.set("dr-loss-proof", "synthetic")
    resources.check("container", redis_name)
    failure_started = time.monotonic()
    await redis_client.flushall()
    assert await redis_client.dbsize() == 0
    assert await other_db.dbsize() == 0
    await other_db.aclose()
    recovered = await RecoveryWorker().recover_once()
    assert recovered == 2
    assert await RecoveryWorker().recover_once() == 0
    queued = set()
    for _ in range(2):
        item = await queue.dequeue()
        assert item is not None and item.tenant_id == owner_id
        queued.add(item.run_id)
    assert queued == expected
    assert await queue.dequeue() is None
    async with AsyncSessionLocal() as db:
        after = list((await db.scalars(select(AgentRun))).all())
        assert {run.id for run in after} == before_ids
        assert all(
            run.status == AgentRunStatus.queued and run.recovery_attempts == 1
            for run in after
            if run.id in expected
        )
        events = list((await db.scalars(select(AgentEvent))).all())
        assert len(events) == 4 and all(event.payload == {"synthetic": True} for event in events)
    return {
        "passed": True,
        "rto_seconds": round(time.monotonic() - failure_started, 3),
        "rpo_seconds": 0,
        "rpo_definition": "no acknowledged PostgreSQL Run or event was lost",
        "runs_preserved": 4,
        "events_preserved": 4,
        "requeued": recovered,
        "duplicate_recovery": 0,
        "completed_and_cancelled_excluded": True,
        "redis_databases_cleared": [0, 15],
    }


def object_restore(client: BaseClient, bucket: str) -> dict[str, object]:
    """删除当前对象后把旧版本复制为新的当前版本，并校验正文及历史版本均保留。"""
    from botocore.exceptions import ClientError

    client.create_bucket(Bucket=bucket)
    client.put_bucket_versioning(Bucket=bucket, VersioningConfiguration={"Status": "Enabled"})
    good_at = time.time()
    first = client.put_object(Bucket=bucket, Key="fixture.txt", Body=b"synthetic approved version")
    second = client.put_object(Bucket=bucket, Key="fixture.txt", Body=b"synthetic corrupt version")
    assert first["VersionId"] != second["VersionId"]
    lost = client.delete_object(Bucket=bucket, Key="fixture.txt")
    assert lost["DeleteMarker"]
    failure_started = time.monotonic()
    failure_time = time.time()
    try:
        client.get_object(Bucket=bucket, Key="fixture.txt")
    except ClientError as exc:
        assert exc.response["ResponseMetadata"]["HTTPStatusCode"] == 404
    else:
        raise AssertionError("删除标记未使当前版本不可读")
    restored = client.copy_object(
        Bucket=bucket,
        Key="fixture.txt",
        CopySource={"Bucket": bucket, "Key": "fixture.txt", "VersionId": first["VersionId"]},
    )
    current = client.get_object(Bucket=bucket, Key="fixture.txt")
    body = current["Body"].read()
    assert body == b"synthetic approved version"
    assert current["VersionId"] == restored["VersionId"] != first["VersionId"]
    versions = client.list_object_versions(Bucket=bucket, Prefix="fixture.txt")
    assert {first["VersionId"], second["VersionId"], restored["VersionId"]} <= {
        entry["VersionId"] for entry in versions["Versions"]
    }
    assert lost["VersionId"] in {entry["VersionId"] for entry in versions["DeleteMarkers"]}
    return {
        "passed": True,
        "rto_seconds": round(time.monotonic() - failure_started, 3),
        "rpo_seconds": round(failure_time - good_at, 6),
        "rpo_definition": "time from last approved object write to simulated object loss",
        "sha256": hashlib.sha256(body).hexdigest(),
        "current_version_restored": True,
        "old_versions_preserved": True,
        "delete_marker_preserved": True,
    }


def verify_archive(events: list[dict[str, object]], count: int, head_hash: str) -> bool:
    """以外部清单中的条数和链尾为锚点，验证完整归档，拒绝篡改、重排与截断。"""
    from app.services.governance.audit_service import GENESIS_HASH, hash_event

    if not events or len(events) != count:
        return False
    previous = GENESIS_HASH
    previous_id = 0
    for event in events:
        fields = {key: value for key, value in event.items() if key not in {"id", "hash"}}
        if (
            event["id"] <= previous_id
            or fields["prev_hash"] != previous
            or hash_event(fields) != event["hash"]
        ):
            return False
        previous, previous_id = event["hash"], event["id"]
    return previous == head_hash


async def audit_archive(
    resources: Resources, client: BaseClient, bucket: str, source: str, url: str
) -> dict[str, object]:
    """归档真实审计记录，取回后导入全新数据库，再经应用 verify_chain 对账。"""
    from sqlalchemy import select, text
    from sqlalchemy.exc import SQLAlchemyError
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core.database import AsyncSessionLocal
    from app.models.audit import AuditEvent
    from app.services.governance.audit_service import canonical_fields, record, verify_chain

    async with AsyncSessionLocal() as db:
        rows = list((await db.scalars(select(AuditEvent).order_by(AuditEvent.id))).all())
        assert rows and await verify_chain(db)
        events = [
            {
                "id": row.id,
                "hash": row.hash,
                **canonical_fields(
                    prev_hash=row.prev_hash,
                    action=row.action,
                    actor_user_id=str(row.actor_user_id) if row.actor_user_id else None,
                    actor_role=row.actor_role,
                    hash_version=row.hash_version,
                    tenant_id=str(row.tenant_id) if row.tenant_id else None,
                    resource_type=row.resource_type,
                    resource_id=row.resource_id,
                    outcome=row.outcome,
                    detail=row.detail,
                    occurred_at=row.occurred_at.isoformat(),
                ),
            }
            for row in rows
        ]
    raw = json.dumps(events, sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(raw).hexdigest()
    count, head = len(events), events[-1]["hash"]
    client.put_object(Bucket=bucket, Key="audit.json.gz", Body=gzip.compress(raw))
    failure_started = time.monotonic()
    downloaded = gzip.decompress(
        client.get_object(Bucket=bucket, Key="audit.json.gz")["Body"].read()
    )
    assert hashlib.sha256(downloaded).hexdigest() == digest
    restored = json.loads(downloaded)
    assert verify_archive(restored, count, head)
    altered = json.loads(downloaded)
    altered[-1]["detail"] = {"tampered": True}
    assert not verify_archive(altered, count, head)
    assert not verify_archive(restored[:-1], count, head)
    assert not verify_archive(list(reversed(restored)), count, head)
    restore_db = f"{resources.database}_archive"
    resources.sql(source, f'CREATE DATABASE "{restore_db}";', database="postgres")
    restore_url = url.rsplit("/", 1)[0] + f"/{restore_db}"
    with (resources.directory / "archive-restore-migration.log").open("w") as log:
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=ROOT / "backend",
            env={**os.environ, "DATABASE_URL": restore_url},
            check=True,
            stdout=log,
            stderr=subprocess.STDOUT,
            timeout=120,
        )
    restore_engine = create_async_engine(restore_url)
    try:
        async with async_sessionmaker(restore_engine)() as db:
            for event in restored:
                fields = dict(event)
                fields["occurred_at"] = datetime.fromisoformat(fields["occurred_at"])
                for key in ("actor_user_id", "tenant_id"):
                    fields[key] = uuid.UUID(fields[key]) if fields[key] else None
                db.add(AuditEvent(**fields))
            await db.commit()
            await db.execute(
                text(
                    "SELECT setval(pg_get_serial_sequence('audit_events', 'id'), "
                    "(SELECT MAX(id) FROM audit_events), true)"
                )
            )
            recovered = list((await db.scalars(select(AuditEvent).order_by(AuditEvent.id))).all())
            assert len(recovered) == count and recovered[-1].hash == head
            assert await verify_chain(db)
            checks = {"update_blocked": False, "delete_blocked": False, "append_succeeded": False}
            resources.results["audit_restore_checks"] = checks
            for key, statement in (
                ("update_blocked", "UPDATE audit_events SET outcome='denied' WHERE id=:id"),
                ("delete_blocked", "DELETE FROM audit_events WHERE id=:id"),
            ):
                transaction = await db.begin_nested()
                try:
                    await db.execute(text(statement), {"id": recovered[0].id})
                except SQLAlchemyError as error:
                    checks[key] = "append-only" in str(error)
                finally:
                    await transaction.rollback()
            try:
                async with db.begin_nested():
                    await record(db, action="dr.restore.continue", resource_type="dr")
            except SQLAlchemyError:
                pass
            else:
                checks["append_succeeded"] = True
            assert all(checks.values()), "恢复后的审计必须仍可追加且拒绝 UPDATE/DELETE"
            await db.commit()
            assert await verify_chain(db)
            continued_id = await db.scalar(
                select(AuditEvent.id).order_by(AuditEvent.id.desc()).limit(1)
            )
            assert continued_id == events[-1]["id"] + 1
    finally:
        await restore_engine.dispose()
    return {
        "passed": True,
        "rto_seconds": round(time.monotonic() - failure_started, 3),
        "rpo_seconds": 0,
        "rpo_definition": "all audit events present at archive creation restored",
        "restored_events": count,
        "archive_sha256": digest,
        "chain_head": head,
        "tampering_rejected": True,
        "truncation_rejected": True,
        "reordering_rejected": True,
        "worm_or_merkle_claimed": False,
        "continued_event_id": continued_id,
        **checks,
    }


async def run(only: str) -> None:
    """准备新实例、迁移、执行恢复断言，并始终尝试清理本轮资源。"""
    if any(
        os.environ.get(key)
        for key in ("PG_CONTAINER", "DR_DATABASE_URL", "DR_REDIS_URL", "DR_MINIO_ENDPOINT")
    ):
        raise RuntimeError("拒绝外部演练目标；本命令只使用自动创建的新容器")
    resources = Resources()
    try:
        for image in IMAGES.values():
            resources.docker("image", "inspect", image)
        source, pg_port, archive, backup = await postgres(resources)
        redis_name = resources.container(
            "redis",
            IMAGES["redis"],
            ["-p", "127.0.0.1::6379"],
            ["redis-server", "--save", "", "--appendonly", "no"],
        )
        await resources.ready(redis_name, ["redis-cli", "ping"])
        url = configure_app(resources, pg_port, resources.port(redis_name, 6379))
        with (resources.directory / "migration.log").open("w") as log:
            subprocess.run(
                [sys.executable, "-m", "alembic", "upgrade", "head"],
                cwd=ROOT / "backend",
                check=True,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=120,
            )
        results = resources.results["drills"]
        if only in {"all", "pitr"}:
            results["pitr"] = await pitr(resources, source, archive, backup, url)
            print("PITR：时间点、已确认记录、灾难记录排除与审计链断言通过", flush=True)
        if only in {"all", "redis-loss"}:
            results["redis_loss"] = await redis_loss(resources, redis_name)
            print("Redis 全丢失：数据库记录保留、队列恢复和幂等断言通过", flush=True)
        if only in {"all", "object-versions", "audit"}:
            import boto3
            from botocore.config import Config

            data = resources.volume("minio-data")
            minio = resources.container(
                "minio",
                IMAGES["minio"],
                [
                    "-p",
                    "127.0.0.1::9000",
                    "-e",
                    "MINIO_ROOT_USER=dr_owner",
                    "-e",
                    f"MINIO_ROOT_PASSWORD={resources.password}",
                    "-v",
                    f"{data}:/data",
                ],
                ["server", "/data"],
            )
            await resources.ready(
                minio, ["curl", "-fsS", "http://127.0.0.1:9000/minio/health/live"]
            )
            client = boto3.client(
                "s3",
                endpoint_url=f"http://127.0.0.1:{resources.port(minio, 9000)}",
                aws_access_key_id="dr_owner",
                aws_secret_access_key=resources.password,
                region_name="us-east-1",
                config=Config(
                    signature_version="s3v4",
                    s3={"addressing_style": "path"},
                    retries={"max_attempts": 2},
                ),
            )
            bucket = resources.run_id
            if only in {"all", "object-versions"}:
                results["object_versions"] = object_restore(client, bucket)
                print("对象版本：当前对象已恢复，旧版本与删除标记保留", flush=True)
            else:
                client.create_bucket(Bucket=bucket)
            if only in {"all", "audit"}:
                from app.core.database import AsyncSessionLocal
                from app.services.governance.audit_service import record

                async with AsyncSessionLocal() as db:
                    for index in range(3):
                        await record(
                            db, action="dr.archive", resource_type="dr", resource_id=str(index)
                        )
                    await db.commit()
                results["audit_archive"] = await audit_archive(
                    resources, client, bucket, source, url
                )
                print("审计归档：下载与新库恢复校验通过，篡改/截断/重排被拒绝", flush=True)
            client.close()
        resources.results["passed"] = True
    except BaseException as exc:
        resources.results["passed"] = False
        resources.results["failure_type"] = type(exc).__name__
        raise
    finally:
        if "app.core.database" in sys.modules:
            from app.core.database import engine
            from app.core.redis import redis_client

            await engine.dispose()
            await redis_client.aclose()
        try:
            resources.cleanup()
        finally:
            resources.results["finished_at"] = datetime.now(UTC).isoformat()
            report = resources.directory / "report.json"
            report.write_text(json.dumps(resources.results, ensure_ascii=False, indent=2) + "\n")
            uploads = resources.directory / "uploads"
            if uploads.exists() and not uploads.is_symlink():
                shutil.rmtree(uploads)
            print(f"演练报告：{report}", flush=True)


def handle_stop(_number: int, _frame: FrameType | None) -> None:
    """正常终止也走 finally 的标签核验和资源清理。"""
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, handle_stop)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--only", choices=["all", "pitr", "redis-loss", "object-versions", "audit"], default="all"
    )
    arguments = parser.parse_args([arg for arg in sys.argv[1:] if arg != "--"])
    asyncio.run(run(arguments.only))
