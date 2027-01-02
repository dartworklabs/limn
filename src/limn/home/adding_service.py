"""Papers put on the list, fetched, started again and taken off it (docs/handbook/home.md, §논문 추가).

What takes long - fetching a repository, ending a server - goes on in a thread of its own after the person has the
answer. One paper's steps never run side by side: each holds that paper's lock."""

import errno
import shutil
import threading
import time
from collections.abc import Callable, Container, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path

from limn.home.catalogue_service import MISSING, NO_BRANCH, Catalogue
from limn.home.clone_service import Cloned, Cloner, room_for
from limn.home.contracts import (
    CannotDo,
    NoPaper,
    NotSaid,
    Other,
    OtherHome,
    OtherInstance,
    Reach,
    Starting,
    Stopped,
    Wanted,
)
from limn.home.github_parse import Repository
from limn.home.launch_service import LED_AWAY, Folders
from limn.home.manuscript_service import allowed, led_away, manuscript_at
from limn.home.papers_store import Registry
from limn.home.readers_service import Adder, PaperReaders
from limn.home.rules import counts_from_elsewhere, free_id, listed_no_more, main_below_root, paper_id, paper_of
from limn.home.settings_parse import HomeSettings
from limn.home.state_service import arrived, as_it_was, mend, never_listed, replace_checkout, runs_over, take_back
from limn.home.supervisor_service import Supervisor
from limn.home.values import (
    Branch,
    BuildRoot,
    Connecting,
    Failed,
    FolderSource,
    GithubSource,
    InstanceName,
    Login,
    MainFile,
    Moment,
    Origin,
    Paper,
    PaperId,
    Papers,
    Ready,
    ReasonCode,
    Removed,
    RepositoryNumber,
    Source,
    Standing,
    Title,
    Words,
)
from limn.security.readers_service import Sight

AT_ONCE = 2  # repositories fetched side by side
NOTE_FOR = 600.0  # seconds that the list says why a fetching anew failed

GONE = CannotDo(ReasonCode("not_found"), Words("목록에 없는 논문입니다."))
NO_MAIN = CannotDo(ReasonCode("main_not_found"), Words("그 경로에 원고 파일이 없습니다."))
NOT_ALLOWED = CannotDo(ReasonCode("folder_not_allowed"), Words("이 서버가 허용한 폴더가 아닙니다."))
OWNERS_ONLY = CannotDo(ReasonCode("not_allowed"), Words("이 서버의 폴더에 있는 원고는 소유자만 추가할 수 있습니다."))
BUSY = CannotDo(ReasonCode("busy"), Words("이미 진행하고 있습니다. 끝난 뒤 다시 해 보세요."))


@dataclass(frozen=True)
class Added:
    """The paper on the list; before is the same one as it was taken off the list, whose pins are there still."""

    paper: Paper
    before: Paper | None = None

    @property
    def restored(self) -> bool:
        """Whether it was there before and came back."""
        return self.before is not None


@dataclass(frozen=True)
class _Like:
    """A paper that is put on the list as it is (PaperDesk.put)."""

    paper: Paper
    settle: Callable[[PaperId, Paper | None], None]


class Refused(Exception):
    """A change of the list that is not made."""

    def __init__(self, why: CannotDo) -> None:
        """Keep why."""
        super().__init__(why.words)
        self.why: CannotDo = why


