import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    username: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    # 纯 OAuth 注册的用户没有密码，允许 NULL；本地登录路径依旧要求非空（服务层校验）
    hashed_password: Mapped[str | None] = mapped_column(String(255), nullable=True)
    avatar_url: Mapped[str | None] = mapped_column(String(500))
    bio: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # 三方登录：GitHub 用户 id（字符串化）。同一 GitHub 账号只能关联一个本地账户
    github_id: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    # 三方登录：Google 用户 id（OpenID `sub`）。同一 Google 账号只能关联一个本地账户
    google_id: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    password_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # ── 用户偏好设置 ───────────────────────────────────
    theme: Mapped[str] = mapped_column(String(10), nullable=False, default="auto")
    font_size: Mapped[str] = mapped_column(String(10), nullable=False, default="medium")
    density: Mapped[str] = mapped_column(String(10), nullable=False, default="standard")
    time_format: Mapped[str] = mapped_column(String(5), nullable=False, default="24h")
    date_format: Mapped[str] = mapped_column(String(5), nullable=False, default="ymd")
    language: Mapped[str] = mapped_column(String(10), nullable=False, default="zh-CN")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    # ── 治理列（Phase 8 多租户与运营）──────────────────
    # 角色为 7 值白名单（user/support/operator/security_admin/platform_admin/
    # workspace_member/workspace_admin），合法性由 governance.tenant_service.validate_role
    # 在应用层校验，数据库层不设枚举约束以便扩展。
    role: Mapped[str] = mapped_column(
        String(32), nullable=False, default="user", server_default=text("'user'")
    )
    # 所属租户：每用户一个 personal tenant；迁移已对存量用户回填。
    # 注册接线落地（auth_service 调 ensure_personal_tenant）前保持可空，
    # 届时再收紧为 NOT NULL。
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tenants.id"), nullable=True, index=True
    )
    # 运营可停用账户；get_current_user 拒绝 inactive 用户
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    # MFA 密文存 TenantSecretStore，库里只保留密文引用，不落明文
    mfa_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    mfa_secret_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # 恢复码哈希记录的密文引用；明文任何地方不落库（phase-8 §9.2）
    mfa_recovery_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # 「暂停全部 Agent 执行」的个人开关，改动走审计
    agent_paused: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
