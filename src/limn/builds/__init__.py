"""Declared, purpose-specific query and assembly surface of the builds capability."""

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .application import BuildSubsystem as BuildSubsystem, assemble_builds as assemble_builds
    from .contracts import (
        ElementFact as ElementFact,
        ElementSelection as ElementSelection,
        SelectionUnavailable as SelectionUnavailable,
    )
    from .office_container_service import (
        container_office as container_office,
        container_poppler as container_poppler,
        set_up_office as set_up_office,
        start_office as start_office,
    )
    from .page_folder_store import PageFolderCache as PageFolderCache
    from .published_maps import BuildMapCache as BuildMapCache
    from .queries import document_build_queries as document_build_queries, pin_build_queries as pin_build_queries
    from .tex_container_service import (
        TexContainers as TexContainers,
        container_tex as container_tex,
        start_tex as start_tex,
    )

__all__ = [
    "ElementFact",
    "ElementSelection",
    "SelectionUnavailable",
    "BuildMapCache",
    "BuildSubsystem",
    "PageFolderCache",
    "TexContainers",
    "assemble_builds",
    "container_office",
    "container_poppler",
    "container_tex",
    "document_build_queries",
    "pin_build_queries",
    "set_up_office",
    "start_office",
    "start_tex",
]

_EXPORTS = {
    "ElementFact": ("contracts", "ElementFact"),
    "ElementSelection": ("contracts", "ElementSelection"),
    "SelectionUnavailable": ("contracts", "SelectionUnavailable"),
    "BuildMapCache": ("published_maps", "BuildMapCache"),
    "BuildSubsystem": ("application", "BuildSubsystem"),
    "PageFolderCache": ("page_folder_store", "PageFolderCache"),
    "TexContainers": ("tex_container_service", "TexContainers"),
    "assemble_builds": ("application", "assemble_builds"),
    "container_office": ("office_container_service", "container_office"),
    "container_poppler": ("office_container_service", "container_poppler"),
    "container_tex": ("tex_container_service", "container_tex"),
    "document_build_queries": ("queries", "document_build_queries"),
    "pin_build_queries": ("queries", "pin_build_queries"),
    "set_up_office": ("office_container_service", "set_up_office"),
    "start_office": ("office_container_service", "start_office"),
    "start_tex": ("tex_container_service", "start_tex"),
}


def __getattr__(name: str) -> object:
    """Load only the requested contract, leaving storage and map models private."""
    if name not in _EXPORTS:
        raise AttributeError(name)
    module, symbol = _EXPORTS[name]
    return getattr(import_module(f".{module}", __name__), symbol)
