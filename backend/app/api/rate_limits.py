"""在公共 HTTP 边界应用分面的可用性限流，独立安全协议保留自身门禁。"""

import hashlib

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from starlette.requests import HTTPConnection

from app.api.deps import DB, get_current_user
from app.core.config import settings
from app.services import rate_limit


async def enforce_request_limits(request: HTTPConnection, db: DB) -> None:
    """区分公共 API、聊天、SSE 和后台写操作；MFA 与 webhook 不走此降级路径。"""
    if request.scope["type"] != "http":
        return
    method = request.scope["method"]
    path = request.url.path
    if not path.startswith("/api/v1/") or path.startswith(
        ("/api/v1/auth/", "/api/v1/webhooks/", "/api/v1/automations/webhooks/")
    ):
        return
    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    user = None
    if scheme.lower() == "bearer" and token:
        user = await get_current_user(
            HTTPAuthorizationCredentials(scheme="Bearer", credentials=token), db
        )
    identity = (
        str(user.id)
        if user
        else hashlib.sha256(
            (request.client.host if request.client else "unknown").encode()
        ).hexdigest()
    )
    limits = [("api", 600)]
    if (
        path.startswith("/api/v1/chat/")
        and method == "POST"
        and (path.endswith("/stream") or path.endswith("/regenerate"))
    ):
        limits.append(("chat.send", settings.chat_send_limit_per_minute))
    elif path.endswith("/stream") and method == "GET":
        limits.append(("sse", 60))
    if path.startswith("/api/v1/admin/") and method in {"POST", "PUT", "PATCH", "DELETE"}:
        limits.append(("admin.write", 60))
    for surface, limit in limits:
        try:
            await rate_limit.enforce(
                db, surface=surface, identity=identity, limit_per_minute=limit, actor=user
            )
        except rate_limit.RateLimitExceededError as error:
            raise HTTPException(
                429,
                {"code": "RATE_LIMITED", "message": "请求过于频繁，请稍后再试"},
                headers={"Retry-After": "60"},
            ) from error
