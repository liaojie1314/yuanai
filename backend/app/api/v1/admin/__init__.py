"""运营后台 API 聚合包（phase-8 §4/§12）。

每个子路由自带权限依赖；响应只含聚合值/哈希，不携带用户正文。
"""

from app.api.v1.admin import (
    audit,
    break_glass_requests,
    costs,
    flags,
    models,
    nodes,
    overview,
    policies,
    queues,
    safety,
    session,
    system,
    tenants,
    tools,
    users,
)

ALL_ROUTERS = (
    overview.router,
    policies.router,
    users.router,
    tenants.router,
    models.router,
    costs.router,
    queues.router,
    queues.dlq_router,
    safety.router,
    audit.router,
    break_glass_requests.router,
    flags.router,
    nodes.router,
    system.router,
    session.router,
    tools.router,
)

__all__ = ["ALL_ROUTERS"]
