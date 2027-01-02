"""The pins a manuscript was left with under the path it had before (docs/handbook/operations.md §원고를 옮길 때).

`limn serve` names its state folder after the path of the manuscript folder, so a folder that was renamed or moved is
served with a new, empty one, and all its pins seem gone. They are in the folder named after the old path. It is known
by what its pins say: they were left below a folder that is not there any more, and the text one of them was put on
stands in the same file below this one. Nothing is moved or written here; the person is told where the pins are.
"""

import shlex
from dataclasses import dataclass
from pathlib import Path

from limn.administration.doctor_answer_parse import LeftPin, pins_left
from limn.platform.files import BadPath, ManuscriptFile, ManuscriptReadError, NotAFile, OutsideTree, file_in_tree
from limn.runtime.paths import PinFiles
from limn.runtime.startup import state_dir

FOLDERS = 500  # state folders looked into, the last written first
PINS_BYTES = 32 * 2**20  # of one pins.jsonl
FILE_BYTES = 4 * 2**20  # of one manuscript file
TELLING = 12  # letters and digits a line needs to be known by itself


@dataclass(frozen=True)
class EarlierState:
    """A state folder with pins of this manuscript, the path the manuscript had then, and those pins."""

    folder: Path
    manuscript: Path
    pins: tuple[LeftPin, ...]


def earlier_states(manuscript: Path, data_home: Path) -> tuple[EarlierState, ...]:
    """The state folders `limn serve` made for this manuscript while it was at another path, the last written first."""
    usual = state_dir(None, manuscript, data_home)
    try:
        beside = [folder for folder in usual.parent.iterdir() if folder != usual]
    except OSError:
        return ()
    written = sorted(((_written(folder), folder) for folder in beside), reverse=True)[:FOLDERS]
    found = (_left_in(folder, manuscript) for when, folder in written if when > 0)
    return tuple(state for state in found if state is not None)


def earlier_lines(state: Path, manuscript: Path, data_home: Path) -> list[str]:
    """What the start of `limn serve` says when its state folder is the usual one, has no pins, and an earlier path of
    the manuscript has some; nothing otherwise."""
    if state != state_dir(None, manuscript, data_home) or _written(state) > 0:
        return []
    return [
        line
        for earlier in earlier_states(manuscript, data_home)[:1]
        for line in (
            "note        this manuscript was at %s before, and its pins (%d) are kept under that path."
            % (earlier.manuscript, len(earlier.pins)),
            "            To go on with them, stop this server and start it with --state-dir %s"
            % shlex.quote(str(earlier.folder)),
        )
    ]


def _written(folder: Path) -> float:
    """When the pins of a state folder were last written, 0 for a folder without any."""
    try:
        stat = PinFiles(folder).pins_jsonl.stat()
    except OSError:
        return 0.0
    return stat.st_mtime if 0 < stat.st_size <= PINS_BYTES else 0.0


def _left_in(folder: Path, manuscript: Path) -> EarlierState | None:
    """What a state folder has of this manuscript, None when it is another's or its manuscript is still at its place."""
    try:
        pins = pins_left(PinFiles(folder).pins_jsonl.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    roots = list(dict.fromkeys(pin.root for pin in pins))
    if len(roots) != 1 or roots[0].exists() or not _stands_in(manuscript, pins, folder):
        return None
    return EarlierState(folder, roots[0], pins)


def _stands_in(manuscript: Path, pins: tuple[LeftPin, ...], state: Path) -> bool:
    """Whether the first line of the text of one of pins, which state keeps, is a line of its file below manuscript. Files
    that have the same names, as a main.tex has in every manuscript, tell nothing."""
    lines: dict[Path, frozenset[str]] = {}
    for pin in pins:
        if sum(map(str.isalnum, pin.head)) < TELLING:
            continue
        if pin.below not in lines:
            lines[pin.below] = _lines(pin.below, manuscript, state)
        if pin.head in lines[pin.below]:
            return True
    return False


def _lines(file: Path, manuscript: Path, state: Path) -> frozenset[str]:
    """The lines of a file below manuscript as a pin counts them, the paragraphs of a Word or Hangul file too, each run of
    white space one space; none for a file that cannot be read or that a link takes out of the folder."""
    match file_in_tree(str(file), manuscript, state):
        case ManuscriptFile() as found:
            try:
                read = [] if found.path.stat().st_size > FILE_BYTES else found.snapshot_checked()[0]
            except (ManuscriptReadError, OSError):
                return frozenset()
            return frozenset(" ".join(line.split()) for line in read)
        case BadPath() | OutsideTree() | NotAFile():
            return frozenset()
