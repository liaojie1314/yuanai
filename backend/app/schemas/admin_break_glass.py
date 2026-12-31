"""紧急诊断申请审阅列表，不含用户运行内容。"""

import uuid
from datetime import datetime

from app.schemas.admin_operations import AdminModel


class AdminBreakGlassItem(AdminModel):
    """工单与授权字段供请求人和批准人核对。"""

    id: uuid.UUID
    target_user_id: uuid.UUID
    requested_by: uuid.UUID
    target_label: str
    requester_label: str
    ticket: str
    reason: str
    fields: list[str]
    duration_minutes: int
    run_id: uuid.UUID | None
    expires_at: datetime | None
    status: str
    approved_by: uuid.UUID | None
    decided_at: datetime | None
    mfa_verified: bool
    created_at: datetime


class AdminBreakGlassPage(AdminModel):
    """诊断申请分页。"""

    requests: list[AdminBreakGlassItem]
    total: int
