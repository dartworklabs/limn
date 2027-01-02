"""Declared query, command and assembly surface of the documents capability."""

from typing import TYPE_CHECKING

from limn.platform.on_demand import load_contract

if TYPE_CHECKING:
    from .application import DocumentsSubsystem as DocumentsSubsystem, assemble_documents as assemble_documents
    from .home_service import HomeSummary as HomeSummary
    from .reads import MetaSettings as MetaSettings

__all__ = ["DocumentsSubsystem", "HomeSummary", "MetaSettings", "assemble_documents"]

_EXPORTS = {
    "DocumentsSubsystem": ("application", "DocumentsSubsystem"),
    "HomeSummary": ("home_service", "HomeSummary"),
    "MetaSettings": ("reads", "MetaSettings"),
    "assemble_documents": ("application", "assemble_documents"),
}


def __getattr__(name: str) -> object:
    """Load one declared contract without initializing unrelated routes or runtime resources."""
    return load_contract(__name__, _EXPORTS, name)
