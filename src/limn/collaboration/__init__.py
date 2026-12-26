"""Declared query, command and assembly surface of the collaboration capability."""

from typing import TYPE_CHECKING

from limn.platform.on_demand import load_contract

if TYPE_CHECKING:
    from .application import (
        CollaborationSubsystem as CollaborationSubsystem,
        assemble_collaboration as assemble_collaboration,
    )

__all__ = ["CollaborationSubsystem", "assemble_collaboration"]

_EXPORTS = {
    "CollaborationSubsystem": ("application", "CollaborationSubsystem"),
    "assemble_collaboration": ("application", "assemble_collaboration"),
}


def __getattr__(name: str) -> object:
    """Load one declared contract without initializing unrelated routes or runtime resources."""
    return load_contract(__name__, _EXPORTS, name)
