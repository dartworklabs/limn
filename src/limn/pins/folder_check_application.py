"""The check of a state folder's pin files (folder_check_service) with the record rules and the Trash's days that a
server goes by, so that it calls unreadable exactly what a server skips."""

import threading
from pathlib import Path

from limn.pins.folder_check_service import PinLine, PinRules, folder_troubles
from limn.pins.home_answer import pin_tally
from limn.pins.model import DonePin, OpenPin, ReviewPin, TrashedPin
from limn.pins.record import Broken, parse_record, parse_trashed
from limn.pins.retention import TRASH_DAYS, TRASH_HOLD_S, expires_ts
from limn.pins.store import PinReader, line_value
from limn.runtime.documents import DOC_KEY_RE
from limn.runtime.paths import PinFiles
from limn.runtime.trouble import Trouble
from limn.security.people_parse import is_actor


def _live(text: str) -> PinLine | None:
    """A line of pins.jsonl as the server reads it, None for one it skips."""
    match line_value(text, lambda value: parse_record(value, DOC_KEY_RE.fullmatch, is_actor))[0]:
        case Broken():
            return None
        case (OpenPin() | ReviewPin() | DonePin()) as pin:
            return PinLine(pin.core.pid, None)


def _dropped(text: str) -> PinLine | None:
    """A line of the Trash as the server reads it, None for one it skips."""
    match line_value(text, lambda value: parse_trashed(value, DOC_KEY_RE.fullmatch, is_actor))[0]:
        case Broken():
            return None
        case TrashedPin() as entry:
            return PinLine(entry.pin.core.pid, expires_ts(entry, TRASH_DAYS))


def folder_tally(state: Path) -> dict[str, object]:
    """How many pins the state folder holds and how many are open, as a server of it would say (pin_tally). Only reads;
    nothing for a folder nobody left a pin in."""
    if not state.is_dir():
        return pin_tally(())
    reader = PinReader(
        PinFiles(state),
        threading.RLock(),
        lambda value: parse_record(value, DOC_KEY_RE.fullmatch, is_actor),
        lambda value: parse_trashed(value, DOC_KEY_RE.fullmatch, is_actor),
    )
    return pin_tally(reader.read_pins()[0])


def pin_folder_troubles(state: Path) -> tuple[Trouble, ...]:
    """What is wrong with the pin files in the state folder, the worst first; nothing for a folder that is not there yet
    or that nobody left a pin in. Only reads. OSError when the folder cannot be listed."""
    return folder_troubles(state, PinRules(_live, _dropped, TRASH_DAYS, TRASH_HOLD_S))
