"""管理应用从真实认证会话取得角色与权限。"""

import uuid

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class AdminSession(BaseModel):
    """只暴露当前用户自己的后台访问能力。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)
    user_id: uuid.UUID
    role: str
    permissions: list[str]
