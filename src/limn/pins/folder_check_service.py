"""What is wrong with the pin files of a state folder, found without a server and without a change (`limn doctor`,
`limn status`).

A server goes on with what it can read, and says on stderr alone what it could not: a person sees a shorter list, or an
empty one, and no reason. This looks at the files themselves and names what is gone, where its words still are, and what
puts them back.
"""

import os
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeAlias

from limn.pins.store import line_text
from limn.pins.work_list_parse import listed_ids, numbers_text
from limn.platform.files import is_away
from limn.platform.sync_copies import copied_file
from limn.runtime.paths import PinFiles
from limn.runtime.trouble import Trouble

DAY_S = 86400
PUT_BACK = "Stop the server, put %s back from a backup, and start it again."
LINES_SHOWN = 5


@dataclass(frozen=True)
class PinLine:
    """One line that can be read: the number of its pin, and when its days in the Trash end (epoch seconds; None for a
    live pin and for an entry without a readable time)."""

    pid: int
    expires: float | None


ParseLine: TypeAlias = Callable[[str], PinLine | None]


@dataclass(frozen=True)
class PinRules:
    """The rules a server reads the files by: what the text of a line of pins.jsonl and of the Trash parses to, None for a line
    it skips; the days of the Trash; and how many seconds an entry past them stays in the file."""

    live: ParseLine
    dropped: ParseLine
    trash_days: int
    hold_s: float


@dataclass(frozen=True)
class Lines:
    """What a pin file holds: the lines that can be read, in their order, and the numbers of those that cannot."""

    pins: tuple[PinLine, ...]
    bad: tuple[int, ...]


@dataclass(frozen=True)
class CannotRead:
    """A file that is there and cannot be read, and the system's word for why."""

    why: str


FileRead: TypeAlias = Lines | CannotRead | None  # None: nobody has written the file


def read_lines(path: Path, parse: ParseLine) -> FileRead:
    """What the pin file at path holds, line for line."""
    try:
        stored = path.read_bytes().removeprefix(b"\xef\xbb\xbf").split(b"\n")
    except FileNotFoundError as error:
        return CannotRead(error.strerror or "") if is_away(path) else None
    except OSError as error:
        return CannotRead(error.strerror or str(error))
    pins: list[PinLine] = []
    bad: list[int] = []
    for number, (text, _) in enumerate(map(line_text, stored), 1):
        if not text.strip():
            continue
        if (pin := parse(text)) is None:
            bad.append(number)
        else:
            pins.append(pin)
    return Lines(tuple(pins), tuple(bad))


def _pins(read: FileRead) -> tuple[PinLine, ...]:
    """The lines that can be read, none when the file could not be."""
    match read:
        case Lines(pins):
            return pins
        case CannotRead() | None:
            return ()


def _bad(read: FileRead) -> tuple[int, ...]:
    """The numbers of the lines that cannot be read, none when the whole file could not be."""
    match read:
        case Lines(_, bad):
            return bad
        case CannotRead() | None:
            return ()


def _ids(read: FileRead) -> set[int]:
    """The numbers of the pins in what was read."""
    return {pin.pid for pin in _pins(read)}


def _lines_text(bad: tuple[int, ...]) -> str:
    """Line numbers as a sentence names them."""
    more = " and %d more" % (len(bad) - LINES_SHOWN) if len(bad) > LINES_SHOWN else ""
    return ("line " if len(bad) == 1 else "lines ") + ", ".join(map(str, bad[:LINES_SHOWN])) + more


