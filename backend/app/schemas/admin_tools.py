"""平台工具与 MCP 的脱敏运营契约。"""

import uuid

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class AdminToolModel(BaseModel):
    """统一 camelCase，禁止直接公开 ORM 内容。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class AdminTool(AdminToolModel):
    """工具注册表的公开治理信息。"""

    name: str
    version: str
    risk_level: str
    side_effect: str
    data_region: str | None
    enabled: bool


class AdminMcpServer(AdminToolModel):
    """不含 endpoint、命令、凭据或 schema 参数的 MCP 状态。"""

    id: uuid.UUID
    name: str
    transport: str
    status: str
    schema_hash: str | None
    last_verified_at: str | None
    tools: list[str]
    enabled_tools: list[str]


class AdminToolsResponse(AdminToolModel):
    """同页展示平台工具与连接器。"""

    tools: list[AdminTool]
    servers: list[AdminMcpServer]


class AdminToolPatch(AdminToolModel):
    """平台工具启停。"""

    enabled: bool


class AdminMcpEnable(AdminToolModel):
    """必须显式选择已发现的工具，不能静默扩权。"""

    enabled_tools: list[str]


class AdminExecutionSnapshot(AdminToolModel):
    """只显示执行元数据与哈希，不显示参数、结果正文或凭据。"""

    id: uuid.UUID
    tool_name: str
    tool_version: str
    status: str
    error_code: str | None
    arguments_hash: str
    side_effect: str
    execution_location: str
    started_at: str | None
    finished_at: str | None
