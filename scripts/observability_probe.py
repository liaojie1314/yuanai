"""在观测栈的新建数据库中驱动真实 API/Worker，模型与工具使用无外部副作用的合成实现。"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
from observability_bootstrap import CONFIG, ROOT, docker_command, read_config, require_owned_service
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

if TYPE_CHECKING:
    from app.services.ai_service import ModelEvent
    from app.tools.registry import ToolRegistry

MODEL = "observability-local-model"
CANARY = "private-observability-canary"
API = "http://127.0.0.1:8108"
ALERT_PORT = 19100
ALERT_PATH = "/yuanai-alerts"
ALERT_NAME = "YuanAIProbeAlert"
ALERT_RECEIVER = "yuanai-local-webhook"
ALERT_URL = f"http://host.docker.internal:{ALERT_PORT}{ALERT_PATH}"


def configure(environment: dict[str, str]) -> None:
    """子进程只接受本轮隔离数据库，所有真实供应商凭据被显式覆盖为空。"""
    global MODEL
    if re.fullmatch(r"[0-9a-f]{12}", environment.get("OBS_PROBE_ID", "")) is None:
        raise RuntimeError("缺少隔离探针标识")
    expected = f"yuanai_probe_{environment['OBS_PROBE_ID']}"
    if not environment["DATABASE_URL"].endswith(f"@127.0.0.1:15438/{expected}"):
        raise RuntimeError("拒绝非隔离探针数据库")
    if not environment["REDIS_URL"].endswith("@127.0.0.1:16388/2"):
        raise RuntimeError("拒绝非隔离探针 Redis 库")
    MODEL = f"observability-local-{environment['OBS_PROBE_ID']}"
    os.environ.update(environment)
    for key in (
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "DEEPSEEK_API_KEY",
        "AGNES_API_KEY",
        "ASSEMBLYAI_API_KEY",
        "ELEVENLABS_API_KEY",
        "ACE_STEP_API_KEY",
        "HF_TOKEN",
        "BRAVE_API_KEY",
        "TAVILY_API_KEY",
    ):
        os.environ[key] = ""
    for key in (
        "ALL_PROXY",
        "all_proxy",
        "HTTP_PROXY",
        "http_proxy",
        "HTTPS_PROXY",
        "https_proxy",
        "PYTHONPATH",
    ):
        os.environ.pop(key, None)
    sys.path.insert(0, str(ROOT / "backend"))


def synthetic_runtime() -> None:
    """显式本地模型经过 ai_service 入口，保留真实策略、预算、执行和持久化路径。"""
    from app.services import ai_service
    from app.services.governance import model_registry_service

    model_registry_service.AVAILABLE_MODELS = [
        *model_registry_service.AVAILABLE_MODELS,
        {"id": MODEL, "context_length": 1024},
    ]
    calls = 0

    async def stream(
        _model: str,
        _messages: list[dict[str, object]],
        _tools: list[dict[str, object]],
        *,
        enable_thinking: bool = False,
        max_output_tokens: int | None = None,
    ) -> AsyncGenerator[ModelEvent, None]:
        nonlocal calls
        if max_output_tokens is not None and max_output_tokens < 16:
            raise ValueError("合成输出超出真实预算预留")
        calls += 1
        tool_requested = calls % 3 in {1, 2}
        if tool_requested:
            yield ai_service.ToolCallStart(tool_call_id="probe-call", name="approval_probe")
            yield ai_service.ToolCallArgumentsDelta(
                tool_call_id="probe-call", args_chunk=json.dumps({"text": CANARY})
            )
            yield ai_service.ToolCallEnd(tool_call_id="probe-call")
        else:
            yield ai_service.ContentDelta(token=CANARY)
        yield ai_service.UsageDelta(input_tokens=64, output_tokens=16, total_tokens=80)
        yield ai_service.ModelCompleted(finish_reason="tool_calls" if tool_requested else "stop")

    ai_service.stream_agent = stream


def registry() -> ToolRegistry:
    """审批动作只回显合成数据，不读写用户文件或调用外部服务。"""
    from app.tools.contracts import ToolRisk, ToolSpec
    from app.tools.registry import ToolRegistry

    tools = ToolRegistry()
    tools.register(
        ToolSpec(
            name="approval_probe",
            description="本地合成审批工具",
            input_schema={
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
            risk_level=ToolRisk.external_side_effect,
            execution_location="cloud",
            data_region="local",
        ),
        lambda args, _context: {"echo": args["text"]},
    )
    return tools


def child(mode: str, path: Path) -> None:
    """各模式在独立进程中启动，证明队列上下文和指标可跨进程传播。"""
    environment = json.loads(path.read_text())
    configure(environment)
    synthetic_runtime()
    if mode == "api":
        import uvicorn

        from app.main import app

        @app.get("/__observability_probe")
        def identity() -> dict[str, str]:
            return {"probe_id": environment["OBS_PROBE_ID"]}

        @app.get("/__observability_error")
        def error() -> None:
            raise ValueError(CANARY)

        uvicorn.run(app, host="0.0.0.0", port=8108, log_level="warning")
    elif mode == "agent-worker":
        from app.observability.tracing import setup_errors
        from app.workers import agent_worker

        agent_worker.build_phase6_registry = registry
        setup_errors()
        asyncio.run(agent_worker.main())
    else:
        from app.workers import recovery_worker

        asyncio.run(recovery_worker.main())


async def wait_for[Result](check: Callable[[], Awaitable[Result]], timeout: float = 90) -> Result:
    """持续执行真实状态断言，超时即失败，不把服务启动或请求受理等同于完成。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = await check()
            if result:
                return result
        except (httpx.HTTPError, OSError, ValueError):
            pass
        await asyncio.sleep(0.5)
    raise TimeoutError("观测探针未在时限内满足状态断言")


