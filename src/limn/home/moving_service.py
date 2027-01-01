"""An instance of its own becomes a paper of the home (docs/handbook/home.md, §쓰던 인스턴스 옮기기). Its state folder is
only read, so it goes on as it was when anything fails."""

import filecmp
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from limn.home.adding_service import Added, PaperDesk
from limn.home.archive_store import clear
from limn.home.contracts import Arrival, CannotDo, Listening, NoPaper, Starting, Stopped
from limn.home.launch_service import Folders
from limn.home.state_service import put_state
from limn.home.summary_parse import Summary
from limn.home.values import Failed, Paper, PaperId, ReasonCode, Words
from limn.platform.files import FolderHold, HeldElsewhere, hold_exclusively
from limn.runtime.paths import SERVE_LOCK_FILE
from limn.runtime.state_copy import copy_state

PATIENCE = 2400.0  # seconds: its repository may be fetched, and its first build may take as long as a build may
# A home has these for all its papers; the instance's own stay behind.
PEOPLE_AND_TOKENS = frozenset({"people.json", "access.json", "tokens.json"})


@dataclass
class Mover:
    """Takes instances in. summary asks a paper's server what it has."""

    desk: PaperDesk
    folders: Folders
    summary: Callable[[PaperId], Summary | None]
    stamp: Callable[[], str]
    patience: float = PATIENCE
    pause: float = 0.5
    _copies: Path = field(init=False)

    def __post_init__(self) -> None:
        """Copies are made beside the papers, so that putting one in its place is one rename."""
        self._copies = self.folders.data / ".arriving"

    def __call__(self, arrival: Arrival) -> Paper | CannotDo:
        """Copy the state, put the paper on the list, and compare what its server says with what was there. On any
        difference the paper and its copy go."""
        try:
            held = hold_exclusively(arrival.state / SERVE_LOCK_FILE)
        except OSError as error:
            return _not_moved("상태 폴더를 열 수 없습니다: %s" % error)
        match held:
            case HeldElsewhere():
                return _not_moved("원래 서버가 아직 상태 폴더를 쓰고 있습니다")
            case FolderHold():
                pass
        try:
            here = self._here(arrival)
            return self._moved(arrival) if here is None else self._finished(here, arrival)
        finally:
            held.release()

    def _here(self, arrival: Arrival) -> Paper | None:
        """The paper the instance became already: whoever brought it in did not hear so, because the home ended."""
        same = (paper for paper in self.desk.listed() if paper.instance == arrival.instance)
        return next((paper for paper in same if paper.former == arrival.paper.former), None)

    def _finished(self, paper: Paper, arrival: Arrival) -> Paper | CannotDo:
        """Say that it came, once its server has every pin of the instance. It may have more by now."""
        if type(paper.standing) is Failed:
            self.desk.retry(paper.id, None)
        why = self._compared(paper.id, arrival, True)
        return paper if why is None else why

    def _moved(self, arrival: Arrival) -> Paper | CannotDo:
        """Copy, list, start and compare."""
        copy = self._copies / arrival.instance
        clear(copy)
        try:
            copy_state(arrival.state, copy, PEOPLE_AND_TOKENS.__contains__)
            if (wrong := _differs(arrival.state, copy)) is not None:
                return _not_moved("복사본이 원본과 다릅니다: %s" % wrong)

            def settle(wanted: PaperId) -> None:
                """Put the copy in the paper's place."""
                put_state(self.folders, wanted, copy, self.stamp())

            match self.desk.put(arrival.paper, arrival.instance, settle):
                case CannotDo() as why:
                    return why
                case Added(paper=paper, restored=restored):
                    pass
        except (OSError, ValueError) as error:
            return _not_moved("상태 폴더를 복사하지 못했습니다: %s" % error)
        finally:
            clear(copy)
        self.desk.begin(paper.id)
        why = self._compared(paper.id, arrival)
        if why is None:
            self.desk.moved()
            return self.desk.paper(paper.id) or paper
        if restored:
            self.desk.remove(paper.id, lambda _paper: True)  # its earlier pins stay beside what came now
        else:
            self.desk.forget(paper.id)
        return why

    def _compared(self, wanted: PaperId, arrival: Arrival, or_more: bool = False) -> CannotDo | None:
        """Wait until the paper's server says what it has, and compare. or_more takes pins made since."""
        until = time.monotonic() + self.patience
        while time.monotonic() < until:
            match self.desk.reach(wanted):
                case Stopped(words=words):
                    paper = self.desk.paper(wanted)
                    if words or (paper is not None and type(paper.standing) is Failed):
                        return _not_moved(words)
                case NoPaper():
                    return _not_moved("옮기는 동안 목록에서 빠졌습니다")
                case Listening():
                    if (says := self.summary(wanted)) is not None:
                        if (says.pins, says.open) == (arrival.pins, arrival.open):
                            return None
                        if or_more and says.pins >= arrival.pins:
                            return None
                        return _not_moved(
                            "핀 수가 다릅니다: 원본 %d개(열림 %d), 옮긴 것 %d개(열림 %d)"
                            % (arrival.pins, arrival.open, says.pins, says.open)
                        )
                case Starting():
                    pass
            time.sleep(self.pause)
        return _not_moved("새 서버가 제때 답하지 않습니다")


def _not_moved(why: str) -> CannotDo:
    """Nothing came, for this reason."""
    return CannotDo(ReasonCode("import_failed"), Words("가져오지 못했습니다: %s" % why))


def _differs(state: Path, copy: Path) -> str | None:
    """The first file of the copy that is not what it was copied from."""
    for path in sorted(copy.rglob("*")):
        name = path.relative_to(copy)
        if path.is_file() and not filecmp.cmp(state / name, path, shallow=False):
            return str(name)
    return None
