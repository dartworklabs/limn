"""An instance of its own becomes a paper of the home (docs/handbook/home.md, §쓰던 인스턴스 옮기기). Its state folder is
only read, so it goes on as it was when anything fails."""

import filecmp
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from limn.home.adding_service import Added, PaperDesk, Refused
from limn.home.archive_store import clear
from limn.home.contracts import Arrival, Arrived, CannotDo, Listening, NoPaper, Starting, Stopped
from limn.home.launch_service import Folders
from limn.home.state_service import NO_PINS, pins_seen, put_back, put_state
from limn.home.summary_parse import Summary
from limn.home.values import Failed, Origin, Paper, PaperId, PinsSeen, ReasonCode, Words
from limn.platform.files import FolderHold, HeldElsewhere, hold_exclusively
from limn.runtime.paths import SERVE_LOCK_FILE
from limn.runtime.state_copy import copy_state

PATIENCE = 2400.0  # seconds: its repository may be fetched, and its first build may take as long as a build may
AHEAD = (
    "%s 은(는) 이미 이 홈의 논문 %s 인데, 그 뒤에 원래 인스턴스의 핀이 바뀌었습니다. "
    "원래 인스턴스의 핀으로 바꾸려면: limn home remove %s, 그다음 limn home import %s --replace"
)
APART = (
    "이 홈에서 뺀 논문 %s 에 원래 인스턴스에 없는 핀이 있습니다. 그 핀을 쓰려면 같은 원고를 목록에 다시 더하고, "
    "원래 인스턴스의 핀으로 바꾸려면: limn home import %s --replace"
)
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

    def __call__(self, arrival: Arrival) -> Arrived | CannotDo:
        """Copy the state, put the paper on the list, and compare what its server says with what was there. On any
        difference the paper and its copy go. Pins that were made on one side alone are never passed over in silence:
        the instance that is a paper already must be as it was when it came, and a paper that was taken off the list
        comes back with its own pins then, or is asked about."""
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
            origin = Origin(arrival.instance, arrival.state, pins_seen(arrival.state))
            for paper in self.desk.listed():
                if paper.origin is not None and paper.origin.name == arrival.instance:
                    return self._finished(paper, origin, arrival)
            return self._moved(replace(arrival, paper=replace(arrival.paper, origin=origin)), origin.pins)
        except OSError as error:
            return _not_moved("핀을 읽을 수 없습니다: %s" % error)
        finally:
            held.release()

    def _finished(self, paper: Paper, origin: Origin, arrival: Arrival) -> Arrived | CannotDo:
        """The instance is a paper already: whoever brought it in did not hear so, because the home ended. Say that it
        came, once its server answers. Its pins have gone on since, so they are not counted again."""
        if origin != paper.origin:
            return _not_moved(AHEAD % (arrival.instance, paper.id, paper.id, arrival.instance))
        if type(paper.standing) is Failed:
            self.desk.retry(paper.id, None)
        why = self._compared(paper.id, None)
        return Arrived(paper) if why is None else why

    def _keeps_its_own(self, before: Paper, arrival: Arrival, seen: PinsSeen) -> bool:
        """Whether a paper that was taken off the list comes back with the pins it had here: the instance has none that
        it lacks. Refused when each has pins of its own, unless the instance's may replace the others."""
        origin, mine = before.origin, pins_seen(self.folders.state(before.id))
        known = origin.pins if origin is not None and origin.name == arrival.instance else None
        if seen == known:
            return True
        if mine in (NO_PINS, seen, known) or arrival.replace:
            return False
        raise Refused(_not_moved(APART % (before.id, arrival.instance)))

    def _nothing_hidden(self, wanted: PaperId, arrival: Arrival) -> None:
        """Refuse a new paper beside one that the instance was before, from another source, and that has pins of its own."""
        for past in self.desk.registry.now().listed:
            origin = past.origin
            if origin is None or origin.name != arrival.instance or past.id == wanted or arrival.replace:
                continue
            if pins_seen(self.folders.state(past.id)) not in (NO_PINS, origin.pins):
                raise Refused(_not_moved(APART % (past.id, arrival.instance)))

    def _moved(self, arrival: Arrival, seen: PinsSeen) -> Arrived | CannotDo:
        """Copy, list, start and compare."""
        copy, kept, own = self._copies / arrival.instance, list[Path](), list[Paper]()
        clear(copy)
        try:
            copy_state(arrival.state, copy, PEOPLE_AND_TOKENS.__contains__)
            if (wrong := _differs(arrival.state, copy)) is not None:
                return _not_moved("복사본이 원본과 다릅니다: %s" % wrong)

            def settle(wanted: PaperId, before: Paper | None) -> None:
                """Put the copy in the paper's place, unless what is there is more."""
                self._nothing_hidden(wanted, arrival)
                if before is not None and self._keeps_its_own(before, arrival, seen):
                    own.append(before)
                elif (aside := put_state(self.folders, wanted, copy, self.stamp())) is not None:
                    kept.append(aside)

            match self.desk.put(arrival.paper, settle):
                case CannotDo() as why:
                    return why
                case Added(paper=paper) as added:
                    pass
        except (OSError, ValueError) as error:
            return _not_moved("상태 폴더를 복사하지 못했습니다: %s" % error)
        finally:
            clear(copy)
        self.desk.begin(paper.id)
        why = self._compared(paper.id, None if own else arrival)
        if why is None:
            self.desk.moved()
            return Arrived(self.desk.paper(paper.id) or paper, kept[0] if kept else None)

        def undo() -> None:
            """What was there before takes its place again."""
            for aside in kept:
                put_back(self.folders, paper.id, aside)

        self.desk.forget(added, undo)
        return why

    def _compared(self, wanted: PaperId, arrival: Arrival | None) -> CannotDo | None:
        """Wait until the paper's server says what it has, and compare that with what arrived; None takes any answer."""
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
                        if arrival is None or (says.pins, says.open) == (arrival.pins, arrival.open):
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
