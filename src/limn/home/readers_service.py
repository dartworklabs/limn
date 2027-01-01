"""Who may see which paper of the home (docs/handbook/home.md, §논문을 볼 수 있는 사람): what a paper starts with when it
comes onto the list, and who it is that may change it. The rule itself is limn.security.readers_service.Sight."""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

from limn.home.contracts import CannotDo, Chosen, Everybody, NotSaid, Wanted
from limn.home.rules import share_files
from limn.home.values import Login, Paper, PaperId, Papers, ReasonCode, Source, Words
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
NO_GROUP = CannotDo(ReasonCode("no_such_group"), Words("없어진 그룹입니다. 화면을 새로 고친 뒤 다시 고르세요."))


@dataclass(frozen=True)
class Adder:
    """Who puts a paper on the list and who they want to see it. sight is what they see themselves of the others; None is
    this machine's administrator, who sees everything."""

    login: Login
    sight: Sight | None = None
    wanted: Wanted = field(default_factory=NotSaid)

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
    the home with their roles, None while their list cannot be used."""

    book: Callable[[], ReaderBook | ReadersUnusable]
    change: Readership
    members: Callable[[], Mapping[str, Role] | None]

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
        return any(share_files(paper.source, source) and not sight.sees(paper.id) for paper in papers.listed)

    def settle(self, papers: Papers, paper: Paper, comes_back: bool, adder: Adder) -> CannotDo | None:
        """Write down who sees a paper that is about to come onto the list.

        One that comes back keeps the limit it had, unless other readers are chosen: who adds it again may not know of
        it. A new one that nobody said anything of is as limited as the papers it shares its files with."""
        wanted = adder.choice()
        if comes_back and self.limits(paper.id) and type(wanted) is not Chosen:
            return None
        match wanted:
            case Everybody():
                readers = None
            case Chosen(people=people, groups=groups):
                readers = Readers(frozenset(people), frozenset(groups))
            case NotSaid():
                readers = self.starts_with(papers, paper.source, adder, paper.id)
        return self._set(paper.id, readers, adder.login)

    def starts_with(self, papers: Papers, source: Source, adder: Adder, but: PaperId | None = None) -> Readers | None:
        """Who sees a paper of source that nobody said anything of: the readers of the papers, other than but, that share
        files with it, and only who adds it when those differ. None is everybody."""
        match self.book():
            case ReadersUnusable():
                return Readers(frozenset(), frozenset())
            case ReaderBook(papers=limited):
                pass
        near = [one.id for one in papers.listed if one.id != but and share_files(one.source, source)]
        found = {limited[one] for one in near if one in limited}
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
        """Take who is no longer on the list of people out of every choice. Nothing is written while nobody left."""
        members = self.members()
        match self.book():
            case ReaderBook() as book if members is not None and not _named_in(book) <= frozenset(members):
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
