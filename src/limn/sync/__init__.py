"""Declared query, command and assembly surface of the sync capability."""

from typing import TYPE_CHECKING

from limn.platform.on_demand import load_contract

if TYPE_CHECKING:
    from .application import SyncSubsystem as SyncSubsystem, assemble_sync as assemble_sync
    from .run import PullShare as PullShare, SyncWatch as SyncWatch
    from .service import SyncContext as SyncContext

__all__ = ["PullShare", "SyncContext", "SyncSubsystem", "SyncWatch", "assemble_sync"]

_EXPORTS = {
    "PullShare": ("run", "PullShare"),
    "SyncContext": ("service", "SyncContext"),
    "SyncSubsystem": ("application", "SyncSubsystem"),
    "SyncWatch": ("run", "SyncWatch"),
    "assemble_sync": ("application", "assemble_sync"),
}


def __getattr__(name: str) -> object:
    """Load one declared contract without initializing unrelated routes or runtime resources."""
    return load_contract(__name__, _EXPORTS, name)
