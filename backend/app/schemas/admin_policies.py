"""策略版本的公开管理合同与严格规则校验。"""

import uuid

from pydantic import Field, field_validator

from app.models.policy import PolicyScope
from app.schemas.admin_operations import AdminModel
from app.services.governance.policy_service import validate_rules


class PolicyPublishRequest(AdminModel):
    """发布完整的新版本；作用域归属由服务查询真实资源验证。"""

    scope: PolicyScope
    tenant_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None
    assistant_id: uuid.UUID | None = None
    rules: dict[str, object] = Field(default_factory=dict)

    @field_validator("rules")
    @classmethod
    def validate_policy_rules(cls, rules: dict[str, object]) -> dict[str, object]:
        """写入与运行时读取使用同一规则、数值和地区边界。"""
        if validate_rules(rules):
            raise ValueError("POLICY_RULES_INVALID")
        return rules


class AdminPolicyVersion(PolicyPublishRequest):
    """不可变版本与其发布元数据。"""

    id: int
    version: int
    created_at: str


class AdminPolicyPage(AdminModel):
    """策略版本分页列表。"""

    versions: list[AdminPolicyVersion]
    total: int
