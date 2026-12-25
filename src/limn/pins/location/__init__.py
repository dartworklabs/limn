"""Pin operations load adapters only when a declared export is requested."""

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .copies_store import SyncedCopies as SyncedCopies
    from .resolve import PickContext as PickContext, entry_marks as entry_marks, range_boxes as range_boxes
    from .routes import POST_PATH as PICK_PATH, get as get_route, post as post_route
    from .service import PinLocationService as PinLocationService
    from .source import TokenCache as TokenCache

__all__ = [
    "PICK_PATH",
    "PickContext",
    "PinLocationService",
    "SyncedCopies",
    "TokenCache",
    "entry_marks",
    "get_route",
    "post_route",
    "range_boxes",
]

_EXPORTS = {
    "PickContext": ("resolve", "PickContext"),
    "entry_marks": ("resolve", "entry_marks"),
    "range_boxes": ("resolve", "range_boxes"),
    "PICK_PATH": ("routes", "POST_PATH"),
    "get_route": ("routes", "get"),
    "post_route": ("routes", "post"),
    "PinLocationService": ("service", "PinLocationService"),
    "SyncedCopies": ("copies_store", "SyncedCopies"),
    "TokenCache": ("source", "TokenCache"),
}


def __getattr__(name: str) -> object:
    """Resolve one public pin operation without loading unrelated HTTP services."""
    if name not in _EXPORTS:
        raise AttributeError(name)
    module, symbol = _EXPORTS[name]
    return getattr(import_module(f".{module}", __name__), symbol)
