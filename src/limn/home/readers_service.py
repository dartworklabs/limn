"""Who may see which paper of the home (docs/handbook/home.md, §논문을 볼 수 있는 사람): what a paper starts with when it
comes onto the list, and who it is that may change it. The rule itself is limn.security.readers_service.Sight."""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from limn.home.contracts import CannotDo, Chosen, Everybody, NotSaid, Wanted
from limn.home.rules import main_below_root, share_files
from limn.home.values import (
    FolderSource,
    GithubSource,
    Login,
    MainFile,
    Paper,
    PaperId,
    Papers,
    ReasonCode,
    RepositoryName,
    Source,
    Words,
)
from limn.security.readers_parse import ReaderBook, Readers, ReadersUnusable
from limn.security.readers_service import (
    NameTaken,
    NoSuchGroup,
    NoSuchPerson,
    NotChanged,
    PeopleUnknown,
    Readership,
    Sight,
)
from limn.security.values import Role

UNUSABLE = CannotDo(
    ReasonCode("readers_unusable"),
    Words("누가 어떤 논문을 보는지 적은 파일을 읽을 수 없어 바꾸지 못했습니다. 이 서버의 관리자에게 알리세요."),
)
PEOPLE_UNUSABLE = CannotDo(
    ReasonCode("people_unreadable"), Words("사람 명단을 읽을 수 없어 바꾸지 못했습니다. 이 서버의 관리자에게 알리세요.")
)
NOT_YOURS = CannotDo(
    ReasonCode("not_allowed"), Words("이 논문을 볼 수 있는 사람은 소유자와 이 논문을 추가한 사람만 바꿀 수 있습니다.")
)
NO_GROUP = CannotDo(ReasonCode("no_such_group"), Words("없어진 그룹입니다. 화면을 새로 고친 뒤 다시 고르세요."))


@dataclass(frozen=True)
class Adder:
    """Who puts a paper on the list and who they want to see it. sight is what they see themselves of the others; None is
    this machine's administrator, who sees everything."""

    login: Login
    sight: Sight | None = None
    wanted: Wanted = field(default_factory=NotSaid)

    def rules(self, paper: Paper) -> bool:
        """Whether they may choose who sees a paper that was here before: an owner, or who added it then."""
        return self.sight is None or self.sight.owns or paper.added_by == self.login

    def choice(self) -> Wanted:
        """What they want. Somebody who is no owner would otherwise lose the paper they add to their own choice."""
        match self.wanted:
            case Chosen(people=people, groups=groups) if self.sight is not None and not self.sight.owns:
                return Chosen(people | {self.login}, groups)
            case Everybody() | Chosen() | NotSaid():
                return self.wanted


def why_not(refused: NotChanged) -> CannotDo:
    """Why who sees what was not changed, for people."""
    match refused:
        case NoSuchPerson(login=login):
            return CannotDo(ReasonCode("not_listed"), Words("이 서버의 명단에 없는 사람입니다: %s" % login))
        case NoSuchGroup():
            return NO_GROUP
        case NameTaken(name=name):
            return CannotDo(ReasonCode("name_taken"), Words("같은 이름의 그룹이 있습니다: %s" % name))
        case PeopleUnknown():
            return PEOPLE_UNUSABLE
        case ReadersUnusable():
            return UNUSABLE


