"""A paper's state folder copied while nobody writes it, and another put in its place (docs/handbook/home.md, §백업)."""

import hashlib
import json
import shutil
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path

from limn.home.contracts import CannotDo, Condition, Listening, Starting, Stopped
from limn.home.launch_service import Folders
from limn.home.summary_service import PaperDidNot, ask_paper
from limn.home.values import Moment, Origin, PaperId, PinsSeen, ReasonCode, Words
from limn.platform.files import FolderHold, HeldElsewhere, atomic_write, hold_exclusively
from limn.platform.json_parse import is_object
from limn.platform.values import is_int
from limn.runtime.paths import SERVE_LOCK_FILE, PinFiles
from limn.runtime.state_copy import copy_state

BEFORE = "state.before-"  # what was in the place of one that was put back
STAMP_LONG = len("20270101-090000")
OLD_CHECKOUT = "checkout.old"  # the repository that is being replaced
UNLISTED = ".arrived"  # in a state that an import put in its place and that the list does not name yet
NO_PINS = PinsSeen(hashlib.sha256().hexdigest())
NOBODY_KNOWS = PinsSeen("")  # no folder's pins are these: whoever compares them with some asks a person
_loads: Callable[[str], object] = json.loads
PATIENCE = 1200.0  # seconds: a server that starts holds its folder until its first build has ended


@dataclass(frozen=True)
class Copier:
    """Copies papers' states. A running server makes its copy itself, under its own locks."""

    folders: Folders
    condition: Callable[[PaperId], Condition]
    key: str
    patience: float = PATIENCE
    ended: Callable[[float], bool] = lambda wait: bool(time.sleep(wait))  # waits, and says whether to give up

    def __call__(self, paper: PaperId, to: Path) -> CannotDo | None:
        """Copy paper's state into the new folder to, or say why not."""
        until, why = time.monotonic() + self.patience, "서버가 답하지 않습니다"
        while True:
            shutil.rmtree(to, ignore_errors=True)  # what a try before this one left
            match self.condition(paper):
                case Listening(socket=socket):
                    try:
                        ask_paper(socket, self.key, "POST", "snapshot", {"to": str(to)})
                    except PaperDidNot as error:
                        why = str(error)
                    else:
                        return None
                case Starting() | Stopped():
                    if self._copied_here(paper, to):
                        return None
            if time.monotonic() > until or self.ended(0.5):
                return CannotDo(
                    ReasonCode("backup_failed"), Words("논문 %s 의 핀을 복사하지 못했습니다: %s" % (paper, why))
                )

    def _copied_here(self, paper: PaperId, to: Path) -> bool:
        """Copy the state of a server that does not run. False while one has the folder."""
        state = self.folders.state(paper)
        match hold_exclusively(state / SERVE_LOCK_FILE):
            case FolderHold() as hold:
                try:
                    copy_state(state, to)
                finally:
                    hold.release()
                return True
            case HeldElsewhere():
                return False


