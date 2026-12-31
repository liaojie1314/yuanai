"""统一工具入口与审批恢复必须维持所声明的连接授权边界。"""

import json
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.agent_run import AgentRunStatus
from app.models.approval import ApprovalRequest
from app.models.file import File
from app.models.tool_runtime import (
    Artifact,
    ToolConnection,
    ToolConnectionKind,
    ToolExecutionStatus,
)
from app.models.user import User
from app.services import tool_runtime_service
from app.services.agent.approval_service import ApprovalService
from app.services.agent.coordinator import AgentCoordinator, CoordinatorBudget
from app.services.ai_service import (
    ContentDelta,
    ModelCompleted,
    ToolCallArgumentsDelta,
    ToolCallEnd,
    ToolCallStart,
    UsageDelta,
)
from app.services.storage_service import LocalStorageService
from app.services.tool_runtime_service import ToolRuntimeError, ToolRuntimeService
from app.tools.builtin import build_agent_registry, cloud_tools, content_generation
from app.tools.contracts import ToolRisk, ToolSpec
from app.tools.registry import ToolRegistry
from tests.governance_fixtures import synthetic_runtime_model  # noqa: F401
from tests.integration.test_kill_switch import _persisted_run


@pytest.fixture(autouse=True)
def scoped_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> LocalStorageService:
    """真实读写只落本例临时目录，OCR 明确走无引擎降级，不下载模型。"""
    monkeypatch.setattr(settings, "local_uploads_dir", str(tmp_path))
    store = LocalStorageService()
    monkeypatch.setattr(tool_runtime_service, "storage", store)
    monkeypatch.setattr(cloud_tools, "storage", store)
    monkeypatch.setattr(content_generation, "storage", store)
    monkeypatch.setattr(content_generation, "resolve_ocr_backend", lambda: None)
    return store


async def _file(
    db: AsyncSession, user: User, store: LocalStorageService, *, image: bool = False
) -> File:
    """写入由服务器持有归属的文件记录和实际本地对象。"""
    data = b"\x89PNG\r\n\x1a\n" if image else b"review platform-owned file"
    key = f"review/{uuid.uuid4()}"
    mime = "image/png" if image else "text/plain"
    await store.put_object(key, data, mime)
    row = File(
        user_id=user.id,
        tenant_id=user.tenant_id,
        filename="review.png" if image else "review.txt",
        mime_type=mime,
        size_bytes=len(data),
        s3_key=key,
    )
    db.add(row)
    await db.commit()
    return row


_WRITE_ARGUMENTS: dict[str, dict[str, object]] = {
    "files_write": {"name": "review.txt", "content": "review content"},
    "docx_write": {"name": "review.docx", "blocks": [{"text": "review content"}]},
    "xlsx_write": {"name": "review.xlsx", "sheets": [{"sheet_name": "review", "rows": [[42]]}]},
    "pptx_write": {"name": "review.pptx", "slides": [{"title": "review content"}]},
}


async def test_coordinator_cannot_bypass_required_connection_scope(
    db: AsyncSession, test_user: User
) -> None:
    """模型提出工具调用时仍须经过真实 scope 准入，不能只保护手动入口。"""
    handler = AsyncMock(return_value={"ok": True})
    registry = ToolRegistry()
    registry.register(
        ToolSpec(
            name="review_scoped_read",
            description="本地合成的受连接授权保护的读取",
            input_schema={"type": "object", "additionalProperties": False},
            risk_level=ToolRisk.read,
            execution_location="cloud",
            data_region="local",
            required_scopes={"account.read"},
        ),
        handler,
    )
    run = await _persisted_run(db, test_user)
    run.model_prices = {"input": 1.0, "output": 1.0}
    calls = 0

    async def stream(*_args: object, **_kwargs: object) -> AsyncIterator[object]:
        nonlocal calls
        calls += 1
        if calls == 1:
            yield ToolCallStart(tool_call_id="review-1", name="review_scoped_read")
            yield ToolCallArgumentsDelta(tool_call_id="review-1", args_chunk="{}")
            yield ToolCallEnd(tool_call_id="review-1")
        else:
            yield ContentDelta(token="local synthetic completion")
        yield UsageDelta(input_tokens=10, output_tokens=10, total_tokens=20)
        yield ModelCompleted(finish_reason="tool_calls" if calls == 1 else "stop")

    await AgentCoordinator(
        model_stream=stream,
        tool_registry=registry,
        budget=CoordinatorBudget(max_tokens=200000, max_cost_cny=Decimal("1")),
    ).run(run, db=db)
    await db.commit()
    handler.assert_not_awaited()


