"""An instance of its own becomes a paper of the home (docs/handbook/home.md, §쓰던 인스턴스 옮기기). Its state folder is
only read, so it goes on as it was when anything fails."""

import filecmp
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from limn.home.adding_service import Added, PaperDesk, Refused
from limn.home.archive_store import clear
from limn.home.contracts import (
    Arrival,
    Arrived,
    CannotDo,
    Chosen,
    Listening,
    NoPaper,
    PinsNotSaid,
    PinsOfHome,
    PinsOfInstance,
    Starting,
    Stopped,
    Wanted,
)
from limn.home.launch_service import Folders
from limn.home.readers_service import Adder
from limn.home.rules import counts_alike
from limn.home.state_service import (
    NO_PINS,
    arrived,
    pins_seen,
    put_arrival,
    put_aside_since,
    put_back,
    same_instance,
    take_back,
    unsettled,
)
from limn.home.summary_parse import Summary
from limn.home.values import (
    Failed,
    FolderSource,
    GithubSource,
    InstanceName,
    Origin,
    Paper,
    PaperId,
    PinsSeen,
    ReasonCode,
    Words,
)
from limn.platform.files import FolderHold, HeldElsewhere, hold_exclusively
from limn.runtime.paths import SERVE_LOCK_FILE
from limn.runtime.state_copy import copy_state

PATIENCE = 2400.0  # seconds: its repository may be fetched, and its first build may take as long as a build may
FREE_IN = 60.0  # seconds: the server of a paper that was just taken off the list may still be ending
# {home} and {instance} are the commands that settle whose pins the paper gets (_choices).
AHEAD = (
    "{name} 은(는) 이미 이 홈의 논문 {paper} 인데, 그 뒤에 원래 인스턴스의 핀이 바뀌었습니다. "
    "홈의 핀을 계속 쓰려면: {home}. 원래 인스턴스의 핀으로 바꾸려면: limn home remove {paper}, 그다음 {instance}"
)
HERE = (
    "{name} 은(는) 이미 이 홈의 논문 {paper} 입니다. 홈의 핀을 그대로 쓰려면: {home}. "
    "원래 인스턴스의 핀으로 바꾸려면: limn home remove {paper}, 그다음 {instance}"
)
APART = (
    "이 홈에서 뺀 논문 {paper} 과(와) 원래 인스턴스의 핀이 서로 다릅니다. "
    "홈에 있던 핀을 쓰려면: {home}. 원래 인스턴스의 핀을 쓰려면: {instance}"
)
HIDDEN = (
    "이 인스턴스는 전에 다른 원고 자리({place})의 논문 {paper} 였고, 거기서 단 핀이 원래 인스턴스에 없습니다. "
    "그 핀을 쓰려면: {home}. 원래 인스턴스의 핀으로 새 논문을 만들려면: {instance}"
)
MISPLACED = (
    "이 홈에서 뺀 논문 {paper} 의 핀은 {place} 를 기준으로 남아 있어, 이 인스턴스의 폴더로는 위치가 맞지 않습니다. "
    "원래 인스턴스의 핀을 쓰려면: {instance}"
)
ENDING = CannotDo(
    ReasonCode("busy"),
    Words("가져오지 못했습니다: 홈에서 뺀 논문의 서버가 아직 끝나지 않았습니다. 잠시 뒤 다시 하세요."),
)
# A home has these for all its papers; the instance's own stay behind.
PEOPLE_AND_TOKENS = frozenset({"people.json", "access.json", "tokens.json"})


@dataclass(frozen=True)
class _Settled:
    """What became of the pins of a paper that an instance came as: own when those that were there stayed, kept the
    folder they are in when they made room, and passed the pins of papers that it was before from another source."""

    own: bool
    kept: Path | None
    passed: tuple[Path, ...]

    @property
    def told(self) -> tuple[Path, ...]:
        """Every folder whoever asks has to hear of."""
        return self.passed if self.kept is None else (self.kept, *self.passed)