@dataclass(frozen=True)
class PaperReaders:
    """The readers of the home's papers. book is what readers.json says now, change writes it, members are the people of
    the home with their roles, None while their list cannot be used, and repositories names those a folder of this
    machine is a clone of, None when that cannot be said."""

    book: Callable[[], ReaderBook | ReadersUnusable]
    change: Readership
    members: Callable[[], Mapping[str, Role] | None]
    repositories: Callable[[Path], frozenset[str] | None]

    def _named(self, source: Source, main: MainFile | None) -> frozenset[str] | None:
        """The repositories the files of source are of, by name, or None when that cannot be said. The main file may lie
        in a clone below the folder."""
        match source:
            case GithubSource(name=name):
                return frozenset[str]((name.lower(),)) if name else frozenset[str]()
            case FolderSource(folder=folder):
                here = self.repositories(folder)
                below = frozenset[str]() if main is None else self.repositories((folder / main).parent)
                return None if here is None or below is None else here | below

    def _named_by(self, paper: Paper) -> frozenset[str] | None:
        """The repositories paper's files are of: those its folder names now, and those it named when it was last read."""
        now = self._named(paper.source, main_below_root(paper))
        return None if now is None else now.union(paper.clones)

    def clones_of(self, paper: Paper) -> tuple[RepositoryName, ...]:
        """The repositories paper's folder is a clone of, to be kept with it: as it says now, or as it said before when
        it says nothing any more."""
        match paper.source:
            case GithubSource():
                return ()
            case FolderSource():
                now = self._named(paper.source, main_below_root(paper))
                return tuple(RepositoryName(name) for name in sorted(now)) if now else paper.clones

    def unread(self, paper: Paper) -> bool:
        """Whether nobody can say which repository the files of a limited paper are of. Every repository is then closed to
        who may not see the paper."""
        return self.limits(paper.id) and self._named_by(paper) is None

    def surely_shares(self, paper: Paper, other: Paper) -> bool:
        """Whether two papers are known to show the same files."""
        if share_files(paper.source, other.source):
            return True
        named, others = self._named_by(paper), self._named_by(other)
        return named is not None and others is not None and not named.isdisjoint(others)

    def shares(self, paper: Paper, source: Source, main: MainFile | None = None) -> bool:
        """Whether paper shows files of source: one repository or one folder, or a folder that is a clone of the other's
        repository. A clone that cannot be read may be one of it. main is the main file in source, where it is known."""
        if share_files(paper.source, source):
            return True
        named, other = self._named(source, main), self._named_by(paper)
        return named is None or other is None or not named.isdisjoint(other)

    def look_ahead(self, papers: Papers, source: Source, main: MainFile) -> "PaperReaders":
        """These readers with every folder read already that `closed` and `settle` will ask about. git may take its time
        over one, and nobody else's change of the list is to wait for it."""
        read: dict[Path, frozenset[str] | None] = {}

        def once(folder: Path) -> frozenset[str] | None:
            """What the folder was found to be a clone of the first time."""
            if folder not in read:
                read[folder] = self.repositories(folder)
            return read[folder]

        ahead = replace(self, repositories=once)
        ahead._named(source, main)
        for paper in papers.listed:
            if self.limits(paper.id):
                ahead._named_by(paper)
        return ahead

    def limits(self, paper: PaperId) -> bool:
        """Whether somebody the home lets in may not see the paper."""
        match self.book():
            case ReadersUnusable():
                return True
            case ReaderBook(papers=papers):
                return paper in papers

    def seen_by(self, paper: PaperId) -> int | None:
        """How many people see a limited paper, the owners among them; None for one that everybody sees."""
        members = self.members() or {}
        owners = {login for login, role in members.items() if role == "owner"}
        match self.book():
            case ReadersUnusable():
                return len(owners)
            case ReaderBook(papers=papers) as book:
                return len(owners | (book.chosen(papers[paper]) & members.keys())) if paper in papers else None

    def closed(self, papers: Papers, source: Source, sight: Sight | None) -> bool:
        """Whether source holds the files of a paper, on the list or taken off it, that whoever asks may not see. Another
        paper of the same files would show them."""
        if sight is None:
            return False
        return any(not sight.sees(paper.id) and self.shares(paper, source) for paper in papers.listed)

    def settle(self, papers: Papers, paper: Paper, before: Paper | None, adder: Adder) -> CannotDo | None:
        """Write down who sees a paper that is about to come onto the list; before is the same one as it was taken off.

        One that comes back keeps the limit it had: who adds it again may not know of it. Other readers are chosen for it
        by who could have done so while it was there. A new one that nobody said anything of is as limited as the papers
        it shares its files with."""
        wanted = adder.choice()
        if before is not None and self.limits(paper.id):
            if type(wanted) is not Chosen:
                return None
            if not adder.rules(before):
                return NOT_YOURS
        match wanted:
            case Everybody():
                readers = None
            case Chosen(people=people, groups=groups):
                readers = Readers(frozenset(people), frozenset(groups))
            case NotSaid():
                readers = self.starts_with(papers, paper.source, adder, paper)
        return self._set(paper.id, readers, adder.login)

    def starts_with(self, papers: Papers, source: Source, adder: Adder, new: Paper | None = None) -> Readers | None:
        """Who sees a paper of source that nobody said anything of: the readers of the papers that share files with it,
        and only who adds it when those differ. None is everybody. new is that paper, once there is one."""
        match self.book():
            case ReadersUnusable():
                return Readers(frozenset(), frozenset())
            case ReaderBook(papers=limited):
                pass
        but, main = (None, None) if new is None else (new.id, main_below_root(new))
        others = (one for one in papers.listed if one.id in limited and one.id != but)
        found = {limited[one.id] for one in others if self.shares(one, source, main)}
        if not found:
            return None
        alone = frozenset[str]() if adder.sight is None or adder.sight.owns else frozenset[str]((adder.login,))
        return found.pop() if len(found) == 1 else Readers(alone, frozenset())

    def set(self, paper: PaperId, adder: Adder) -> CannotDo | None:
        """Have the people adder wants, and no others, see a paper that is on the list."""
        match adder.choice():
            case Everybody() | NotSaid():
                return self._set(paper, None, adder.login)
            case Chosen(people=people, groups=groups):
                return self._set(paper, Readers(frozenset(people), frozenset(groups)), adder.login)

    def _set(self, paper: PaperId, readers: Readers | None, login: Login) -> CannotDo | None:
        """Write it down."""
        refused = self.change.set_readers(paper, readers, {"login": login})
        return None if refused is None else why_not(refused)

    def as_backed_up(self, paper: PaperId, then: ReaderBook | ReadersUnusable, login: Login) -> CannotDo | None:
        """Limit a paper that a backup brings onto the list as it was limited then. What is known of it now goes first.
        People who left since stay out, and those of a group that is gone are named one by one."""
        if self.limits(paper):
            return None
        match then, self.book():
            case ReaderBook(papers=papers), ReaderBook() as now if paper in papers:
                gone = (one for one in then.groups if one.id in papers[paper].groups and now.group(one.id) is None)
                people = papers[paper].people.union(*(one.people for one in gone))
                here = frozenset(self.members() or ())
                there = frozenset(one.id for one in now.groups)
                return self._set(paper, Readers(people & here, papers[paper].groups & there), login)
            case ReaderBook(), ReaderBook():
                return None
            case ((ReaderBook() | ReadersUnusable()), (ReaderBook() | ReadersUnusable())):
                return self._set(paper, Readers(frozenset(), frozenset()), login)

    def forget_who_left(self) -> None:
        """Take who is no longer on the list of people out of every choice. Nothing is written while nobody left, or while
        the list names no owner: a home always has one, so that list is not whole."""
        members = self.members()
        match self.book():
            case ReaderBook() as book if (
                members and "owner" in members.values() and not _named_in(book) <= frozenset(members)
            ):
                self.change.forget_who_left()
            case ReaderBook() | ReadersUnusable():
                pass


def _named_in(book: ReaderBook) -> frozenset[str]:
    """Everybody the book names."""
    everyone: Iterable[frozenset[str]] = (
        *(group.people for group in book.groups),
        *(readers.people for readers in book.papers.values()),
    )
    return frozenset[str]().union(*everyone)