@pytest.mark.parametrize("revoked", [False, True], ids=["active-connection", "revoked-connection"])
async def test_approval_resume_rechecks_connection(
    db: AsyncSession, test_user: User, revoked: bool
) -> None:
    """审批只允许动作本身，连接撤销不能被此前已创建的审批绕过。"""
    connection = ToolConnection(
        user_id=test_user.id,
        kind=ToolConnectionKind.api_key,
        provider="local-review",
        display_name="review connection",
        scopes=[],
        metadata_json={},
    )
    db.add(connection)
    await db.commit()
    runtime = ToolRuntimeService()
    execution = await runtime.create_manual_execution(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        tool_name="files_write",
        arguments=_WRITE_ARGUMENTS["files_write"],
        execution_location="cloud",
        idempotency_key="review-write",
        run_id=None,
        connection_id=connection.id,
        db=db,
    )
    assert execution.status is ToolExecutionStatus.waiting
    approval = await db.scalar(
        select(ApprovalRequest).where(ApprovalRequest.tool_execution_id == execution.id)
    )
    assert approval is not None
    approvals = ApprovalService()
    await approvals.approve(approval.id, user_id=test_user.id, db=db)
    await approvals.resolve_tool_execution(approval, user_id=test_user.id, db=db)
    await db.commit()
    if revoked:
        await runtime.revoke_connection(connection.id, user_id=test_user.id, db=db)
        with pytest.raises(ToolRuntimeError, match="TOOL_CONNECTION_NOT_AUTHORIZED"):
            await runtime.resume_approved_execution(execution.id, user_id=test_user.id, db=db)
        assert await db.scalar(select(Artifact.id)) is None
    else:
        result = await runtime.resume_approved_execution(execution.id, user_id=test_user.id, db=db)
        assert result.status is ToolExecutionStatus.succeeded
        assert await db.scalar(select(Artifact.id)) is not None


@pytest.mark.parametrize("tool_name", ["files_read", "image_ocr", *_WRITE_ARGUMENTS])
async def test_six_platform_tools_use_real_resource_authority(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    auth_headers: dict[str, str],
    scoped_store: LocalStorageService,
    tool_name: str,
) -> None:
    """六个真实内建工具不依赖伪造连接声明，读本人文件或经审批生成本人 Artifact。"""
    if tool_name in {"files_read", "image_ocr"}:
        row = await _file(db, test_user, scoped_store, image=tool_name == "image_ocr")
        arguments: dict[str, object] = {"file_id": str(row.id)}
    else:
        arguments = _WRITE_ARGUMENTS[tool_name]
    response = await client.post(
        "/api/v1/tool-executions",
        headers=auth_headers,
        json={"toolName": tool_name, "arguments": arguments},
    )
    assert response.status_code == 202, response.text
    execution_id = response.json()["id"]
    if tool_name in _WRITE_ARGUMENTS:
        assert response.json()["status"] == "waiting"
        assert await db.scalar(select(Artifact.id)) is None
        request = await db.scalar(
            select(ApprovalRequest).where(
                ApprovalRequest.tool_execution_id == uuid.UUID(execution_id)
            )
        )
        assert request is not None
        approved = await client.post(
            f"/api/v1/agent/approvals/{request.id}",
            headers=auth_headers,
            json={"decision": "approve"},
        )
        assert approved.status_code == 200, approved.text
        response = await client.get(f"/api/v1/tool-executions/{execution_id}", headers=auth_headers)
        assert response.status_code == 200
    assert response.json()["status"] == "succeeded", (
        response.json().get("errorCode"),
        response.json().get("errorMessage"),
    )
    if tool_name in _WRITE_ARGUMENTS:
        artifact = await db.scalar(select(Artifact))
        assert artifact is not None
        assert (artifact.user_id, artifact.tenant_id) == (test_user.id, test_user.tenant_id)
        data = await scoped_store.get_object(artifact.storage_key)
        assert data == b"review content" if tool_name == "files_write" else data.startswith(b"PK")
    else:
        assert response.json()["resultJson"]["data"]["file_id"] == str(row.id)
        if tool_name == "image_ocr":
            assert response.json()["resultJson"]["data"]["status"] == "degraded"


