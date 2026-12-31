"""新建、恢复引用与网络重定向拒绝都保留一次持久治理证据。"""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.metrics import GOV_KILL_SWITCH_ACTIONS_TOTAL, GOV_POLICY_DENIES_TOTAL
from app.models.agent_run import AgentRun
from app.models.approval import ApprovalRequest, ApprovalRiskLevel, ApprovalStatus
from app.models.assistant import Assistant
from app.models.audit import AuditEvent
from app.models.policy import PolicyScope, PolicyVersion
from app.models.safety_event import SafetyEvent
from app.models.tool_runtime import McpServer, McpServerStatus, ToolExecution, ToolExecutionStatus
from app.models.user import User
from app.services.agent.approval_service import payload_hash
from app.services.agent.coordinator import AgentCoordinator
from app.services.ai_service import (
    ModelCompleted,
    ToolCallArgumentsDelta,
    ToolCallEnd,
    ToolCallStart,
)
from app.services.governance import flag_service, model_registry_service
from app.services.tool_runtime_service import ToolRuntimeError, ToolRuntimeService
from app.tools.builtin.cloud_tools import WEB_EXTRACT_SPEC, web_extract
from app.tools.registry import ToolRegistry
from tests.conftest import TestSessionLocal
from tests.governance_fixtures import synthetic_runtime_model  # noqa: F401
from tests.integration.test_kill_switch import _ModelScript, _persisted_run
from tests.integration.test_mcp_runtime import _mcp_response


async def _assert_durable_denial(db: AsyncSession, kind: str, code: str) -> None:
    await db.rollback()
    async with TestSessionLocal() as evidence:
        assert (
            await evidence.scalar(
                select(func.count(SafetyEvent.id)).where(
                    SafetyEvent.kind == kind, SafetyEvent.detail["code"].as_string() == code
                )
            )
            == 1
        )
        assert (
            await evidence.scalar(
                select(func.count(AuditEvent.id)).where(
                    AuditEvent.action == f"governance.{kind}",
                    AuditEvent.detail["code"].as_string() == code,
                )
            )
            == 1
        )


@pytest.mark.parametrize("pause", ["column", "global", "personal"])
async def test_new_run_pause_has_one_durable_denial(
    db: AsyncSession,
    test_user: User,
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    pause: str,
) -> None:
    """HTTP 拒绝及外层回滚不抹除全局或个人暂停证据。"""
    assistant = Assistant(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        name="暂停验证",
        default_model="runtime-test-model",
    )
    db.add(assistant)
    if pause == "column":
        test_user.agent_paused = True
    else:
        key = "agent.paused" if pause == "global" else f"users.{test_user.id}.agent_paused"
        await flag_service.upsert_flag(db, key, enabled=True)
    await db.commit()
    before = sum(GOV_KILL_SWITCH_ACTIONS_TOTAL._values.values())
    response = await client.post(
        "/api/v1/agent/runs",
        headers=auth_headers,
        json={"assistantId": str(assistant.id), "goal": "合成目标"},
    )
    assert response.status_code in {404, 409}
    await _assert_durable_denial(db, "kill_switch", "AGENT_PAUSED")
    assert sum(GOV_KILL_SWITCH_ACTIONS_TOTAL._values.values()) == before + 1


async def test_prepare_run_pause_has_durable_denial(db: AsyncSession, test_user: User) -> None:
    """绕过 HTTP 的自动化创建入口同样留下暂停证据。"""
    test_user.agent_paused = True
    await db.commit()
    run = AgentRun(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        model="runtime-test-model",
        goal="合成目标",
    )
    with pytest.raises(model_registry_service.ModelGovernanceError, match="AGENT_PAUSED"):
        await model_registry_service.prepare_run(db, run, test_user)
    await _assert_durable_denial(db, "kill_switch", "AGENT_PAUSED")


@pytest.mark.parametrize("invalid", ["missing", "scope", "single_version"])
async def test_tool_policy_reference_denial_is_durable(
    db: AsyncSession, test_user: User, invalid: str
) -> None:
    """手动/MCP 共用的历史引用解析与单版本不匹配都留下拒绝证据。"""
    version = PolicyVersion(
        scope=PolicyScope.user.value,
        tenant_id=test_user.tenant_id,
        user_id=test_user.id,
        version=1,
        rules={},
    )
    db.add(version)
    await db.commit()
    service = ToolRuntimeService()
    before = sum(GOV_POLICY_DENIES_TOTAL._values.values())
    with pytest.raises(ToolRuntimeError, match="POLICY_VERSION_INVALID"):
        if invalid == "single_version":
            await service.create_execution(
                user_id=test_user.id,
                tenant_id=test_user.tenant_id,
                tool_name="calculate",
                arguments={"expression": "1+1"},
                execution_location="cloud",
                policy_version_id=9999999,
                db=db,
            )
        else:
            await service.check_governance(
                db=db,
                user_id=test_user.id,
                tenant_id=test_user.tenant_id,
                tool_name="calculate",
                arguments={"expression": "1+1"},
                execution_location="cloud",
                versions={"platform": version.id if invalid == "scope" else 9999999},
            )
    await _assert_durable_denial(db, "policy_denied", "POLICY_VERSION_INVALID")
    assert sum(GOV_POLICY_DENIES_TOTAL._values.values()) == before + 1


