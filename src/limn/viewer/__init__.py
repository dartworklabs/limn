"""Declared query, command and assembly surface of the viewer capability."""

from typing import TYPE_CHECKING

from limn.platform.on_demand import load_contract

if TYPE_CHECKING:
    from .application import assemble_viewer as assemble_viewer
    from .assemble import (
        ServedViewer as ServedViewer,
        default_pdfjs_dir as default_pdfjs_dir,
        read_viewer as read_viewer,
        serve_viewer as serve_viewer,
    )
    from .shared_application import read_shared_look as read_shared_look

__all__ = ["ServedViewer", "assemble_viewer", "default_pdfjs_dir", "read_shared_look", "read_viewer", "serve_viewer"]

_EXPORTS = {
    "ServedViewer": ("assemble", "ServedViewer"),
    "assemble_viewer": ("application", "assemble_viewer"),
    "default_pdfjs_dir": ("assemble", "default_pdfjs_dir"),
    "read_shared_look": ("shared_application", "read_shared_look"),
    "read_viewer": ("assemble", "read_viewer"),
    "serve_viewer": ("assemble", "serve_viewer"),
}


def __getattr__(name: str) -> object:
    """Load one declared contract without initializing unrelated routes or runtime resources."""
    return load_contract(__name__, _EXPORTS, name)