@dataclass
class Mover:
    """Takes instances in. summary asks a paper's server what it has; arriving has the names of those it holds."""

    desk: PaperDesk
    folders: Folders
    summary: Callable[[PaperId], Summary | None]
    stamp: Callable[[], str]
    arriving: set[InstanceName] = field(default_factory=set)
    patience: float = PATIENCE
    pause: float = 0.5
    free_in: float = FREE_IN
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
        self.arriving.add(arrival.instance)
        try:
            origin = Origin(arrival.instance, arrival.state, pins_seen(arrival.state))
            for paper in self.desk.listed():
                if paper.origin is not None and same_instance(paper.origin, origin):
                    return self._finished(paper, paper.origin.pins, origin, arrival)
            return self._moved(replace(arrival, paper=replace(arrival.paper, origin=origin)), origin)
        except OSError as error:
            return _not_moved("핀을 읽을 수 없습니다: %s" % error)
        finally:
            self.arriving.discard(arrival.instance)
            held.release()

    def _finished(self, paper: Paper, known: PinsSeen, origin: Origin, arrival: Arrival) -> Arrived | CannotDo:
        """The instance is a paper already. Either whoever brought it in did not hear so, because the home ended: then
        it came, once its server answers, and its pins have gone on since, so they are not counted again. Or it got pins
        of its own since, and whoever asks says that the paper's are the ones to keep."""
        kept = put_aside_since(self.folders, paper.id, paper.added_at)
        match arrival.whose:
            case PinsOfHome():
                self.desk.decided(paper.id, origin)
            case PinsNotSaid() | PinsOfInstance() if origin.pins != known:
                return _asked(AHEAD, paper, arrival, paper)
            case PinsOfInstance() if kept is None and pins_seen(self.folders.state(paper.id)) != known:
                return _asked(HERE, paper, arrival, paper)
            case PinsNotSaid() | PinsOfInstance():
                pass
        readers, adder = self.desk.readers, Adder(arrival.paper.added_by, None, arrival.readers)
        open_yet = type(arrival.readers) is Chosen and not readers.limits(paper.id)
        if open_yet and (why := readers.set(paper.id, adder)) is not None:
            return why
        if type(paper.standing) is Failed:
            self.desk.retry(paper.id, None)
        elif type(self.desk.reach(paper.id)) is Stopped:  # it may have been the instance that was in its way
            self.desk.restart(paper.id)
        why = self._compared(paper.id, None)
        return Arrived(paper, () if kept is None else (kept,)) if why is None else why

    def _keeps_its_own(self, before: Paper, arrival: Arrival, origin: Origin) -> bool:
        """Whether a paper that was taken off the list comes back with the pins it had here: whoever asks says so, or the
        instance has none that it lacks. Refused when each has pins of its own and nobody said whose are wanted."""
        known = before.origin.pins if before.origin is not None and same_instance(before.origin, origin) else None
        match arrival.whose:
            case PinsOfInstance():
                return False
            case PinsNotSaid() if origin.pins != known:
                if pins_seen(self.folders.state(before.id)) in (NO_PINS, known):
                    return False
                raise Refused(_asked(APART, before, arrival, arrival.paper))
            case PinsNotSaid() | PinsOfHome():
                pass
        if not counts_alike(before, arrival.paper):
            raise Refused(_asked(MISPLACED, before, arrival, arrival.paper))
        return True

    def _passed(self, wanted: PaperId, before: Paper | None, arrival: Arrival, origin: Origin) -> tuple[Path, ...]:
        """The states with pins of their own of papers that the instance was before from another source. Refused while
        nobody chose: then they would be hidden behind the paper that comes."""
        found: list[Path] = []
        for past in self.desk.registry.now().listed:
            if past.id == wanted or past.origin is None or not same_instance(past.origin, origin):
                continue
            state = self.folders.state(past.id)
            if pins_seen(state) in (NO_PINS, past.origin.pins):
                continue
            match arrival.whose:
                case PinsNotSaid():
                    raise Refused(_asked(HIDDEN, past, arrival, past))
                case PinsOfHome() if before is None:  # there is no other paper whose pins could be meant
                    raise Refused(_asked(HIDDEN, past, arrival, past))
                case PinsOfHome() | PinsOfInstance():
                    found.append(state)
        return tuple(found)

    def _settled(self, wanted: PaperId, before: Paper | None, arrival: Arrival, origin: Origin) -> "_Settled":
        """Put the copy in the paper's place, unless what is there is wanted. Nobody writes what is there meanwhile."""
        passed = self._passed(wanted, before, arrival, origin)
        copy, state = self._copies / arrival.instance, self.folders.state(wanted)
        if before is None or not state.is_dir():
            return _Settled(False, put_arrival(self.folders, wanted, copy, self.stamp()), passed)
        match hold_exclusively(state / SERVE_LOCK_FILE):
            case HeldElsewhere():
                raise Refused(ENDING)
            case FolderHold() as hold:
                try:
                    if self._keeps_its_own(before, arrival, origin):
                        return _Settled(True, None, passed)
                    return _Settled(False, put_arrival(self.folders, wanted, copy, self.stamp()), passed)
                finally:
                    hold.release()

    def _moved(self, arrival: Arrival, origin: Origin) -> Arrived | CannotDo:
        """Copy, list, start and compare."""
        copy, done, place = self._copies / arrival.instance, list[_Settled](), list[tuple[PaperId, Paper | None]]()
        clear(copy)
        try:
            copy_state(arrival.state, copy, PEOPLE_AND_TOKENS.__contains__)
            if (wrong := _differs(arrival.state, copy)) is not None:
                return _not_moved("복사본이 원본과 다릅니다: %s" % wrong)

            def settle(wanted: PaperId, before: Paper | None) -> None:
                """Have the paper's pins in their place before the list names it."""
                place[:] = [(wanted, before)]
                done.append(self._settled(wanted, before, arrival, origin))

            match self._put(arrival.paper, settle, arrival.readers):
                case CannotDo() as why:
                    return why
                case Added(paper=paper) as added:
                    pass
            arrived(self.folders, paper.id)
        except (OSError, ValueError) as error:
            for wanted, before in place:
                self._taken_back(wanted, before)
            return _not_moved("상태 폴더를 옮기지 못했습니다: %s" % error)
        finally:
            clear(copy)
        settled = done[0]
        self.desk.begin(paper.id)
        why = self._compared(paper.id, None if settled.own else arrival)
        if why is None:
            self.desk.moved()
            return Arrived(self.desk.paper(paper.id) or paper, settled.told)

        def undo() -> None:
            """What was there before takes its place again, also when that was nothing."""
            if not settled.own:
                put_back(self.folders, paper.id, settled.kept)

        if not settled.own:
            unsettled(self.folders, paper.id, settled.kept)
        self.desk.forget(added, undo)
        return why

    def _taken_back(self, wanted: PaperId, before: Paper | None) -> None:
        """Undo what was put in a paper's place when the list could not be told of it: it may have no room to be written
        in. A paper that had never been here leaves nothing."""
        if self.desk.paper(wanted) is not None:
            return
        take_back(self.folders, wanted)
        if before is None:
            clear(self.folders.paper(wanted))

    def _put(self, paper: Paper, settle: Callable[[PaperId, Paper | None], None], readers: Wanted) -> Added | CannotDo:
        """PaperDesk.put, once the server of a paper that was just taken off the list has ended."""
        until = time.monotonic() + self.free_in
        while True:
            answer = self.desk.put(paper, settle, readers)
            if answer is not ENDING or time.monotonic() > until:
                return answer
            time.sleep(self.pause)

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


