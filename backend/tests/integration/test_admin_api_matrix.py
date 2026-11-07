"""逐方法枚举真实路由依赖，验证七角色的权限边界。"""

import inspect
import re
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.routing import APIRoute
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token, mfa_binding
from app.main import app
from app.models.user import User
from app.services.governance import dlq_service
from app.services.governance.rbac_service import has_permission
from app.services.governance.tenant_service import ensure_personal_tenant

EXPECTED = {
    ("GET", "/break-glass"): "admin.break_glass:request",
    ("GET", "/policies"): "admin.policies:read",
    ("POST", "/policies"): "admin.policies:write",
    ("GET", "/session"): "admin.runs:read",
    ("GET", "/tools"): "admin.tools:read",
    ("PATCH", "/tools/{name}"): "admin.tools:write",
    ("POST", "/mcp-servers/{server_id}/test"): "admin.tools:write",
    ("POST", "/mcp-servers/{server_id}/enable"): "admin.tools:write",
    ("POST", "/mcp-servers/{server_id}/disable"): "admin.tools:write",
    ("DELETE", "/mcp-servers/{server_id}"): "admin.tools:write",
    ("GET", "/tool-executions/{execution_id}"): "admin.tools:read",
    ("GET", "/agent-runs"): "admin.runs:read",
    ("GET", "/agent-runs/{run_id}"): "admin.runs:read",
    ("GET", "/agent-runs/{run_id}/diagnostic"): "diag.run:read",
    ("POST", "/agent-runs/{run_id}/steps/{sequence}/retry"): "admin.dlq:operate",
    ("GET", "/overview"): "admin.runs:read",
    ("GET", "/users"): "admin.users:read",
    ("PATCH", "/users/{user_id}"): "admin.users:write",
    ("GET", "/tenants"): "admin.tenants:read",
    ("GET", "/models"): "admin.models:read",
    ("PUT", "/models/{model_key}"): "admin.models:write",
    ("PATCH", "/models/{model_key}"): "admin.models:write",
    ("POST", "/models/{model_key}/prices"): "admin.models:write",
    ("POST", "/models/{model_key}/circuit"): "admin.models:write",
    ("GET", "/usage/cost"): "admin.costs:read",
    ("GET", "/queues"): "admin.queues:read",
    ("GET", "/queues/dlq"): "admin.queues:read",
    ("GET", "/dlq"): "admin.queues:read",
    ("POST", "/dlq/{identifier}/retry"): "admin.dlq:operate",
    ("POST", "/dlq/{identifier}/manual-reconciliation"): "admin.dlq:operate",
    ("POST", "/queues/dlq/retry"): "admin.dlq:operate",
    ("GET", "/safety-events"): "admin.safety:read",
    ("GET", "/audit-log"): "admin.audit:read",
    ("GET", "/feature-flags"): "admin.flags:read",
    ("PUT", "/feature-flags/{key}"): "admin.flags:write",
    ("PATCH", "/feature-flags/{key}"): "admin.flags:write",
    ("GET", "/nodes"): "admin.nodes:read",
    ("POST", "/nodes/{node_id}/revoke"): "admin.nodes:write",
    ("GET", "/system-health"): "admin.system:read",
    ("GET", "/approvals"): "admin.approvals:read",
    ("GET", "/automations"): "admin.automations:read",
    ("POST", "/break-glass"): "admin.break_glass:request",
    ("POST", "/break-glass/{request_id}/approve"): "admin.break_glass:approve",
    ("POST", "/break-glass/{request_id}/deny"): "admin.break_glass:approve",
    ("POST", "/break-glass/{request_id}/revoke"): "admin.break_glass:approve",
}
ROLES = (
    "user",
    "workspace_member",
    "workspace_admin",
    "support",
    "operator",
    "security_admin",
    "platform_admin",
)


def _routes(routes, prefix=""):
    """兼容 FastAPI 的延迟 include 路由，保留完整前缀与真实依赖。"""
    for route in routes:
        if hasattr(route, "original_router"):
            yield from _routes(route.original_router.routes, prefix + route.include_context.prefix)
        elif isinstance(route, APIRoute):
            yield prefix + route.path, route


def _permissions(dependant):
    """读取 require_permission 闭包中的确切权限，不能只按路径推断。"""
    result = set()
    if inspect.isfunction(dependant.call):
        permission = inspect.getclosurevars(dependant.call).nonlocals.get("perm")
        if permission:
            result.add(permission)
    for child in dependant.dependencies:
        result.update(_permissions(child))
    return result


def test_every_admin_method_declares_exact_permission() -> None:
    """同一路径新增方法或新端点必须同步完整权限契约。"""
    actual = {}
    for path, route in _routes(app.routes):
        if path.startswith("/api/v1/admin/"):
            for method in route.methods:
                key = (method, path.removeprefix("/api/v1/admin"))
                assert key not in actual
                actual[key] = _permissions(route.dependant)
    assert actual == {key: {permission} for key, permission in EXPECTED.items()}


@pytest.mark.parametrize("role", ROLES)
async def test_all_admin_methods_against_seven_roles(
    client: AsyncClient,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    role: str,
) -> None:
    """真实认证与权限依赖逐方法执行，未知资源不触发业务副作用。"""
    user = User(
        email=f"matrix-{role}@example.com",
        username=f"matrix-{role}",
        hashed_password="x",
        role=role,
        mfa_enabled=True,
        mfa_secret_ref="fixture-mfa",
    )
    db.add(user)
    await ensure_personal_tenant(db, user)
    await db.commit()
    token = create_access_token(str(user.id), mfa=mfa_binding("fixture-mfa"))
    headers = {"Authorization": f"Bearer {token}"}
    monkeypatch.setattr(
        dlq_service,
        "redis_client",
        SimpleNamespace(
            lpop=AsyncMock(return_value=None),
            lrange=AsyncMock(return_value=[]),
        ),
    )
    for (method, pattern), permission in EXPECTED.items():
        path = re.sub(r"\{[^}]+\}", str(uuid.uuid4()), pattern)
        if "{sequence}" in pattern:
            path = re.sub(r"/steps/[^/]+/", "/steps/1/", path)
        response = await client.request(method, "/api/v1/admin" + path, headers=headers, json={})
        if not has_permission(role, permission):
            assert response.status_code == 403, (role, method, path, response.text)
            assert response.json()["detail"]["code"] == "GOV_PERMISSION_DENIED"
        else:
            assert response.status_code in {200, 202, 204, 404, 409, 422}, (
                role,
                method,
                path,
                response.text,
            )


async def test_admin_responses_never_contain_raw_content(
    client: AsyncClient,
    admin_auth_headers: dict[str, str],
) -> None:
    """运营聚合响应不携带用户正文、参数或凭据。"""
    for path in ("/overview", "/usage/cost", "/safety-events"):
        response = await client.get("/api/v1/admin" + path, headers=admin_auth_headers)
        assert response.status_code == 200
        for key in ('"content"', '"secret"', '"arguments_preview"'):
            assert key not in response.text