@dataclass
class PaperDesk:
    """The papers of a running home. claimed answers why another server has a manuscript, or None; others names
    what else of this account has its main file; settings reads what the administrator allows; say takes a line for
    the log; sight_of is what somebody may see now."""

    registry: Registry
    supervisor: Supervisor
    folders: Folders
    cloner: Cloner
    catalogue: Catalogue
    claimed: Callable[[Paper], str | None]
    others: Callable[[Paper], tuple[Other, ...]]
    settings: Callable[[], HomeSettings]
    now: Callable[[], Moment]
    readers: PaperReaders
    sight_of: Callable[[Login], Sight]
    say: Callable[[str], None] = print
    free: Callable[[Path], int] | None = None
    moved: Callable[[], None] = lambda: None  # called when a paper's address before the home came or went
    _slots: threading.BoundedSemaphore = field(default_factory=lambda: threading.BoundedSemaphore(AT_ONCE))
    _ending: threading.Event = field(default_factory=threading.Event)
    _guard: threading.Lock = field(default_factory=threading.Lock)
    _locks: dict[PaperId, threading.Lock] = field(default_factory=dict)
    _fetching: set[PaperId] = field(default_factory=set)
    _restarting: set[PaperId] = field(default_factory=set)
    _beginning: set[PaperId] = field(default_factory=set)
    _notes: dict[PaperId, tuple[float, CannotDo]] = field(default_factory=dict)
    _broken: dict[PaperId, Failed] = field(default_factory=dict)  # failures the list could not be told of
    _working: int = 0  # papers something is being done to
    _new: set[PaperId] = field(default_factory=set)

    # ------------------------------------------------------------ what is there

    def listed(self) -> tuple[Paper, ...]:
        """The papers on the list."""
        return tuple(self._as_it_is(paper) for paper in self.registry.now().listed if not listed_no_more(paper))

    def paper(self, wanted: PaperId) -> Paper | None:
        """A paper on the list."""
        found = self.registry.now().named(wanted)
        return None if found is None or listed_no_more(found) else self._as_it_is(found)

    def _as_it_is(self, paper: Paper) -> Paper:
        """paper, failed when its fetching ended in a fault that could not be written down."""
        broken = self._broken.get(paper.id)
        return paper if broken is None or type(paper.standing) is not Connecting else replace(paper, standing=broken)

    def busy(self) -> bool:
        """Whether something is being done to a paper: one is fetched, started, ended or moved."""
        with self._guard:
            return self._working > 0

    def reach(self, wanted: PaperId) -> Reach:
        """Where requests for a paper go."""
        found = self.paper(wanted)
        if found is None:
            return NoPaper()
        match found.standing:
            case Connecting():
                return Starting()
            case Failed(words=words, reason=reason):
                return Stopped(words, reason)
            case Ready() | Removed():
                condition = self.supervisor.condition(wanted)
                waits = wanted in self._beginning or (wanted in self._restarting and type(condition) is Stopped)
                return Starting() if waits else condition

    def note(self, wanted: PaperId) -> CannotDo | None:
        """Why the last fetching of a paper again came to nothing, for a while after it did."""
        until, why = self._notes.get(wanted, (0.0, None))
        return why if time.monotonic() < until else None

    def fetches(self, wanted: PaperId) -> bool:
        """Whether a paper that is open is being fetched anew, or from elsewhere."""
        with self._guard:
            return wanted in self._fetching

    def is_new(self, wanted: PaperId) -> bool:
        """Whether a paper has been open to nobody yet: it came in this run of the home and has not been answering, or its
        server never ran."""
        return wanted in self._new or not self.folders.state(wanted).exists()

    def answered(self, wanted: PaperId) -> None:
        """A paper's server has shown what it has: from now on only it says how many pins there are."""
        self._new.discard(wanted)

    # ------------------------------------------------------------ the home's start and end

    def start(self) -> None:
        """Start every paper, and go on with what the home was fetching when it ended."""
        for paper in self.registry.now().listed:
            self._mend(paper)
        for wanted in never_listed(self.folders, {paper.id for paper in self.registry.now().listed}):
            shutil.rmtree(self.folders.paper(wanted), ignore_errors=True)  # a copy; the instance has its pins
        for paper in self.listed():
            match paper.standing:
                case Connecting():
                    self._later(self._connect, paper.id)
                case Ready():
                    self._beginning.add(paper.id)
                    self._later(self._begin, paper.id)
                case Failed() | Removed():
                    pass
        for paper in self.registry.now().listed:
            if listed_no_more(paper) and self.folders.checkout(paper.id).exists():
                self._later(self._clear, paper.id)

    def _mend(self, paper: Paper) -> None:
        """Put back what the home moved aside before it was killed, and undo an import that the list knows nothing of."""
        wanted = paper.id
        try:
            if listed_no_more(paper):
                take_back(self.folders, wanted)
            else:
                arrived(self.folders, wanted)
            for folder in mend(self.folders, wanted):
                self.say("[%s] put back after an interruption: %s" % (wanted, folder))
        except OSError as error:
            self.say("[%s] could not be put back after an interruption: %s" % (wanted, error))

    def _begin(self, wanted: PaperId) -> None:
        """Start a paper's server. The home answers meanwhile: what a repository holds is read for the title first."""
        try:
            paper = self.paper(wanted)
            if paper is not None and not self._ending.is_set():
                self.supervisor.start(self._titled(paper))
        finally:
            self._beginning.discard(wanted)

    def end(self) -> None:
        """Stop fetching. What was half done begins anew at the next start."""
        self._ending.set()

    def _titled(self, paper: Paper) -> Paper:
        """paper with the title its source has now, and the repositories its folder is a clone of. Both stay as they were
        while no manuscript is found there: a link may lead to another paper."""
        folder = self.folders.manuscript(paper)
        found = manuscript_at(folder, paper.main)
        title = (None if found is None else found.title) or paper.title
        clones = paper.clones if found is None else self.readers.clones_of(paper)
        if title == paper.title and clones == paper.clones:
            return paper
        return self._put(paper.id, lambda held: replace(held, title=title, clones=clones)) or paper

    # ------------------------------------------------------------ adding

    def add_repository(
        self,
        number: RepositoryNumber,
        main: MainFile,
        build_root: BuildRoot | None,
        adder: Adder,
        branch: Branch | None = None,
    ) -> Added | CannotDo:
        """Connect a manuscript of a repository the home's tokens can read, of its default branch or this one. To who may
        not see another paper of it the repository is not there."""
        repository = self.catalogue.known(number)
        if repository is None or self.catalogue.token_of(repository) is None:
            return MISSING
        source = GithubSource(repository.number, repository.name, branch or repository.branch)
        if self.readers.closed(self.registry.now(), source, adder.sight):
            return MISSING
        if not self.catalogue.has(number, branch):
            return NO_BRANCH
        if (full := room_for(self.folders.data, repository.size, self.free)) is not None:
            return full
        added = self._add(source, main, build_root or BuildRoot("."), adder, Connecting())
        match added:
            case Added(paper=paper):
                self._later(self._connect, paper.id, build_root is None)
            case CannotDo():
                pass
        return added

    def add_folder(self, folder: Path, main: MainFile, adder: Adder) -> Added | CannotDo:
        """Connect a manuscript of an allowed folder. Only an owner does: a folder can hold the files of a paper that
        others may not see, as a copy that nothing tells from another manuscript."""
        if adder.sight is not None and not adder.sight.owns:
            return OWNERS_ONLY
        place = allowed(folder, self.settings().roots, self.own_places())
        if place is None:
            return NOT_ALLOWED
        source = FolderSource(place, False)
        found = manuscript_at(place, main)
        if found is None:
            return NO_MAIN
        title = found.title or Title(place.name)
        added = self._add(source, main, found.build_root, adder, Ready(), title)
        match added:
            case Added(paper=paper):
                self._later(self._start_folder, paper.id)
            case CannotDo():
                pass
        return added

    def own_places(self) -> tuple[Path, ...]:
        """The folders where the home keeps what it has of every paper. Nobody connects a manuscript in them."""
        aside = self.settings().backup.folder
        return (self.folders.data,) if aside is None else (self.folders.data, aside)

    def _start_folder(self, wanted: PaperId) -> None:
        """Start a folder's paper, once an earlier server of it has ended."""
        if (paper := self.paper(wanted)) is not None:
            self.supervisor.start(paper)

    def put(
        self, paper: Paper, settle: Callable[[PaperId, Paper | None], None], wanted: Wanted | None = None
    ) -> Added | CannotDo:
        """Put a paper on the list as it is, for an import or an administrator: under its id, or the next free one, or
        as the one that was taken off the list before. settle puts its pins in their place, before the list says that it
        is there; it is given the id, and the paper as it was taken off, and may refuse (Refused). wanted says who is to see
        it."""
        return self._add(
            paper.source,
            paper.main,
            paper.build_root,
            Adder(paper.added_by, None, wanted or NotSaid()),
            paper.standing,
            paper.title,
            _Like(paper, settle),
        )

    def begin(self, wanted: PaperId) -> None:
        """Start a paper's server, or go on fetching its repository, in a thread of its own."""
        self._broken.pop(wanted, None)
        paper = self.paper(wanted)
        if paper is None:
            return
        match paper.standing:
            case Connecting():
                self._later(self._connect, wanted, False)
            case Ready():
                self._later(self._start_folder, wanted)
            case Failed() | Removed():
                pass

    @contextmanager
    def apart(self, wanted: PaperId) -> Generator[None, None, None]:
        """Have a paper's folders to oneself: nothing else is done to the paper meanwhile and its server has ended.
        Whoever asks starts it again (begin)."""
        with self._lock_of(wanted):
            self.supervisor.stop(wanted)
            yield

    def forget(self, added: Added, undo: Callable[[], None] = lambda: None) -> None:
        """Undo put: a paper that had never been here is gone with everything the home kept of it, and one that was taken
        off the list before is off it as it was. undo puts that one's pins back."""
        wanted, before = added.paper.id, added.before
        self.registry.change(lambda papers: papers.without(wanted) if before is None else papers.with_paper(before))
        self.moved()
        with self.apart(wanted):
            if before is None:
                shutil.rmtree(self.folders.paper(wanted), ignore_errors=True)
                return
            undo()
            self._without_repository(wanted)

    def _add(
        self,
        source: Source,
        main: MainFile,
        build_root: BuildRoot,
        adder: Adder,
        standing: Standing,
        title: Title | None = None,
        like: "_Like | None" = None,
    ) -> Added | CannotDo:
        """The paper of this manuscript on the list: the one that was taken off it, with its pins, or a new one. Nobody
        else's addition comes between the look and the writing."""
        placed: list[Added] = []

        def step(papers: Papers) -> Papers:
            """Add the paper, or refuse."""
            if readers.closed(papers, source, adder.sight):
                raise Refused(MISSING)
            before = paper_of(papers, source, main if like is None else main_below_root(like.paper))
            if before is not None and not listed_no_more(before):
                raise Refused(
                    CannotDo(ReasonCode("already_added"), Words("이미 목록에 있는 원고입니다: %s" % before.title))
                )
            named = paper_id(source) if like is None else like.paper.id
            wanted = before.id if before is not None else free_id(named, self._taken(papers))
            if like is not None:
                paper = replace(like.paper, id=wanted, added_at=self.now())
            else:
                called = title or (Title(paper_id(source)) if before is None else before.title)
                paper = Paper(wanted, standing, source, main, build_root, called, adder.login, self.now())
            if before is not None:
                paper = _with_what_it_had(paper, before, like is not None)
                if readers.limits(before.id) and not adder.rules(before):
                    paper = replace(paper, added_by=before.added_by)  # who chooses its readers
            paper = replace(paper, clones=readers.clones_of(paper))
            for other in self.others(paper):
                if not _came_from(paper, other, like):
                    raise Refused(served_by(other) if like is None or like.paper.origin is None else beside(other))
            if type(standing) is Ready and (claimed := self.claimed(paper)) is not None:
                raise Refused(CannotDo(ReasonCode("claimed_elsewhere"), Words(claimed)))
            if (unsaid := readers.settle(papers, paper, before, adder)) is not None:
                raise Refused(unsaid)
            if like is not None:
                like.settle(wanted, before)
            placed.append(Added(paper, before))
            return papers.with_paper(paper)

        readers = self.readers.look_ahead(self.registry.now(), source, main)
        try:
            self.registry.change(step)
        except Refused as refused:
            return refused.why
        added = placed[0]
        self._broken.pop(added.paper.id, None)  # what went wrong before it was taken off the list
        if not added.restored:
            self._new.add(added.paper.id)
        return added

    # ------------------------------------------------------------ fetching

    def _connect(self, wanted: PaperId, find_root: bool = True) -> None:
        """Fetch a paper's repository and start its server."""
        paper = self.paper(wanted)
        if paper is None or type(paper.standing) is not Connecting:
            return
        match self._fetched(paper, find_root):
            case CannotDo() as why:
                if not self._ending.is_set():
                    self._put(wanted, lambda held: replace(held, standing=Failed(why.reason, why.words)))
            case Paper() as ready:
                replace_checkout(self.folders, wanted, self._fresh(wanted))
                started = self._put(
                    wanted,
                    lambda held: replace(_fetched_into(held, ready), build_root=ready.build_root, standing=Ready()),
                )
                if started is not None:
                    self.supervisor.start(started)

    def _fetched(self, paper: Paper, find_root: bool) -> Paper | CannotDo:
        """The paper with its repository in the folder beside its checkout, or why it is not there."""
        match paper.source:
            case FolderSource():
                return paper
            case GithubSource() as source:
                pass
        first = not self.folders.checkout(paper.id).exists() and paper.origin is None
        match self.current(source):
            case GithubSource() as now:
                source = now
            case CannotDo() as why:
                if first:  # whose files it holds goes by its name, which may be an old one
                    return why
        fresh = self._fresh(paper.id)
        with self._slots:
            if self._ending.is_set():
                return CannotDo(ReasonCode("clone_failed"), Words("서버가 꺼지는 중입니다."))
            match self.cloner.clone(self._ending, source, fresh):
                case CannotDo() as why:
                    return self._why_not(source, why)
                case Cloned():
                    pass
        if first and self._became_hidden(paper, source):
            shutil.rmtree(fresh, ignore_errors=True)
            return MISSING
        found = manuscript_at(fresh / paper.inside, paper.main)
        if found is None:
            away = led_away(fresh / paper.inside, paper.main)
            shutil.rmtree(fresh, ignore_errors=True)
            return LED_AWAY if away else NO_MAIN
        root = found.build_root if find_root else paper.build_root
        if led_away(fresh / paper.inside, root):
            shutil.rmtree(fresh, ignore_errors=True)
            return LED_AWAY
        ready = replace(paper, source=source, title=found.title or paper.title, build_root=root)
        if (claimed := self.claimed_in(ready, fresh / paper.inside)) is not None:
            shutil.rmtree(fresh, ignore_errors=True)
            return CannotDo(ReasonCode("claimed_elsewhere"), Words(claimed))
        return ready

    def _became_hidden(self, paper: Paper, source: GithubSource) -> bool:
        """Whether the repository, by the name that GitHub has only now told, holds the files of another paper that who
        added this one may not see. It was added by an older name, which said nothing of that. One fetched before is not
        asked about: they have read it already, or its administrator brought it."""
        match paper.source:
            case GithubSource(name=name) if name.lower() != source.name.lower():
                pass
            case GithubSource() | FolderSource():
                return False
        return self.readers.closed(self.registry.now().without(paper.id), source, self.sight_of(paper.added_by))

    def claimed_in(self, paper: Paper, checkout: Path) -> str | None:
        """Why another server has the manuscript, as the copy in checkout says: a repository just fetched is judged
        before it takes its place."""
        return self.claimed(replace(paper, source=FolderSource(checkout, False)))

    def current(self, source: GithubSource) -> GithubSource | CannotDo:
        """The repository as GitHub names it now: it may have been renamed. Its branch stays, unless it is gone, as after
        its work was merged: then the default one. Or why GitHub does not say."""
        token = self.catalogue.token_for(source)
        if token is None:
            return MISSING
        match self.catalogue.github.repository(token, source.number):
            case CannotDo() as why:
                return why
            case Repository() as repository:
                pass
        now = GithubSource(repository.number, repository.name, source.branch)
        if source.branch == repository.branch:
            return now
        match self.catalogue.github.has_branch(token, repository, source.branch):
            case CannotDo() as why:
                return why
            case bool() as there:
                return now if there else replace(now, branch=repository.branch)

    def _why_not(self, source: GithubSource, otherwise: CannotDo) -> CannotDo:
        """Why git could not fetch: git's own words are not told apart, so GitHub is asked."""
        token = self.catalogue.token_for(source)
        if token is None:
            return MISSING
        match self.catalogue.github.repository(token, source.number):
            case CannotDo() as why:
                return why
            case object():
                return otherwise

    def _fresh(self, wanted: PaperId) -> Path:
        """Where a repository is fetched to before it takes the checkout's place."""
        return self.folders.paper(wanted) / "checkout.new"

    # ------------------------------------------------------------ what a person does to a paper

    def retry(self, wanted: PaperId, build_root: BuildRoot | None) -> CannotDo | None:
        """Try again what failed: the fetching, or the first build, now with another folder for it when one is given."""
        paper = self.paper(wanted)
        if paper is None:
            return GONE
        fetch = type(paper.standing) is Failed

        def again(held: Paper) -> Paper:
            """The paper as it is tried."""
            tried = held if build_root is None else replace(held, build_root=build_root)
            return replace(tried, standing=Connecting()) if fetch else tried

        if type(paper.standing) is Connecting:
            return BUSY
        changed = self._put(wanted, again)
        if changed is None:
            return GONE
        self._broken.pop(wanted, None)
        if fetch:
            self._later(self._connect, wanted, build_root is None)
            return None
        return self._restart_once(wanted)

    def restart(self, wanted: PaperId) -> CannotDo | None:
        """Start a paper's server anew."""
        paper = self.paper(wanted)
        if paper is None:
            return GONE
        if type(paper.standing) is not Ready:
            return BUSY
        return self._restart_once(wanted)

    def _restart_once(self, wanted: PaperId) -> CannotDo | None:
        """Start the server anew when its turn comes, unless that is going to happen already."""
        with self._guard:
            if wanted in self._restarting:
                return BUSY
            self._restarting.add(wanted)
        self._later(self._restart, wanted)
        return None

    def _restart(self, wanted: PaperId) -> None:
        """End the server and start it."""
        try:
            if (paper := self.paper(wanted)) is not None:
                self.supervisor.restart(self._titled(paper))
        finally:
            with self._guard:
                self._restarting.discard(wanted)

    def refetch(self, wanted: PaperId) -> CannotDo | None:
        """Fetch a repository anew, whose history no longer follows the one here. The paper stays open meanwhile."""
        paper = self.paper(wanted)
        if paper is None:
            return GONE
        if type(paper.source) is not GithubSource or type(paper.standing) is not Ready:
            return BUSY
        return self._fetch_later(wanted, lambda held: held)

    def fetch_as(self, wanted: PaperId, size: int, changed: Callable[[Paper], Paper]) -> CannotDo | None:
        """Fetch the repository that changed gives the paper, of this size (KiB), and only then have the paper be that
        one. It stays open as it is meanwhile, and when that fails."""
        if (full := room_for(self.folders.data, size, self.free)) is not None:
            return full
        return self._fetch_later(wanted, changed)

    def _fetch_later(self, wanted: PaperId, changed: Callable[[Paper], Paper]) -> CannotDo | None:
        """Fetch in a thread of its own, unless that is going on already."""
        with self._guard:
            if wanted in self._fetching:
                return BUSY
            self._fetching.add(wanted)
        self._notes.pop(wanted, None)
        self._later(self._refetch, wanted, changed)
        return None

    def _refetch(self, wanted: PaperId, changed: Callable[[Paper], Paper]) -> None:
        """Fetch beside the checkout, then change them while the server is down. The pins are in a folder of their own.
        Whatever goes wrong, the paper's server runs again at the end, over what is there."""
        try:
            paper = self.paper(wanted)
            if paper is None:
                return
            match self._fetched(changed(paper), find_root=False):
                case CannotDo() as why:
                    self._note(wanted, why)
                case Paper() as ready:
                    self._taken_in(wanted, ready)
        except OSError as error:
            self._note(wanted, _not_fetched(error))
            self.say("[%s] could not be fetched anew: %s" % (wanted, error))
        finally:
            with self._guard:
                self._fetching.discard(wanted)

    def _taken_in(self, wanted: PaperId, ready: Paper) -> None:
        """Put what was fetched in the place of what the paper's server has open."""
        with self.supervisor.renewing(wanted):
            try:
                replace_checkout(self.folders, wanted, self._fresh(wanted))
                self._put(wanted, lambda held: _fetched_into(held, ready))
            finally:
                if (paper := self.paper(wanted)) is not None:
                    self.supervisor.start(paper)

    def _note(self, wanted: PaperId, why: CannotDo) -> None:
        """Have the list say for a while why a fetching anew came to nothing."""
        self._notes[wanted] = (time.monotonic() + NOTE_FOR, why)

    def remove(self, wanted: PaperId, allow: Callable[[Paper], bool]) -> CannotDo | None:
        """Take a paper off the list when allow says so. Its pins and its id stay, a checkout the home made goes."""

        def step(papers: Papers) -> Papers:
            """Mark it, if it is still on the list."""
            held = papers.named(wanted)
            if held is None or listed_no_more(held):
                raise Refused(GONE)
            if not allow(held):
                raise Refused(
                    CannotDo(ReasonCode("has_pins"), Words("핀이 있는 논문은 소유자만 목록에서 뺄 수 있습니다."))
                )
            return papers.with_paper(replace(held, standing=Removed(), former=None))

        try:
            self.registry.change(step)
        except Refused as refused:
            return refused.why
        self._notes.pop(wanted, None)
        self.moved()
        self._later(self._clear, wanted)
        return None

    def _clear(self, wanted: PaperId) -> None:
        """End a removed paper's server and delete the repository the home fetched, unless it was added again."""
        if self.paper(wanted) is not None:
            return
        self.supervisor.stop(wanted)
        self._without_repository(wanted)

    def _without_repository(self, wanted: PaperId) -> None:
        """Delete the repository the home fetched for a paper."""
        for folder in (self.folders.checkout(wanted), self._fresh(wanted)):
            shutil.rmtree(folder, ignore_errors=True)

    def decided(self, wanted: PaperId, origin: Origin) -> None:
        """Somebody saw what the instance a paper came from has now, and goes on with the paper's own pins."""
        self._put(wanted, lambda held: replace(held, origin=origin))

    def settle(self, wanted: PaperId) -> CannotDo | None:
        """Close the address a paper had before it came here."""
        settled = self._put(wanted, lambda held: replace(held, former=None))
        self.moved()
        return None if settled is not None else GONE

    # ------------------------------------------------------------ the parts

    def _put(self, wanted: PaperId, change: Callable[[Paper], Paper]) -> Paper | None:
        """Write change's answer for a paper on the list; None when it is no longer there."""
        written: list[Paper] = []

        def step(papers: Papers) -> Papers:
            """Change the one paper."""
            held = papers.named(wanted)
            if held is None or listed_no_more(held):
                return papers
            written.append(change(held))
            return papers.with_paper(written[0])

        self.registry.change(step)
        return written[0] if written else None

    def _taken(self, papers: Papers) -> set[PaperId]:
        """The ids no new paper gets: those of the list, and those whose pins are still there although it lost them."""
        try:
            left = {PaperId(path.name) for path in (self.folders.data / "papers").iterdir()}
        except FileNotFoundError:
            left = set[PaperId]()
        return left | {paper.id for paper in papers.listed}

    def _lock_of(self, wanted: PaperId) -> threading.Lock:
        """The lock of one paper's folders."""
        with self._guard:
            return self._locks.setdefault(wanted, threading.Lock())

    def _later(self, work: Callable[..., None], wanted: PaperId, *args: object) -> None:
        """Do work on a paper in a thread of its own, after whatever is being done to that paper."""
        lock = self._lock_of(wanted)
        with self._guard:
            self._working += 1

        def run() -> None:
            """Wait for the paper's turn."""
            try:
                with lock:
                    work(wanted, *args)
            except Exception as error:  # noqa: BLE001 - nobody waits for this thread: the list has to say it
                self._went_wrong(wanted, error)
            finally:
                with self._guard:
                    self._working -= 1

        threading.Thread(target=run, name="limn-desk-" + wanted, daemon=True).start()

    def _went_wrong(self, wanted: PaperId, error: Exception) -> None:
        """Log a fault. A paper that was being fetched has failed, and can be tried again; the list may be what cannot be
        written, so this run of the home remembers it."""
        self.say("[%s] something went wrong: %s: %s" % (wanted, type(error).__name__, error))
        paper = self.paper(wanted)
        if paper is not None and type(paper.standing) is Connecting:
            why = _not_fetched(error)
            self._broken[wanted] = Failed(why.reason, why.words)