def last_number(state: Path) -> int:
    """The number of the last pin that was ever given out there; 0 for a folder that is not there. Where the file that
    counts them is missing or holds no number it is the highest one a pin there has, as the paper's own server has it."""
    files = PinFiles(state)
    try:
        return int(files.seq.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return max((*_numbers(files.pins_jsonl), *_numbers(files.dropped)), default=0)


def _numbers(pins: Path) -> list[int]:
    """The numbers of the pins in a file of them, which need not be there. A line that is no pin has none."""
    found: list[int] = []
    try:
        lines = pins.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return found
    for line in lines:
        try:
            pin = _loads(line)
        except ValueError:
            continue
        number = pin.get("id") if is_object(pin) else None
        if is_int(number):
            found.append(number)
    return found


def pins_seen(state: Path) -> PinsSeen:
    """What tells the pins of a state folder from others: the same answer means the same pins."""
    try:
        return PinsSeen(hashlib.sha256(PinFiles(state).pins_jsonl.read_bytes()).hexdigest())
    except FileNotFoundError:
        return NO_PINS


def runs_over(state: Path) -> bool:
    """Whether a server has the state folder, or nobody can tell. None has one that is not there."""
    if not state.is_dir():
        return False
    try:
        match hold_exclusively(state / SERVE_LOCK_FILE):
            case HeldElsewhere():
                return True
            case FolderHold() as hold:
                hold.release()
                return False
    except OSError:
        return True


def as_it_was(origin: Origin) -> bool:
    """Whether the instance a paper came from has nothing the paper lacks: it does not run, and its pins are those that
    came. An instance whose state folder is gone has nothing."""
    if not origin.state.is_dir():
        return True
    try:
        return not runs_over(origin.state) and pins_seen(origin.state) == origin.pins
    except OSError:
        return False


def same_instance(one: Origin | None, other: Origin | None) -> bool:
    """Whether both are one instance: a name can be given again to another, with a state folder of its own."""
    return one is not None and other is not None and (one.name, one.state) == (other.name, other.state)


def highest_number(folders: Folders, paper: PaperId, fresh: Path) -> int:
    """The highest pin number given out in the folder fresh, in paper's state or in one that was in its place before.
    OSError when one of them cannot be read."""
    return max(map(last_number, [fresh, folders.state(paper), *_before(folders, paper)]))


def _before(folders: Folders, paper: PaperId) -> list[Path]:
    """The states that were in the place of paper's, the latest last."""
    at = len(BEFORE)
    found = folders.paper(paper).glob(BEFORE + "*")
    return sorted(found, key=lambda path: (path.name[at : at + STAMP_LONG], len(path.name), path.name))


def put_aside_since(folders: Folders, paper: PaperId, moment: Moment) -> Path | None:
    """The latest state that was moved aside for another at this moment or after it."""
    since = stamp_of(moment)
    found = [path for path in _before(folders, paper) if path.name[len(BEFORE) :][:STAMP_LONG] >= since]
    return found[-1] if found else None


def stamp_of(moment: Moment) -> str:
    """A moment as it is in the name of a folder."""
    return moment.translate(str.maketrans({" ": "-", "-": "", ":": ""}))


def mend(folders: Folders, paper: PaperId) -> tuple[Path, ...]:
    """Put back what was moved aside when its successor never took its place: the home, or the machine, ended between two
    renames. Answers the folders that are there again. No server of paper runs."""
    checkout, old = folders.checkout(paper), folders.paper(paper) / OLD_CHECKOUT
    mended: list[Path] = []
    for place, aside in ((folders.state(paper), _before(folders, paper)[-1:]), (checkout, [old])):
        if not place.exists() and aside and aside[0].is_dir():
            aside[0].rename(place)
            mended.append(place)
    return tuple(mended)


def replace_checkout(folders: Folders, paper: PaperId, fresh: Path) -> None:
    """Put the repository fetched to fresh in the place of paper's, whose server does not run. OSError with the earlier
    one in its place again when that cannot be done."""
    checkout, old = folders.checkout(paper), folders.paper(paper) / OLD_CHECKOUT
    if checkout.exists():
        shutil.rmtree(old, ignore_errors=True)
        checkout.rename(old)
    try:
        fresh.rename(checkout)
    except OSError:
        mend(folders, paper)
        raise
    shutil.rmtree(old, ignore_errors=True)


def put_state(folders: Folders, paper: PaperId, fresh: Path, stamp: str) -> Path | None:
    """Put the folder fresh in the place of paper's state, whose server does not run. What was there keeps its files
    under another name, which is the answer. Numbers go on from the highest one anybody has seen: a pin number in a
    message never means another pin. OSError, with nothing changed, when that number cannot be read."""
    state = folders.state(paper)
    number = highest_number(folders, paper, fresh)
    if number:
        atomic_write(PinFiles(fresh).seq, "%d" % number, 0o600)
    if not state.exists():
        state.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fresh.rename(state)
        return None
    kept = _free_aside(state, stamp)
    state.rename(kept)
    try:
        fresh.rename(state)
    except OSError:
        kept.rename(state)
        raise
    return kept


def _free_aside(state: Path, stamp: str) -> Path:
    """The name that what is in state's place gets."""
    kept, number = state.with_name(BEFORE + stamp), 2
    while kept.exists():
        kept, number = state.with_name("%s%s-%d" % (BEFORE, stamp, number)), number + 1
    return kept


def put_arrival(folders: Folders, paper: PaperId, fresh: Path, stamp: str) -> Path | None:
    """put_state for an instance that comes in, which is undone (take_back) until the list names its paper (arrived):
    the home may end in between."""
    state = folders.state(paper)
    aside = _free_aside(state, stamp).name if state.exists() else ""
    atomic_write(fresh / UNLISTED, aside, 0o600)
    return put_state(folders, paper, fresh, stamp)


def arrived(folders: Folders, paper: PaperId) -> None:
    """The list names the paper: what was put in its place stays."""
    (folders.state(paper) / UNLISTED).unlink(missing_ok=True)


def unsettled(folders: Folders, paper: PaperId, aside: Path | None) -> None:
    """What put_arrival put in its place goes again: until that is done, the next start of the home does it."""
    atomic_write(folders.state(paper) / UNLISTED, "" if aside is None else aside.name, 0o600)


def never_listed(folders: Folders, listed: Collection[PaperId]) -> tuple[PaperId, ...]:
    """Papers that the list does not know, whose folder has an arrival that nothing made room for and nothing else."""
    try:
        found = [PaperId(path.name) for path in (folders.data / "papers").iterdir() if path.name not in listed]
    except FileNotFoundError:
        return ()
    marks = {paper: folders.state(paper) / UNLISTED for paper in found}
    return tuple(
        paper
        for paper, mark in marks.items()
        if mark.is_file() and mark.stat().st_size == 0 and len(list(folders.paper(paper).iterdir())) == 1
    )


def take_back(folders: Folders, paper: PaperId) -> None:
    """Undo put_arrival when the list never came to name the paper; nothing for a state that was not just put there. No
    server of paper runs."""
    try:
        aside = (folders.state(paper) / UNLISTED).read_text(encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError):
        return
    kept = folders.paper(paper) / aside
    if not aside:
        put_back(folders, paper, None)
    elif aside.startswith(BEFORE) and "/" not in aside and kept.is_dir():
        put_back(folders, paper, kept)


def put_back(folders: Folders, paper: PaperId, kept: Path | None) -> None:
    """Undo put_state: what was put there goes, and what it answered takes its place again. No server of paper runs."""
    state = folders.state(paper)
    shutil.rmtree(state, ignore_errors=True)
    if kept is not None:
        kept.rename(state)
