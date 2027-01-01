"""One address for many papers (`limn home`): who comes in, the list of papers, adding one, and each person's agents.

Every paper is a `limn serve` process of its own; this feature starts it, hands requests on to it and never reads its
pins itself (docs/handbook/home.md). The page at GET / is in page/ and is turned into answers by page_answer.py.
"""

from typing import TYPE_CHECKING

from limn.platform.on_demand import load_contract

if TYPE_CHECKING:
    from .application import (
        Home as Home,
        HomeNeeds as HomeNeeds,
        HomeOptions as HomeOptions,
        assemble_home as assemble_home,
    )
    from .command_application import CommandTools as CommandTools, asked as asked, cmd_home as cmd_home
    from .contracts import Other as Other, OtherHome as OtherHome, OtherInstance as OtherInstance
    from .start_application import Opened as Opened, open_home as open_home
    from .values import InstanceName as InstanceName, PaperId as PaperId

__all__ = [
    "CommandTools",
    "asked",
    "cmd_home",
    "Home",
    "HomeNeeds",
    "HomeOptions",
    "InstanceName",
    "Opened",
    "Other",
    "OtherHome",
    "OtherInstance",
    "PaperId",
    "assemble_home",
    "open_home",
]

_EXPORTS = {
    "CommandTools": ("command_application", "CommandTools"),
    "asked": ("command_application", "asked"),
    "cmd_home": ("command_application", "cmd_home"),
    "Home": ("application", "Home"),
    "HomeNeeds": ("application", "HomeNeeds"),
    "HomeOptions": ("application", "HomeOptions"),
    "InstanceName": ("values", "InstanceName"),
    "Opened": ("start_application", "Opened"),
    "Other": ("contracts", "Other"),
    "OtherHome": ("contracts", "OtherHome"),
    "OtherInstance": ("contracts", "OtherInstance"),
    "PaperId": ("values", "PaperId"),
    "assemble_home": ("application", "assemble_home"),
    "open_home": ("start_application", "open_home"),
}


def __getattr__(name: str) -> object:
    """Load one declared contract without initializing the rest."""
    return load_contract(__name__, _EXPORTS, name)