def _with_what_it_had(paper: Paper, before: Paper, as_it_is: bool) -> Paper:
    """A paper that comes back, with what the list knew of it: its pins are there still, and count their paths from the
    folder that was the manuscript's. So that one stays, whichever was chosen; where paper is put on the list as it is,
    another folder is refused, unless it comes with pins of its own."""
    if as_it_is:
        if paper.origin is None and counts_from_elsewhere(before, paper.source):
            raise Refused(_counted_from(before))
    else:
        paper = replace(paper, inside=before.inside)
        if counts_from_elsewhere(before, paper.source):
            source = paper.source if type(paper.source) is GithubSource else before.source
            paper = replace(paper, source=source, main=before.main, build_root=before.build_root)
    args, origin = paper.serve_args or before.serve_args, paper.origin or before.origin
    return replace(paper, serve_args=args, origin=origin)


def _came_from(paper: Paper, other: Other, like: _Like | None) -> bool:
    """Whether other is the instance the paper comes from, or came from: one that arrives is held by who brings it, and
    one that was left behind has no pins of its own."""
    origin = paper.origin
    if origin is None or not is_origin(origin, other):
        return False
    return (like is not None and like.paper.origin is origin) or as_it_was(origin)


def in_the_way(paper: Paper, other: Other, arriving: Container[InstanceName]) -> bool:
    """Whether paper's server may not run beside other. Another home and the instance the paper came from are in the way
    while they run; the folder of one that is arriving is held by the home itself."""
    match other:
        case OtherHome(state=state):
            return runs_over(state)
        case OtherInstance(name=name):
            if paper.origin is None or not is_origin(paper.origin, other):
                return True
            return name not in arriving and runs_over(paper.origin.state)


