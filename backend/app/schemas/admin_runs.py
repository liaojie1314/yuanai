"""管理端运行摘要只包含状态与元数据。"""

import uuid

from app.schemas.admin_operations import AdminModel


class AdminRunSummary(AdminModel):
    """运行列表不包含目标正文或参数。"""

    id: uuid.UUID
    status: str
    model: str
    created_at: str
    current_step: int
    error_code: str | None


class AdminRunDetail(AdminRunSummary):
    """单条摘要使用哈希化用户标识。"""

    user_id_hash: str
    updated_at: str