async def start_alert_sink(received: list[dict[str, object]]) -> asyncio.Server:
    """在本机端口接收 Grafana webhook，验证告警接收器真实投递而非只检查规则加载。"""

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            request_line = await reader.readline()
            headers: dict[str, str] = {}
            while True:
                line = await reader.readline()
                if line in (b"\r\n", b"\n", b""):
                    break
                key, separator, value = line.decode("latin-1").partition(":")
                if separator:
                    headers[key.strip().lower()] = value.strip()
            length = int(headers.get("content-length", "0"))
            body = await reader.readexactly(length) if length else b""
            if request_line.startswith(f"POST {ALERT_PATH} ".encode()):
                payload = json.loads(body.decode("utf-8"))
                if isinstance(payload, dict):
                    received.append(payload)
                response = b"HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n"
            else:
                response = (
                    b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                )
            writer.write(response)
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    return await asyncio.start_server(handle, "0.0.0.0", ALERT_PORT)


def error_events(values: dict[str, str]) -> dict[str, object]:
    """从本轮观测容器回读异常行，只返回数量与脱敏断言。"""
    require_owned_service(values, "glitchtip")
    check = (
        "from django.apps import apps; import json; "
        "M=apps.get_model('issue_events','IssueEvent'); "
        "rows=list(M.objects.values('type','title','data')); "
        "print(json.dumps({'count':len(rows),'canary_absent':'"
        + CANARY
        + "' not in json.dumps(rows,default=str)}))"
    )
    result = docker_command(
        values,
        "exec",
        "yuanai-observability-glitchtip-1",
        "python",
        "manage.py",
        "shell",
        "-c",
        check,
    )
    return json.loads(result.stdout.strip().splitlines()[-1])