def _place(paper: Paper) -> str:
    """The folder or the repository a paper's manuscript is in."""
    match paper.source:
        case FolderSource(folder=folder):
            return str(folder)
        case GithubSource(name=name):
            return name


def _asked(words: str, paper: Paper, arrival: Arrival, home: Paper) -> CannotDo:
    """The refusal words about paper, with the commands that end the matter: an import takes the source that the paper
    whose pins are meant has. home is the one that has the home's pins."""
    command = "limn home import %s" % arrival.instance
    hidden = words is HIDDEN
    again = "%s%s --pins home" % (command, _cloned(home))
    if hidden and _cloned(home) == _cloned(arrival.paper):  # the same kind of source, at another place
        again = "그 원고를 목록에 다시 더하세요"
    return _not_moved(
        words.format(
            name=arrival.instance,
            paper=paper.id,
            place=_place(paper),
            home=again,
            instance="%s%s --pins instance" % (command, _cloned(arrival.paper if hidden else home)),
        )
    )


def _cloned(paper: Paper) -> str:
    """The option that makes an import take the paper's source."""
    match paper.source:
        case GithubSource():
            return " --clone"
        case FolderSource():
            return ""


def _differs(state: Path, copy: Path) -> str | None:
    """The first file of the copy that is not what it was copied from."""
    for path in sorted(copy.rglob("*")):
        name = path.relative_to(copy)
        if path.is_file() and not filecmp.cmp(state / name, path, shallow=False):
            return str(name)
    return None
