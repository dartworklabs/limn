"""Declared, purpose-specific query and assembly surface of the builds capability."""

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .application import BuildSubsystem as BuildSubsystem, assemble_builds as assemble_builds
    from .artifacts import BuildMapCache as BuildMapCache, PageFolderCache as PageFolderCache
    from .contracts import (
        ElementFact as ElementFact,
        ElementSelection as ElementSelection,
        SelectionUnavailable as SelectionUnavailable,
    )
    from .office_container_service import (
        InContainer as InContainer,
        NoOfficeTools as NoOfficeTools,
        OnHost as OnHost,
        docker_here as docker_here,
        find_tools as find_tools,
        make_office_image as make_office_image,
        start_office as start_office,
    )
    from .queries import document_build_queries as document_build_queries, pin_build_queries as pin_build_queries
    from .tex_container_service import TexContainers as TexContainers, start_tex as start_tex

__all__ = [
    "ElementFact",
    "ElementSelection",
    "SelectionUnavailable",
    "BuildMapCache",
    "BuildSubsystem",
    "InContainer",
    "NoOfficeTools",
    "OnHost",
    "PageFolderCache",
    "TexContainers",
    "assemble_builds",
    "docker_here",
    "document_build_queries",
    "find_tools",
    "make_office_image",
    "pin_build_queries",
    "start_office",
    "start_tex",
]

_EXPORTS = {
    "ElementFact": ("contracts", "ElementFact"),
    "ElementSelection": ("contracts", "ElementSelection"),
    "SelectionUnavailable": ("contracts", "SelectionUnavailable"),
    "BuildMapCache": ("artifacts", "BuildMapCache"),
    "BuildSubsystem": ("application", "BuildSubsystem"),
    "InContainer": ("office_container_service", "InContainer"),
    "NoOfficeTools": ("office_container_service", "NoOfficeTools"),
    "OnHost": ("office_container_service", "OnHost"),
    "PageFolderCache": ("artifacts", "PageFolderCache"),
    "TexContainers": ("tex_container_service", "TexContainers"),
    "assemble_builds": ("application", "assemble_builds"),
    "docker_here": ("office_container_service", "docker_here"),
    "document_build_queries": ("queries", "document_build_queries"),
    "find_tools": ("office_container_service", "find_tools"),
    "make_office_image": ("office_container_service", "make_office_image"),
    "pin_build_queries": ("queries", "pin_build_queries"),
    "start_office": ("office_container_service", "start_office"),
    "start_tex": ("tex_container_service", "start_tex"),
}


def __getattr__(name: str) -> object:
    """Load only the requested contract, leaving storage and map models private."""
    if name not in _EXPORTS:
        raise AttributeError(name)
    module, symbol = _EXPORTS[name]
    return getattr(import_module(f".{module}", __name__), symbol)
