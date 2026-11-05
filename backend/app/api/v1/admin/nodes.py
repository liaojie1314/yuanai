"""运营后台执行节点（phase-8 §4）。"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel
from sqlalchemy import select

from app.api.deps import DB, require_permission
from app.models.tool_runtime import ExecutionNode, ExecutionNodeStatus
from app.models.user import User
from app.services.governance import audit_service

router = APIRouter(prefix="/admin/nodes", tags=["admin"])


class _CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class NodeItem(_CamelModel):
    id: uuid.UUID
    name: str | None
    status: str
    last_seen_at: str | None


class NodeListResponse(_CamelModel):
    nodes: list[NodeItem]


@router.get(
    "",
    response_model=NodeListResponse,
    dependencies=[Depends(require_permission("admin.nodes:read"))],
)
async def list_nodes(db: DB) -> NodeListResponse:
    rows = (
        (
            await db.execute(
                select(ExecutionNode)
                .order_by(ExecutionNode.last_seen_at.desc().nullslast())
                .limit(200)
            )
        )
        .scalars()
        .all()
    )
    return NodeListResponse(
        nodes=[
            NodeItem(
                id=n.id,
                name=n.name,
                status=n.status.value,
                last_seen_at=n.last_seen_at.isoformat() if n.last_seen_at else None,
            )
            for n in rows
        ]
    )


@router.post(
    "/{node_id}/revoke",
    status_code=204,
    dependencies=[Depends(require_permission("admin.nodes:write"))],
)
async def revoke_node(
    node_id: uuid.UUID, db: DB, actor: User = Depends(require_permission("admin.nodes:write"))
) -> None:
    node = await db.get(ExecutionNode, node_id)
    if node is None:
        raise HTTPException(404, {"code": "NODE_NOT_FOUND", "message": "节点不存在"})
    node.status = ExecutionNodeStatus.revoked
    await audit_service.record(
        db,
        action="admin.node.revoke",
        actor=actor,
        tenant_id=node.tenant_id,
        resource_type="execution_node",
        resource_id=str(node.id),
        outcome="success",
    )
    await db.commit()