@pytest.mark.parametrize("boundary", ["foreign_owner", "foreign_tenant", "deleted"])
async def test_file_authority_is_checked_again_before_execution(
    db: AsyncSession,
    test_user: User,
    admin_user: User,
    scoped_store: LocalStorageService,
    boundary: str,
) -> None:
    """已经排队也不能使用被删除或已不属于本人租户的文件。"""
    row = await _file(db, test_user, scoped_store)
    arguments: dict[str, object] = {"file_id": str(row.id)}
    runtime = ToolRuntimeService()
    execution = await runtime.create_execution(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        tool_name="files_read",
        arguments=arguments,
        execution_location="cloud",
        db=db,
    )
    await db.commit()
    if boundary == "foreign_owner":
        row.user_id = admin_user.id
    elif boundary == "foreign_tenant":
        row.tenant_id = admin_user.tenant_id
    else:
        await db.delete(row)
    await db.commit()
    with pytest.raises(ToolRuntimeError, match="TOOL_RESOURCE_NOT_AUTHORIZED"):
        await runtime.execute(execution, arguments=arguments, db=db)
    assert execution.status is ToolExecutionStatus.queued


@pytest.mark.parametrize("substitution", ["handler", "spec", "empty_scopes", "mcp_location"])
async def test_same_name_or_schema_cannot_impersonate_platform_registration(
    db: AsyncSession,
    test_user: User,
    scoped_store: LocalStorageService,
    substitution: str,
) -> None:
    """同名、相同 schema 或 MCP 位置都不能替代平台可信注册。"""
    row = await _file(db, test_user, scoped_store)
    registry = ToolRegistry()
    spec = cloud_tools.FILE_READ_SPEC
    handler = AsyncMock(return_value={"unexpected": True})
    if substitution == "spec":
        spec = spec.model_copy(update={"version": "untrusted-version"})
        registry.register(spec, cloud_tools.files_read)
    elif substitution == "empty_scopes":
        spec = spec.model_copy(update={"required_scopes": set()})
        registry.register(spec, cloud_tools.files_read)
    else:
        registry.register(spec, handler if substitution == "handler" else cloud_tools.files_read)
    runtime = ToolRuntimeService(registry)
    with pytest.raises(ToolRuntimeError, match="TOOL_SCOPE_UNVERIFIED"):
        await runtime.check_governance(
            db=db,
            user_id=test_user.id,
            tenant_id=test_user.tenant_id,
            tool_name="files_read",
            arguments={"file_id": str(row.id)},
            execution_location="mcp_remote" if substitution == "mcp_location" else "cloud",
            spec=spec,
        )
    handler.assert_not_awaited()


async def test_public_scope_and_metadata_claims_do_not_authorize_external_tool(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    auth_headers: dict[str, str],
) -> None:
    """真实创建接口可保存声明，但它们不能变成第三方授权证明。"""
    response = await client.post(
        "/api/v1/tool-connections",
        headers=auth_headers,
        json={
            "kind": "oauth",
            "provider": "review",
            "displayName": "review claimed scope",
            "scopes": ["account.read"],
            "metadata": {
                "verified_scopes": ["account.read"],
                "provenance": "oauth",
                "verified": True,
            },
        },
    )
    assert response.status_code == 201
    registry = ToolRegistry()
    handler = AsyncMock(return_value={"unexpected": True})
    registry.register(
        ToolSpec(
            name="review_external_scope",
            description="不能信任请求中的第三方权限声明",
            input_schema={"type": "object", "additionalProperties": False},
            risk_level=ToolRisk.read,
            execution_location="cloud",
            data_region="local",
            required_scopes={"account.read"},
        ),
        handler,
    )
    with pytest.raises(ToolRuntimeError, match="TOOL_SCOPE_UNVERIFIED"):
        await ToolRuntimeService(registry).create_manual_execution(
            user_id=test_user.id,
            tenant_id=test_user.tenant_id,
            tool_name="review_external_scope",
            arguments={},
            execution_location="cloud",
            connection_id=uuid.UUID(response.json()["id"]),
            idempotency_key=None,
            run_id=None,
            db=db,
        )
    handler.assert_not_awaited()


async def test_http_approval_rejects_connection_revoked_after_creation(
    client: AsyncClient,
    db: AsyncSession,
    auth_headers: dict[str, str],
) -> None:
    """HTTP 关联连接、撤销与审批恢复完整闭环，拒绝返回409且没有产物。"""
    connection = await client.post(
        "/api/v1/tool-connections",
        headers=auth_headers,
        json={"kind": "api_key", "provider": "review", "displayName": "review linked connection"},
    )
    assert connection.status_code == 201
    response = await client.post(
        "/api/v1/tool-executions",
        headers=auth_headers,
        json={
            "toolName": "files_write",
            "arguments": _WRITE_ARGUMENTS["files_write"],
            "connectionId": connection.json()["id"],
        },
    )
    assert response.status_code == 202
    assert response.json()["connectionId"] == connection.json()["id"]
    request = await db.scalar(select(ApprovalRequest))
    assert request is not None
    request_id = request.id
    revoked = await client.delete(
        f"/api/v1/tool-connections/{connection.json()['id']}", headers=auth_headers
    )
    assert revoked.status_code == 204
    approval = await client.post(
        f"/api/v1/agent/approvals/{request_id}", headers=auth_headers, json={"decision": "approve"}
    )
    assert approval.status_code == 409
    assert approval.json()["detail"] == "TOOL_CONNECTION_NOT_AUTHORIZED"
    await db.rollback()
    assert await db.scalar(select(Artifact.id)) is None