def folder_troubles(state: Path, rules: PinRules) -> tuple[Trouble, ...]:
    """What is wrong with the pin files in the state folder, the worst first; nothing for a folder that is not there yet
    or that nobody left a pin in. Only reads. OSError when the folder cannot be listed."""
    files = PinFiles(state)
    if not state.is_dir():
        return ()
    names = sorted(os.listdir(state))
    # What names a pin is read before what holds it: a pin saved meanwhile is then no missing one.
    given, listed = _given(files.seq), _listed(files, names)
    live, trash = read_lines(files.pins_jsonl, rules.live), read_lines(files.dropped, rules.dropped)
    known = _ids(live) | _ids(trash)
    for name in names:
        if name.startswith("pins_") and name.endswith(".jsonl.bak"):  # what clear archived
            known |= _ids(read_lines(state / name, rules.live))
    return (
        *_unreadable(files, live, trash),
        *_vanished(files, given, listed, live, known),
        *_damaged(files, live, trash),
        *_repeated(live),
        *_set_aside(state, names, rules),
        *_copies(state, names, known, rules),
        *_clock(files, trash, rules),
    )


def _unreadable(files: PinFiles, live: FileRead, trash: FileRead) -> list[Trouble]:
    """The files the server needs and cannot open."""
    found: list[Trouble] = []
    do = "Make it a file that this account may read and write, or put it back from a backup."
    for path, read, meaning in (
        (files.pins_jsonl, live, "the server shows no pins and saves none"),
        (files.dropped, trash, "the Trash does not open and no pin can be deleted"),
    ):
        match read:
            case CannotRead(why):
                found.append(Trouble("%s cannot be read (%s): %s." % (path, why, meaning), do))
            case Lines() | None:
                pass
    try:
        files.seq.read_bytes()
    except FileNotFoundError:
        pass
    except OSError as error:
        what = "%s cannot be read (%s): no new pin can be saved." % (files.seq, error.strerror)
        found.append(Trouble(what, do))
    return found


def _given(path: Path) -> int:
    """The highest number that pins.seq says was given out, 0 when it does not say."""
    try:
        return int(path.read_text())
    except (OSError, ValueError):
        return 0


def _listed(files: PinFiles, names: list[str]) -> list[tuple[Path, frozenset[int]]]:
    """Every work list in the folder with the numbers of its pins: pins.md, and the ones kept because pins they name had
    vanished."""
    lists = [name for name in names if name.startswith("pins.md.lost-") and name.endswith(".bak")]
    found: list[tuple[Path, frozenset[int]]] = []
    for name in (files.pins_md.name, *lists):
        try:
            text = (files.state / name).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        found.append((files.state / name, listed_ids(text)))
    return found


def _vanished(
    files: PinFiles,
    given: int,
    listed: list[tuple[Path, frozenset[int]]],
    live: FileRead,
    known: set[int],
) -> list[Trouble]:
    """Pins that only a work list still names, and a file without any pin although numbers were given out."""
    found: list[Trouble] = []
    if type(live) is CannotRead:
        return found
    for path, ids in listed:
        if gone := ids - known:
            what = "%s no longer holds %s, and nobody deleted %s here. %s still has the notes."
            them = "it" if len(gone) == 1 else "them"
            found.append(
                Trouble(
                    what % (files.pins_jsonl, numbers_text(gone), them, path),
                    PUT_BACK % "pins.jsonl" + " Without a backup, enter them again from that list. Then move the list "
                    "out of the folder, if it is a .bak.",
                )
            )
    if given > 0 and not (found or known or _bad(live)):
        what = "%s holds no pin, although the numbers up to #%d were given out." % (files.pins_jsonl, given)
        found.append(Trouble(what, "If you did not delete them all: " + PUT_BACK % "pins.jsonl"))
    return found


def _damaged(files: PinFiles, live: FileRead, trash: FileRead) -> list[Trouble]:
    """Lines of today's files that the server skips."""
    found: list[Trouble] = []
    for path, read, where in ((files.pins_jsonl, live, "the list"), (files.dropped, trash, "the Trash")):
        if bad := _bad(read):
            what = (
                "%s of %s cannot be read, so %s lacks what stood there. The server keeps the file as it is now beside "
            )
            what += "it before it writes it again."
            found.append(
                Trouble(
                    what % (_lines_text(bad), path, where),
                    "Stop the server and repair the line, or put %s back from a backup." % path.name,
                )
            )
    return found