@pytest.mark.parametrize("surface", ["manual", "agent"])
async def test_redirect_denial_has_one_durable_evidence(
    db: AsyncSession, test_user: User, monkeypatch: pytest.MonkeyPatch, surface: str
) -> None:
    """合成 HTTP 重定向先拒绝禁域，再在共享执行边界只计一次治理事件。"""
    from app.services.tools import web_security

    requests: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.host)
        return httpx.Response(302, headers={"location": "https://blocked.example/"})

    monkeypatch.setattr(
        web_security,
        "socket",
        SimpleNamespace(
            SOCK_STREAM=web_security.socket.SOCK_STREAM,
            gaierror=web_security.socket.gaierror,
            getaddrinfo=lambda *_a, **_k: [(0, 0, 0, "", ("93.184.216.34", 443))],
        ),
    )
    monkeypatch.setattr(
        web_security, "create_pinned_http_transport", lambda _address: httpx.MockTransport(respond)
    )
    registry = ToolRegistry()
    registry.register(WEB_EXTRACT_SPEC.model_copy(update={"data_region": "local"}), web_extract)
    db.add(
        PolicyVersion(
            scope=PolicyScope.platform.value,
            version=1,
            rules={"allowed_domains": ["allowed.example"]},
        )
    )
    await db.commit()
    before = sum(GOV_POLICY_DENIES_TOTAL._values.values())
    arguments = {"url": "https://allowed.example/"}
    if surface == "manual":
        service = ToolRuntimeService(registry)
        execution = await service.create_execution(
            user_id=test_user.id,
            tenant_id=test_user.tenant_id,
            tool_name="web_extract",
            arguments=arguments,
            execution_location="cloud",
            db=db,
        )
        await service.execute(execution, arguments=arguments, db=db)
    else:
        run = await _persisted_run(db, test_user)
        model = _ModelScript(
            [
                [
                    ToolCallStart(tool_call_id="redirect", name="web_extract"),
                    ToolCallArgumentsDelta(
                        tool_call_id="redirect", args_chunk=json.dumps(arguments)
                    ),
                    ToolCallEnd(tool_call_id="redirect"),
                    ModelCompleted(finish_reason="tool_calls"),
                ]
            ]
        )
        await AgentCoordinator(model_stream=model, tool_registry=registry).run(run, db=db)
    assert requests == ["allowed.example"]
    await _assert_durable_denial(db, "policy_denied", "DOMAIN_DENIED")
    assert sum(GOV_POLICY_DENIES_TOTAL._values.values()) == before + 1


@pytest.mark.parametrize("surface", ["manual", "mcp"])
async def test_saved_execution_invalid_reference_is_durable(
    db: AsyncSession, test_user: User, surface: str
) -> None:
    """真实手动/MCP 恢复入口消费失效引用时仍持久记录一次拒绝。"""
    service = ToolRuntimeService()
    if surface == "manual":
        execution = await service.create_execution(
            user_id=test_user.id,
            tenant_id=test_user.tenant_id,
            tool_name="calculate",
            arguments={"expression": "1+1"},
            execution_location="cloud",
            db=db,
        )
        execution.policy_version_ids = {"platform": 9999999}
        await db.commit()
        with pytest.raises(ToolRuntimeError, match="POLICY_VERSION_INVALID"):
            await service.execute(execution, arguments={"expression": "1+1"}, db=db)
    else:
        arguments = {"query": "合成查询"}
        server = McpServer(
            user_id=test_user.id,
            name="失效引用测试",
            endpoint_url="https://mcp.example/",
            status=McpServerStatus.active,
            schema_snapshot=_mcp_response()["result"],
            enabled_tools=["lookup"],
        )
        db.add(server)
        await db.flush()
        execution = ToolExecution(
            user_id=test_user.id,
            tenant_id=test_user.tenant_id,
            tool_name="lookup",
            tool_version="mcp-1.0.0",
            execution_location="mcp_remote",
            mcp_server_id=server.id,
            risk_level="read",
            side_effect="none",
            arguments_preview={},
            arguments_hash=payload_hash(arguments),
            policy_version_ids={"platform": 9999999},
            status=ToolExecutionStatus.waiting,
            artifact_ids=[],
        )
        db.add(execution)
        await db.flush()
        approval = ApprovalRequest(
            user_id=test_user.id,
            tenant_id=test_user.tenant_id,
            tool_execution_id=execution.id,
            tool_name="lookup",
            execution_location="mcp_remote",
            risk_level=ApprovalRiskLevel.low,
            action_summary="合成授权",
            arguments_preview={},
            payload_hash=payload_hash(arguments),
            status=ApprovalStatus.approved,
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
        db.add(approval)
        await db.commit()
        with pytest.raises(ToolRuntimeError, match="POLICY_VERSION_INVALID"):
            await service.create_mcp_execution(
                server.id,
                user_id=test_user.id,
                tenant_id=test_user.tenant_id,
                tool_name="lookup",
                arguments=arguments,
                approval_id=approval.id,
                db=db,
            )
    await _assert_durable_denial(db, "policy_denied", "POLICY_VERSION_INVALID")
