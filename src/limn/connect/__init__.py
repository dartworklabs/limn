"""How agents work with the papers of a home: `limn connect` and `limn mcp` on a user's own computer, and the same tools
at the home's own MCP address."""

from typing import TYPE_CHECKING

from limn.platform.on_demand import load_contract

if TYPE_CHECKING:
    from .connect_command_service import ConnectTools as ConnectTools, cmd_connect as cmd_connect
    from .links_store import connected_token as connected_token
    from .mcp_service import cmd_mcp as cmd_mcp
    from .newer_skill_service import newer_skill as newer_skill
    from .served_service import served_message as served_message

__all__ = ["ConnectTools", "cmd_connect", "cmd_mcp", "connected_token", "newer_skill", "served_message"]

_EXPORTS = {
    "ConnectTools": ("connect_command_service", "ConnectTools"),
    "cmd_connect": ("connect_command_service", "cmd_connect"),
    "cmd_mcp": ("mcp_service", "cmd_mcp"),
    "newer_skill": ("newer_skill_service", "newer_skill"),
    "connected_token": ("links_store", "connected_token"),
    "served_message": ("served_service", "served_message"),
}


def __getattr__(name: str) -> object:
    """Load only the requested public operation without initializing unrelated adapters."""
    return load_contract(__name__, _EXPORTS, name)
