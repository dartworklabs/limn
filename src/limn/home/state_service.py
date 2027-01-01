"""A paper's state folder copied while nobody writes it, and another put in its place (docs/handbook/home.md, §백업)."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from limn.home.contracts import CannotDo, Condition, Listening, Starting, Stopped
from limn.home.launch_service import Folders
from limn.home.summary_service import PaperDidNot, ask_paper
from limn.home.values import PaperId, ReasonCode, Words
from limn.platform.files import FolderHold, HeldElsewhere, atomic_write, hold_exclusively
from limn.runtime.paths import SERVE_LOCK_FILE, PinFiles
from limn.runtime.state_copy import copy_state

BEFORE = "state.before-"  # what was in the place of one that was put back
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
    """The number of the last pin that was ever given out there; 0 for a folder that is not there."""
    try:
        return int(PinFiles(state).seq.read_text(encoding="utf-8").strip() or "0")
    except FileNotFoundError:
        return 0


def put_state(folders: Folders, paper: PaperId, fresh: Path, stamp: str) -> Path | None:
    """Put the folder fresh in the place of paper's state, whose server does not run. What was there keeps its files
    under another name, which is the answer. Numbers go on from the highest one anybody has seen: a pin number in a
    message never means another pin. ValueError or OSError, with nothing changed, when that number cannot be read."""
    state = folders.state(paper)
    others = [state, *folders.paper(paper).glob(BEFORE + "*")]
    number = max(map(last_number, [fresh, *others]))
    if number:
        atomic_write(PinFiles(fresh).seq, "%d" % number, 0o600)
    if not state.exists():
        state.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fresh.rename(state)
        return None
    kept, number = state.with_name(BEFORE + stamp), 2
    while kept.exists():
        kept, number = state.with_name("%s%s-%d" % (BEFORE, stamp, number)), number + 1
    state.rename(kept)
    fresh.rename(state)
    return kept