def is_origin(origin: Origin, other: Other) -> bool:
    """Whether other is this instance, and not one that was given its name since."""
    match other:
        case OtherInstance(name=name, state=state):
            return name == origin.name and state in (None, origin.state)
        case OtherHome():
            return False


def _fetched_into(held: Paper, ready: Paper) -> Paper:
    """held with what fetching its repository told: somebody may have changed the rest meanwhile."""
    return replace(held, source=ready.source, inside=ready.inside, title=ready.title)


def _not_fetched(error: Exception) -> CannotDo:
    """A fetching that ended in a fault of this machine. What the system says of it names folders, so the log has it and
    the list does not."""
    match error:
        case OSError(errno=errno.ENOSPC):
            return CannotDo(ReasonCode("disk_full"), Words("디스크에 남은 자리가 없습니다."))
        case Exception():
            return CannotDo(
                ReasonCode("clone_failed"),
                Words("저장소를 둘 자리에 쓰지 못했습니다. 관리자가 서버의 기록을 확인해야 합니다."),
            )


def _counted_from(paper: Paper) -> CannotDo:
    """A manuscript whose pins are there, counted from another folder than the one that was named."""
    match paper.source:
        case FolderSource(folder=folder):
            place = str(folder)
        case GithubSource(name=name):
            place = name
    words = "이 원고의 핀은 %s 를 기준으로 남아 있습니다. 그 폴더로 다시 더하세요." % place
    return CannotDo(ReasonCode("another_folder"), Words(words))


