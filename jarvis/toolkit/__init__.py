"""Tool registry and the built-in local tool set."""

from .builtin import register_builtin_tools, register_shell_tool
from .registry import ToolContext, ToolRegistry, ToolResult, ToolSpec

__all__ = [
    "ToolContext",
    "ToolRegistry",
    "ToolResult",
    "ToolSpec",
    "register_builtin_tools",
    "register_shell_tool",
]