async def main() -> None:
    """构造合成账户、执行预算等待与审批、回读实际 trace/指标/异常，并清理本轮进程与数据库。"""
    values = read_config()
    sentry_dsn = json.loads((CONFIG.parent / "glitchtip.json").read_text())["dsn"]
    require_owned_service(values, "telemetry-postgres")
    require_owned_service(values, "telemetry-redis")
    for port in (8108, ALERT_PORT):
        with socket.socket() as port_check:
            port_check.bind(("0.0.0.0", port))
    probe_id = secrets.token_hex(6)
    database = f"yuanai_probe_{probe_id}"
    folder = CONFIG.parent / f"probe-{probe_id}"
    folder.mkdir(mode=0o700)
    admin_url = f"postgresql+asyncpg://observability:{values['OBS_POSTGRES_PASSWORD']}@127.0.0.1:15438/postgres"
    admin = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    environment = {
        "OBS_PROBE_ID": probe_id,
        "DATABASE_URL": admin_url.rsplit("/", 1)[0] + f"/{database}",
        "REDIS_URL": f"redis://:{values['OBS_REDIS_PASSWORD']}@127.0.0.1:16388/2",
        "JWT_SECRET_KEY": secrets.token_hex(32),
        "EXECUTION_NODE_ENCRYPTION_KEY": secrets.token_hex(32),
        "SECRET_STORE_ENCRYPTION_KEY": secrets.token_hex(32),
        "DEBUG": "false",
        "AGENT_ENABLED": "true",
        "STORAGE_BACKEND": "local",
        "LOCAL_UPLOADS_DIR": str(folder / "uploads"),
        "OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:4318",
        "SENTRY_DSN": sentry_dsn,
    }
    env_path = folder / "environment.json"
    report: dict[str, object] = {
        "probe_id": probe_id,
        "scope": "local synthetic model and tool; real API, PostgreSQL, Redis and worker processes",
    }
    processes = []
    logs = []
    database_created = False
    redis_owned = False
    alert_server: asyncio.Server | None = None
    alert_messages: list[dict[str, object]] = []
    probe_redis = Redis.from_url(environment["REDIS_URL"], decode_responses=True)
    try:
        alert_server = await start_alert_sink(alert_messages)
        redis_owned = bool(
            await probe_redis.eval(
                "if redis.call('DBSIZE') ~= 0 then return 0 end "
                "redis.call('SET', KEYS[1], ARGV[1]); return 1",
                1,
                "observability:probe-owner",
                probe_id,
            )
        )
        if not redis_owned:
            raise RuntimeError("隔离 Redis 库已有数据，拒绝覆盖")
        async with admin.connect() as connection:
            await connection.execute(text(f'CREATE DATABASE "{database}"'))
        database_created = True
        configure(environment)
        with env_path.open("x") as environment_file:
            env_path.chmod(0o600)
            environment_file.write(json.dumps(environment))
        with (folder / "migration.log").open("w") as log:
            subprocess.run(
                [sys.executable, "-m", "alembic", "upgrade", "head"],
                cwd=ROOT / "backend",
                check=True,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=120,
            )
        from sqlalchemy import select

        from app.core.database import AsyncSessionLocal, engine
        from app.core.security import create_access_token
        from app.models import Assistant, User
        from app.models.agent_run import AgentModelCall, AgentRun
        from app.models.model_config import ModelConfig, ModelPrice
        from app.models.tenant import Tenant

        async with AsyncSessionLocal() as db:
            tenant = Tenant(
                name="observability probe", namespace=secrets.token_hex(16), kind="personal"
            )
            db.add(tenant)
            await db.flush()
            user = User(
                tenant_id=tenant.id,
                email="probe@example.invalid",
                username="observability-probe",
                hashed_password="no-password-login",
            )
            db.add(user)
            await db.flush()
            assistant = Assistant(
                user_id=user.id,
                tenant_id=tenant.id,
                name="observability probe",
                default_model=MODEL,
            )
            db.add(assistant)
            db.add(ModelConfig(model_key=MODEL, data_region="local"))
            db.add(
                ModelPrice(
                    model_key=MODEL,
                    prices={"input": 1.0, "output": 1.0},
                    effective_from=datetime.now(UTC) - timedelta(minutes=1),
                )
            )
            await db.commit()
            token = create_access_token(str(user.id))
            assistant_id = str(assistant.id)
        await engine.dispose()
        for mode in ("api", "agent-worker", "recovery-worker"):
            log = (folder / f"{mode}.log").open("w")
            logs.append(log)
            processes.append(
                subprocess.Popen(
                    [sys.executable, __file__, "--mode", mode, "--env-file", str(env_path)],
                    cwd=ROOT / "backend",
                    stdout=log,
                    stderr=subprocess.STDOUT,
                )
            )
        report["pids"] = [process.pid for process in processes]
        async with httpx.AsyncClient(timeout=10, trust_env=False) as client:

            async def api_ready() -> bool:
                response = await client.get(f"{API}/__observability_probe")
                return response.status_code == 200 and response.json().get("probe_id") == probe_id

            await wait_for(api_ready)
            headers = {"Authorization": f"Bearer {token}"}
            response = await client.put(
                f"{API}/api/v1/me/budgets", headers=headers, json={"monthlyTokenLimit": 0}
            )
            assert response.status_code == 200
            runs = []
            run_states = {}
            report["run_states"] = run_states
            for index in range(2):
                created = await client.post(
                    f"{API}/api/v1/agent/runs",
                    headers=headers,
                    json={"assistantId": assistant_id, "goal": CANARY, "model": MODEL},
                )
                assert created.status_code == 202, f"run admission returned {created.status_code}"
                run_id = created.json()["id"]
                runs.append(run_id)

                async def run_status(status: str, current_run_id: str = run_id):
                    response = await client.get(
                        f"{API}/api/v1/agent/runs/{current_run_id}", headers=headers
                    )
                    data = response.json()
                    assert "traceContext" not in data
                    state = {"status": data.get("status"), "error_code": data.get("errorCode")}
                    if run_states.get(current_run_id) != state:
                        run_states[current_run_id] = state
                        print(f"Run 状态：{state}", flush=True)
                    if data.get("status") in {"failed", "cancelled"}:
                        raise AssertionError(f"Run 未完成：{state}")
                    return (
                        data if response.status_code == 200 and data["status"] == status else None
                    )

                if index == 0:
                    await wait_for(lambda: run_status("waiting_budget"))
                    async with AsyncSessionLocal() as db:
                        calls_before = list((await db.scalars(select(AgentModelCall))).all())
                        assert not calls_before
                    response = await client.put(
                        f"{API}/api/v1/me/budgets",
                        headers=headers,
                        json={"monthlyTokenLimit": None},
                    )
                    assert response.status_code == 200
                    report["budget_wait"] = {
                        "waiting_before_provider": True,
                        "calls_while_blocked": 0,
                        "cleared_through_user_api": True,
                    }
                await wait_for(lambda: run_status("waiting_approval"))
                approvals = await client.get(f"{API}/api/v1/agent/approvals", headers=headers)
                approval = next(
                    item
                    for item in approvals.json()
                    if item["runId"] == run_id and item["status"] == "pending"
                )
                response = await client.post(
                    f"{API}/api/v1/agent/approvals/{approval['id']}",
                    headers=headers,
                    json={"decision": "approve"},
                )
                assert response.status_code == 200
                await wait_for(lambda: run_status("succeeded"))
                print(f"合成Run {index + 1}：预算闸/审批/独立Worker完成", flush=True)
            async with AsyncSessionLocal() as db:
                model_calls = list((await db.scalars(select(AgentModelCall))).all())
                completed = list((await db.scalars(select(AgentRun))).all())
                assert len(model_calls) == 6 and all(call.settled for call in model_calls)
                assert all(
                    run.reserved_tokens == 0 and run.reserved_cost_cny == 0 for run in completed
                )
                total_cost = sum((call.cost_cny for call in model_calls), Decimal("0"))
                traces = [run.trace_context.split("-")[1] for run in completed]
                report["trace_ids"] = traces
                report["model"] = MODEL
                report["billing"] = {
                    "settled_model_calls": 6,
                    "tokens": sum(call.tokens for call in model_calls),
                    "cny": str(total_cost),
                    "reservations_zero": True,
                }
            auth = (values["OBS_LANGFUSE_PUBLIC_KEY"], values["OBS_LANGFUSE_SECRET_KEY"])
            langfuse_base = f"http://127.0.0.1:{values.get('OBS_LANGFUSE_PORT', '3001')}"
            prometheus_base = f"http://127.0.0.1:{values.get('OBS_PROMETHEUS_PORT', '9090')}"
            captured = []
            for trace_id in traces:

                async def complete_trace(current_trace_id: str = trace_id):
                    response = await client.get(
                        f"{langfuse_base}/api/public/traces/{current_trace_id}", auth=auth
                    )
                    if response.status_code != 200:
                        return None
                    data = response.json()
                    names = {item["name"] for item in data.get("observations", [])}
                    if (
                        not {
                            "agent.run",
                            "model.call",
                            "tool.execute",
                            "approval.wait",
                            "worker.execute",
                        }
                        <= names
                    ):
                        return None
                    assert CANARY not in response.text
                    return {
                        "trace_id": current_trace_id,
                        "names": sorted(names),
                        "observations": len(data["observations"]),
                        "canary_absent": True,
                    }

                captured.append(await wait_for(complete_trace))
            report["langfuse"] = captured

            async def prometheus_query(expression):
                response = await client.get(
                    f"{prometheus_base}/api/v1/query", params={"query": expression}
                )
                response.raise_for_status()
                return response.json()["data"]["result"]

            async def metrics_ready():
                cost = await prometheus_query(
                    f'sum(agent_estimated_cost_usd_total{{model="{MODEL}"}})'
                )
                return cost if cost and float(cost[0]["value"][1]) > 0 else None

            cost_metric = await wait_for(metrics_ready)
            assert math.isclose(
                float(cost_metric[0]["value"][1]),
                float(total_cost / Decimal("7.2")),
                rel_tol=1e-6,
                abs_tol=1e-9,
            )
            targets = (await client.get(f"{prometheus_base}/api/v1/targets")).json()["data"][
                "activeTargets"
            ]
            assert len(targets) == 4 and all(target["health"] == "up" for target in targets)
            report["prometheus"] = {
                "targets_up": [target["labels"]["job"] for target in targets],
                "cost_matches_ledger": True,
                "runs": await prometheus_query(
                    f'sum(agent_runs_total{{model="{MODEL}",status="succeeded"}})'
                ),
                "http": await prometheus_query("sum(http_server_request_duration_seconds_count)"),
                "postgres": await prometheus_query("pg_up"),
                "redis": await prometheus_query("redis_up"),
            }
            for dashboard in (
                "yuanai-agent-overview",
                "yuanai-cost-governance",
                "yuanai-http-api",
                "yuanai-queues-infrastructure",
                "yuanai-runbooks",
            ):
                response = await client.get(
                    f"http://127.0.0.1:3002/api/dashboards/uid/{dashboard}",
                    auth=("admin", values["OBS_ADMIN_PASSWORD"]),
                )
                assert response.status_code == 200
            grafana_auth = ("admin", values["OBS_ADMIN_PASSWORD"])
            alerts = await client.get(
                "http://127.0.0.1:3002/api/v1/provisioning/alert-rules",
                auth=grafana_auth,
            )
            assert alerts.status_code == 200 and len(alerts.json()) == 5
            contact_points = await client.get(
                "http://127.0.0.1:3002/api/v1/provisioning/contact-points",
                auth=grafana_auth,
            )
            assert contact_points.status_code == 200
            contact_point = next(
                (item for item in contact_points.json() if item.get("name") == ALERT_RECEIVER),
                None,
            )
            assert contact_point is not None
            assert contact_point.get("type") == "webhook"
            settings = contact_point.get("settings")
            assert isinstance(settings, dict)
            assert settings.get("url") == ALERT_URL and settings.get("httpMethod") == "POST"
            policy = await client.get(
                "http://127.0.0.1:3002/api/v1/provisioning/policies",
                auth=grafana_auth,
            )
            assert policy.status_code == 200 and policy.json().get("receiver") == ALERT_RECEIVER
            tested = await client.post(
                "http://127.0.0.1:3002/api/alertmanager/grafana/config/api/v1/receivers/test",
                auth=grafana_auth,
                json={
                    "receivers": [
                        {
                            "name": ALERT_RECEIVER,
                            "grafana_managed_receiver_configs": [
                                {
                                    "name": ALERT_RECEIVER,
                                    "type": "webhook",
                                    "settings": {"url": ALERT_URL, "httpMethod": "POST"},
                                    "secureSettings": {},
                                }
                            ],
                        }
                    ],
                    "alert": {
                        "labels": {
                            "alertname": ALERT_NAME,
                            "severity": "warning",
                            "service": "yuanai",
                        },
                        "annotations": {"summary": "observability probe synthetic alert"},
                    },
                },
            )
            assert tested.status_code == 200, f"告警接收器测试返回 {tested.status_code}"
            tested_body = tested.json()
            receiver_statuses = [
                receiver_config.get("status")
                for receiver in tested_body.get("receivers", [])
                for receiver_config in receiver.get("grafana_managed_receiver_configs", [])
            ]
            assert receiver_statuses == ["ok"], f"告警接收器测试状态：{receiver_statuses}"

            async def alert_delivered() -> dict[str, object] | None:
                for message in alert_messages:
                    alerts_value = message.get("alerts")
                    if not isinstance(alerts_value, list):
                        continue
                    for alert in alerts_value:
                        if not isinstance(alert, dict):
                            continue
                        labels = alert.get("labels")
                        if isinstance(labels, dict) and labels.get("alertname") == ALERT_NAME:
                            return message
                return None

            notification = await wait_for(alert_delivered, timeout=30)
            assert notification.get("status") == "firing"
            report["grafana"] = {
                "dashboards": 5,
                "alert_rules": 5,
                "runbooks_provisioned": True,
                "alert_notification": {
                    "contact_point": ALERT_RECEIVER,
                    "alertname": ALERT_NAME,
                    "policy_receiver_matches": True,
                    "receiver_test_status": 200,
                    "delivered": True,
                    "boundary": "local webhook receiver test; not production paging",
                },
            }
            events_before = error_events(values)["count"]
            assert (await client.get(f"{API}/__observability_error")).status_code == 500
            await asyncio.sleep(5)
        events = error_events(values)
        assert isinstance(events["count"], int) and isinstance(events_before, int)
        assert events["count"] > events_before and events["canary_absent"]
        events["new_events"] = events["count"] - events_before
        report["glitchtip"] = events
        report["passed"] = True
    except BaseException as error:
        report["passed"] = False
        report["failure_type"] = type(error).__name__
        raise
    finally:
        if alert_server is not None:
            alert_server.close()
            await alert_server.wait_closed()
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        for log in logs:
            log.close()
        if "app.core.database" in sys.modules:
            from app.core.database import engine

            await engine.dispose()
        if database_created:
            require_owned_service(values, "telemetry-postgres")
            async with admin.connect() as connection:
                await connection.execute(text(f'DROP DATABASE "{database}" WITH (FORCE)'))
        if redis_owned:
            require_owned_service(values, "telemetry-redis")
            if await probe_redis.get("observability:probe-owner") != probe_id:
                raise RuntimeError("隔离 Redis 归属标记发生变化，拒绝清理")
            await probe_redis.flushdb()
        await probe_redis.aclose()
        await admin.dispose()
        env_path.unlink(missing_ok=True)
        uploads = folder / "uploads"
        if uploads.exists() and not uploads.is_symlink():
            shutil.rmtree(uploads)
        report["processes_stopped"] = True
        report["database_removed"] = True
        report["redis_removed"] = redis_owned
        report["finished_at"] = datetime.now(UTC).isoformat()
        (folder / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        print(f"观测真实链路报告：{folder / 'report.json'}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["api", "agent-worker", "recovery-worker"])
    parser.add_argument("--env-file", type=Path)
    args = parser.parse_args()
    if args.mode:
        child(args.mode, args.env_file)
    else:
        asyncio.run(main())
