"""运营后台执行节点查询与撤销入口。"""

import uuid

from fastapi import APIRouter, Depends, Query

from app.api.deps import DB, require_permission
from app.models.user import User
from app.schemas.admin_operations import NodeListResponse
from app.services.governance import admin_operations

router = APIRouter(prefix="/admin/nodes", tags=["admin"])


@router.get(
    "",
    response_model=NodeListResponse,
    dependencies=[Depends(require_permission("admin.nodes:read"))],
)
async def list_nodes(
    db: DB, limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0)
) -> NodeListResponse:
    """返回节点连接状态。"""
    return await admin_operations.list_nodes(db, limit, offset)


@router.post("/{node_id}/revoke", status_code=204)
async def revoke_node(
    node_id: uuid.UUID, db: DB, actor: User = Depends(require_permission("admin.nodes:write"))
) -> None:
    """撤销节点并清理未完成执行。"""
    await admin_operations.revoke_node(node_id, db, actor)
