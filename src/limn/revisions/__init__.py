"""Declared query, command and assembly surface of the revisions capability."""

from typing import TYPE_CHECKING

from limn.platform.on_demand import load_contract

if TYPE_CHECKING:
    from .application import RevisionSubsystem as RevisionSubsystem, assemble_revisions as assemble_revisions
    from .context import RevisionJobs as RevisionJobs, ScopeCache as ScopeCache

__all__ = ["RevisionJobs", "ScopeCache", "RevisionSubsystem", "assemble_revisions"]

_EXPORTS = {
    "RevisionJobs": ("context", "RevisionJobs"),
    "ScopeCache": ("context", "ScopeCache"),
    "RevisionSubsystem": ("application", "RevisionSubsystem"),
    "assemble_revisions": ("application", "assemble_revisions"),
}


def __getattr__(name: str) -> object:
    """Load one declared contract without initializing unrelated routes or runtime resources."""
    return load_contract(__name__, _EXPORTS, name)
