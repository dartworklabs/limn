"""What can be connected, kept in memory: the repositories the home's GitHub tokens can read and the manuscripts found in
each. A GET answers what is here; only a person's request asks GitHub (docs/handbook/home.md, §GitHub 저장소)."""

import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace

from limn.home.contracts import CannotDo
from limn.home.github_parse import GithubToken, Repository
from limn.home.github_service import Found, Github
from limn.home.github_store import TokensUnusable
from limn.home.values import GithubSource, Moment, ReasonCode, RepositoryName, RepositoryNumber, Words

MISSING = CannotDo(
    ReasonCode("token_missing"),
    Words("이 서버의 GitHub 토큰으로는 이 저장소를 읽을 수 없습니다. 관리자에게 알리세요."),
)


@dataclass(frozen=True)
class Problem:
    """A token whose repositories could not be listed."""

    owner: str
    why: CannotDo


@dataclass(frozen=True)
class Listing:
    """The repositories, when they were asked for, and the tokens that did not answer."""

    checked: Moment | None = None
    busy: bool = False
    repositories: tuple[Repository, ...] = ()
    problems: tuple[Problem, ...] = ()


@dataclass(frozen=True)
class Searched:
    """One repository's manuscripts; why says what kept the last search from an answer."""

    checked: Moment | None = None
    busy: bool = False
    found: Found | None = None
    why: CannotDo | None = None


@dataclass
class Catalogue:
    """The lists. tokens reads github.json each time, now gives this server's time."""

    github: Github
    tokens: Callable[[], tuple[GithubToken, ...]]
    now: Callable[[], Moment]
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _listing: Listing = field(default_factory=Listing)
    _searched: dict[RepositoryNumber, Searched] = field(default_factory=dict)

    def held(self) -> tuple[GithubToken, ...]:
        """The tokens now; none while the file cannot be used, which listing reports."""
        try:
            return self.tokens()
        except TokensUnusable:
            return ()

    def listing(self) -> Listing:
        """The repositories as last listed."""
        return self._listing

    def searched(self, number: RepositoryNumber) -> Searched:
        """A repository's manuscripts as last found."""
        return self._searched.get(number, Searched())

    def known(self, number: RepositoryNumber) -> Repository | None:
        """A repository of the last list."""
        return next((r for r in self._listing.repositories if r.number == number), None)

    def refresh(self, number: RepositoryNumber | None) -> CannotDo | None:
        """Ask GitHub for the list, or for one repository's manuscripts, unless that is being asked already."""
        if number is None:
            with self._lock:
                if self._listing.busy:
                    return None
                self._listing = replace(self._listing, busy=True)
            threading.Thread(target=self._list, name="limn-github-list", daemon=True).start()
            return None
        repository = self.known(number)
        token = None if repository is None else self.token_of(repository)
        if repository is None or token is None:
            return MISSING
        with self._lock:
            before = self.searched(number)
            if before.busy:
                return None
            self._searched[number] = replace(before, busy=True)
        threading.Thread(target=self._search, args=(token, repository), name="limn-github-search", daemon=True).start()
        return None

    def token_of(self, repository: Repository) -> GithubToken | None:
        """The token that reads the repository: that of its owner."""
        return self._owners(repository.name)

    def token_for(self, source: GithubSource) -> GithubToken | None:
        """The token that reads a paper's repository."""
        return self._owners(source.name)

    def _owners(self, name: RepositoryName) -> GithubToken | None:
        """The token of a repository's owner."""
        owner = name.partition("/")[0].lower()
        return next((t for t in self.held() if t.owner.lower() == owner), None)

    def _list(self) -> None:
        """Ask every token for its repositories. A token that does not answer keeps those it had."""
        before, found, problems = self._listing, list[Repository](), list[Problem]()
        try:
            try:
                tokens = self.tokens()
            except TokensUnusable:
                tokens = ()
                words = Words("GitHub 토큰 파일을 읽을 수 없습니다. 관리자에게 알리세요.")
                problems.append(Problem("", CannotDo(ReasonCode("token_missing"), words)))
            for token in tokens:
                match self.github.repositories(token):
                    case CannotDo() as why:
                        problems.append(Problem(token.owner, why))
                        owned = token.owner.lower() + "/"
                        found += [r for r in before.repositories if r.name.lower().startswith(owned)]
                    case tuple() as repositories:
                        found += repositories
        finally:
            found.sort(key=lambda r: r.pushed or "", reverse=True)
            self._listing = Listing(self.now(), False, tuple(found), tuple(problems))

    def _search(self, token: GithubToken, repository: Repository) -> None:
        """Look through one repository."""
        searched = Searched(self.now(), False, self.searched(repository.number).found, None)
        try:
            match self.github.manuscripts(token, repository):
                case CannotDo() as why:
                    searched = replace(searched, why=why)
                case Found() as found:
                    searched = replace(searched, found=found)
        finally:
            self._searched[repository.number] = searched

    def wait_idle(self, most: float) -> bool:
        """Wait until nothing is being asked, for at most this long."""
        until = time.monotonic() + most
        while self._listing.busy or any(s.busy for s in list(self._searched.values())):
            if time.monotonic() > until:
                return False
            time.sleep(0.02)
        return True

    def numbers(self) -> Mapping[RepositoryNumber, Repository]:
        """The repositories of the last list by number."""
        return {r.number: r for r in self._listing.repositories}
