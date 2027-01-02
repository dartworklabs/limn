"""The `limn para` command: show and change one paragraph of a HWP or Word document. No server code imports it, because
the server never changes a manuscript (docs/handbook/architecture.md §불변식)."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .para_command_service import cmd_para as cmd_para

__all__ = ["cmd_para"]


def __getattr__(name: str) -> object:
    """Load the command when it is asked for."""
    if name != "cmd_para":
        raise AttributeError(name)
    from .para_command_service import cmd_para as command

    return command
