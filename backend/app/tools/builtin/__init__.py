"""三个无副作用内置工具。"""

from app.tools.builtin.calculate import CALCULATE_SPEC, calculate
from app.tools.builtin.cloud_tools import CLOUD_TOOL_BUILTINS
from app.tools.builtin.content_generation import (
    CONTENT_GENERATION_BUILTINS,
    MAX_DOCUMENT_OUTPUT_BYTES,
)
from app.tools.builtin.current_time import CURRENT_TIME_SPEC, get_current_time
from app.tools.builtin.desktop import DESKTOP_BUILTINS
from app.tools.builtin.file_metadata import (
    FILE_METADATA_SPEC,
    inspect_uploaded_file_metadata,
)
from app.tools.registry import ToolRegistry


def build_builtin_registry(*, max_output_bytes: int = 32 * 1024) -> ToolRegistry:
    """构造可供 Agent 使用的基础工具注册表。"""

    registry = ToolRegistry(max_output_bytes=max_output_bytes)
    registry.register(CALCULATE_SPEC, calculate)
    registry.register(CURRENT_TIME_SPEC, get_current_time)
    registry.register(FILE_METADATA_SPEC, inspect_uploaded_file_metadata)
    return registry


def build_agent_registry() -> ToolRegistry:
    """构造包含基础与受控云端工具的注册表。"""

    registry = build_builtin_registry(max_output_bytes=MAX_DOCUMENT_OUTPUT_BYTES)
    for spec, handler in CLOUD_TOOL_BUILTINS:
        registry.register(spec, handler)
    for spec, handler in CONTENT_GENERATION_BUILTINS:
        registry.register(spec, handler)
    for spec, handler in DESKTOP_BUILTINS:
        registry.register(spec, handler)
    return registry


create_builtin_registry = build_builtin_registry

__all__ = [
    "build_builtin_registry",
    "build_agent_registry",
    "create_builtin_registry",
    "calculate",
    "get_current_time",
    "inspect_uploaded_file_metadata",
]