async def test_disabled_account_cannot_reuse_platform_resource_authority(
    db: AsyncSession, test_user: User
) -> None:
    """账号停用后，排队的工作区写入不能借缓存用户对象继续。"""
    runtime = ToolRuntimeService()
    execution = await runtime.create_execution(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        tool_name="files_write",
        arguments=_WRITE_ARGUMENTS["files_write"],
        execution_location="cloud",
        db=db,
    )
    await db.commit()
    test_user.is_active = False
    await db.commit()
    with pytest.raises(ToolRuntimeError, match="TOOL_USER_INACTIVE"):
        await runtime.execute(
            execution, arguments=_WRITE_ARGUMENTS["files_write"], db=db, approved=True
        )
    assert await db.scalar(select(Artifact.id)) is None


async def test_idempotency_key_cannot_switch_connection(db: AsyncSession, test_user: User) -> None:
    """幂等标识绑定原连接，不能把重试请求改绑到另一连接。"""
    connections = [
        ToolConnection(
            user_id=test_user.id,
            kind=ToolConnectionKind.api_key,
            provider="review",
            display_name=f"review {index}",
            scopes=[],
            metadata_json={},
        )
        for index in range(2)
    ]
    db.add_all(connections)
    await db.commit()
    runtime = ToolRuntimeService()
    arguments: dict[str, object] = {"expression": "40 + 2"}
    await runtime.create_execution(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        tool_name="calculate",
        arguments=arguments,
        execution_location="cloud",
        connection_id=connections[0].id,
        idempotency_key="review-connection-binding",
        db=db,
    )
    with pytest.raises(ToolRuntimeError, match="TOOL_IDEMPOTENCY_CONFLICT"):
        await runtime.create_execution(
            user_id=test_user.id,
            tenant_id=test_user.tenant_id,
            tool_name="calculate",
            arguments=arguments,
            execution_location="cloud",
            connection_id=connections[1].id,
            idempotency_key="review-connection-binding",
            db=db,
        )


async def test_coordinator_sends_document_reference_instead_of_base64(
    db: AsyncSession, test_user: User
) -> None:
    """真实文档生成进入下一轮模型时只传本人 Artifact 引用，不回传原始文件。"""
    run = await _persisted_run(db, test_user)
    run.model_prices = {"input": 1.0, "output": 1.0}
    received: list[list[dict[str, object]]] = []

    async def stream(
        _model: str,
        messages: list[dict[str, object]],
        _tools: list[dict[str, object]],
        **_kwargs: object,
    ) -> AsyncIterator[object]:
        received.append([dict(message) for message in messages])
        if len(received) == 1:
            yield ToolCallStart(tool_call_id="document-1", name="docx_write")
            yield ToolCallArgumentsDelta(
                tool_call_id="document-1", args_chunk=json.dumps(_WRITE_ARGUMENTS["docx_write"])
            )
            yield ToolCallEnd(tool_call_id="document-1")
        else:
            yield ContentDelta(token="document generated")
        yield UsageDelta(input_tokens=10, output_tokens=10, total_tokens=20)
        yield ModelCompleted(finish_reason="tool_calls" if len(received) == 1 else "stop")

    result = await AgentCoordinator(
        model_stream=stream,
        tool_registry=build_agent_registry(),
        budget=CoordinatorBudget(max_tokens=200000, max_cost_cny=Decimal("1")),
    ).run(run, db=db)
    await db.commit()
    assert result.status is AgentRunStatus.succeeded, result.error_message
    assert len(received) == 2
    tool_message = next(message for message in received[1] if message["role"] == "tool")
    content = tool_message["content"]
    assert isinstance(content, str)
    assert "content_base64" not in content
    assert len(content.encode()) < 32 * 1024
    artifact = await db.scalar(select(Artifact).where(Artifact.run_id == run.id))
    assert artifact is not None
    assert json.loads(content)["artifacts"][0]["id"] == str(artifact.id)