def _repeated(live: FileRead) -> list[Trouble]:
    """Numbers that more than one live pin has."""
    twice = [pid for pid, times in Counter(pin.pid for pin in _pins(live)).items() if times > 1]
    if not twice:
        return []
    what = "More than one pin has the number %s: only the first can be answered or closed." % numbers_text(twice)
    return [
        Trouble(what, "Stop the server and give the others a free number in pins.jsonl, above the one in pins.seq.")
    ]


def _set_aside(state: Path, names: list[str], rules: PinRules) -> list[Trouble]:
    """The copies the server kept because it could not read a line of the file it was about to write."""
    found: list[Trouble] = []
    for name in names:
        origin, mark, rest = name.partition(".corrupt-")
        if not (mark and rest.endswith(".bak") and origin in ("pins.jsonl", "pins.dropped.jsonl")):
            continue
        if bad := _bad(read_lines(state / name, rules.live if origin == "pins.jsonl" else rules.dropped)):
            what = "%s of %s could not be read when the server wrote %s again: what stood there is in this copy alone."
            found.append(
                Trouble(
                    what % (_lines_text(bad), state / name, origin),
                    "Read the words there and enter them again, then move the copy out of the folder.",
                )
            )
    return found


def _copies(state: Path, names: list[str], known: set[int], rules: PinRules) -> list[Trouble]:
    """Copies of the pin files that a sync program made, with the pins that only they have."""
    found: list[Trouble] = []
    for name in names:
        origin = copied_file(name, ("pins.jsonl", "pins.dropped.jsonl"))
        if origin is None:
            continue
        missing = _ids(read_lines(state / name, rules.live if origin == "pins.jsonl" else rules.dropped)) - known
        what = (
            "%s is a copy that a sync program made: another machine writes this folder too, and one of the two loses "
        )
        what += "its changes."
        if missing:
            what += " %s only in the copy." % (numbers_text(missing) + (" is" if len(missing) == 1 else " are"))
        found.append(
            Trouble(
                what % (state / name),
                "Let one machine alone run the server on this folder, and keep the folder out of the sync. Move the copy "
                "away once its pins are entered.",
            )
        )
    return found


def _clock(files: PinFiles, trash: FileRead, rules: PinRules) -> list[Trouble]:
    """Signs that this machine's clock is wrong or was: files from tomorrow, and Trash entries that were past their days
    long before upkeep saw them so, which a server that was off as long explains too."""
    now = time.time()
    date = time.strftime("%Y-%m-%d", time.localtime(now))
    found: list[Trouble] = []
    try:
        written = files.pins_jsonl.stat().st_mtime
    except OSError:
        written = 0.0
    if written > now + DAY_S:
        what = "%s was written on %s, but this machine's clock says it is %s: the clock is wrong now or was then."
        shown = time.strftime("%Y-%m-%d", time.localtime(written))
        found.append(Trouble(what % (files.pins_jsonl, shown, date), "Set the clock (`date` shows it)."))
    try:
        noted = float(int(files.dropped_due.read_text()))
    except (OSError, ValueError):
        return found
    late = [pin for pin in _pins(trash) if pin.expires is not None and pin.expires < noted - rules.hold_s]
    if late and noted <= now < noted + 2 * rules.hold_s:
        until = time.strftime("%Y-%m-%d", time.localtime(noted + rules.hold_s))
        what = "%d deleted pin(s) are long past their %d days, as this machine's clock says it is %s. They leave the "
        what += "Trash for good after %s."
        found.append(
            Trouble(
                what % (len(late), rules.trash_days, date, until),
                "If the clock is wrong, set it before that day, and they are back in the Trash.",
            )
        )
    return found