def beside(other: Other) -> CannotDo:
    """Something else of this account has a manuscript that is a paper here, or is just becoming one: bringing that in
    too is no way out, as the paper is there."""
    match other:
        case OtherInstance(name=name, state=state):
            words = (
                "이 원고를 여는 다른 Limn(%s)이 이 서버에 또 있습니다. 둘 가운데 하나만 남겨야 합니다. "
                "그것을 없애려면 서버에서: limn remove %s (핀은 %s 에 남습니다)" % (name, name, state or "그 상태 폴더")
            )
            return CannotDo(ReasonCode("claimed_elsewhere"), Words(words))
        case OtherHome():
            return served_by(other)


def served_by(other: Other) -> CannotDo:
    """Something else of this account has the manuscript."""
    match other:
        case OtherInstance(name=name):
            words = "이 원고는 이 서버의 다른 Limn(%s)이 열고 있습니다. 옮기려면 서버에서: limn home import %s" % (
                name,
                name,
            )
        case OtherHome(name=name, paper=paper):
            words = (
                "이 원고는 이 서버의 다른 홈(%s)에 논문 %s 로 있고, 핀도 거기 있습니다. "
                "여기서 열려면 먼저 거기서 빼세요: limn home remove %s --home %s" % (name, paper, paper, name)
            )
    return CannotDo(ReasonCode("claimed_elsewhere"), Words(words))
