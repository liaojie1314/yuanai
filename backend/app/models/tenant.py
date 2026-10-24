"""租户模型：多租户隔离的顶层边界。"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, Enum, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class TenantKind(StrEnum):
    """租户类型：首版只有个人租户，团队/工作空间租户留给 Phase 9。"""

    personal = "personal"


class Tenant(Base):
    """租户：全部核心业务表通过 tenant_id 挂靠的隔离根。

    `namespace` 是不可猜测的命名空间（`secrets.token_hex(16)`），
    对象存储 key 前缀与 Redis 治理键都引用它，不回传用户原文标识。
    """

    __tablename__ = "tenants"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # 展示名：personal 租户固定为 `personal:{username}`，便于运营对账
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    namespace: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    kind: Mapped[TenantKind] = mapped_column(
        Enum(TenantKind, native_enum=False, length=16),
        nullable=False,
        default=TenantKind.personal,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
