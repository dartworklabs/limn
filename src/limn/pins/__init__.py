"""Declared query, command and assembly surface of the pins capability."""

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .application import PinSubsystem as PinSubsystem, assemble_pins as assemble_pins
    from .folder_check_application import pin_folder_troubles as pin_folder_troubles
    from .location.copies_store import SyncedCopies as SyncedCopies
    from .location.resolve import entry_marks as entry_marks, range_boxes as range_boxes
    from .location.source import TokenCache as TokenCache
    from .store import PinLines as PinLines

__all__ = [
    "PinLines",
    "PinSubsystem",
    "SyncedCopies",
    "TokenCache",
    "assemble_pins",
    "entry_marks",
    "pin_folder_troubles",
    "range_boxes",
]

_EXPORTS = {
    "PinLines": ("store", "PinLines"),
    "PinSubsystem": ("application", "PinSubsystem"),
    "SyncedCopies": ("location.copies_store", "SyncedCopies"),
    "TokenCache": ("location.source", "TokenCache"),
    "assemble_pins": ("application", "assemble_pins"),
    "entry_marks": ("location.resolve", "entry_marks"),
    "pin_folder_troubles": ("folder_check_application", "pin_folder_troubles"),
    "range_boxes": ("location.resolve", "range_boxes"),
}


def __getattr__(name: str) -> object:
    """Load one declared contract without initializing unrelated routes or runtime resources."""
    if name not in _EXPORTS:
        raise AttributeError(name)
    module, symbol = _EXPORTS[name]
    return getattr(import_module(f".{module}", __name__), symbol)
