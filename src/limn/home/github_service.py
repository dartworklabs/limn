"""What GitHub says of the repositories the home's tokens can read (docs/handbook/home.md, §GitHub 저장소)."""

import http.client
import json
import ssl
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

from limn.home.contracts import CannotDo
from limn.home.github_parse import (
    GithubToken,
    Repository,
    Tree,
    TreeFile,
    branches_in,
    repositories_in,
    repository_in,
    tree_in,
)
from limn.home.manuscript_parse import MAIN_NAMES, is_main, title_in
from limn.home.values import Branch, MainFile, ReasonCode, RepositoryNumber, Title, Words

API = "https://api.github.com"
WAIT = 20.0
MOST = 32 << 20  # of one answer: the file list of a big repository
PAGE, PAGES = 100, 20
BRANCH_PAGES = 5
CANDIDATES = 40
CANDIDATE_MOST = 512 * 1024
REDIRECTS = 3

_loads: Callable[[bytes], object] = json.loads

UNREACHABLE = CannotDo(ReasonCode("github_unreachable"), Words("GitHub에 연결할 수 없습니다. 잠시 뒤 다시 해 보세요."))
EXPIRED = CannotDo(
    ReasonCode("token_expired"), Words("이 서버의 GitHub 토큰이 만료되었거나 취소되었습니다. 관리자에게 알리세요.")
)
NOT_FOUND = CannotDo(
    ReasonCode("repository_not_found"), Words("저장소를 찾을 수 없습니다. 이름이 바뀌었거나 지워졌을 수 있습니다.")
)
LIMITED = CannotDo(ReasonCode("github_unreachable"), Words("GitHub가 요청을 잠시 막았습니다. 몇 분 뒤 다시 해 보세요."))


@dataclass(frozen=True)
class Candidate:
    """A manuscript found in a repository."""

    main: MainFile
    title: Title | None


@dataclass(frozen=True)
class Found:
    """The manuscripts of a repository; truncated when GitHub did not list every file."""

    manuscripts: tuple[Candidate, ...]
    truncated: bool


@dataclass(frozen=True)
class Github:
    """GitHub's API. api is its address, which a test answers itself."""

    api: str = API

    def _connection(self) -> http.client.HTTPConnection:
        """A connection to the API: TLS, but for a test on this machine."""
        place = urlsplit(self.api)
        host = place.hostname or ""
        if place.scheme == "https":
            return http.client.HTTPSConnection(host, place.port, timeout=WAIT, context=ssl.create_default_context())
        if host not in ("127.0.0.1", "localhost"):
            raise OSError("the API is asked over https only")
        return http.client.HTTPConnection(host, place.port, timeout=WAIT)

    def _ask(self, token: GithubToken, path: str, media: str = "application/vnd.github+json") -> bytes | CannotDo:
        """The body of GET path with the token. A redirect is followed only within the API: a token is never sent to
        another host."""
        headers = {
            "Authorization": "Bearer " + token.secret,
            "Accept": media,
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "limn",
        }
        for _ in range(REDIRECTS + 1):
            try:
                connection = self._connection()
                try:
                    connection.request("GET", path, headers=headers)
                    response = connection.getresponse()
                    status, moved = response.status, response.getheader("Location") or ""
                    left, body = response.getheader("X-RateLimit-Remaining"), response.read(MOST + 1)
                finally:
                    connection.close()
            except (OSError, http.client.HTTPException):
                return UNREACHABLE
            if status not in (301, 302, 307, 308):
                return self._judged(status, left, body)
            if not moved.startswith(self.api + "/"):
                return NOT_FOUND
            path = moved[len(self.api) :]
        return NOT_FOUND

    @staticmethod
    def _judged(status: int, left: str | None, body: bytes) -> bytes | CannotDo:
        """The body of a good answer, or what a bad one means."""
        match status:
            case 200 if len(body) <= MOST:
                return body
            case 401:
                return EXPIRED
            case 403 | 429 if left == "0" or status == 429:
                return LIMITED
            case 403 | 404 | 409 | 451:  # 409 is an empty repository
                return NOT_FOUND
            case int():
                return UNREACHABLE

    def _json(self, token: GithubToken, path: str) -> "Answered | CannotDo":
        """The JSON of GET path."""
        match self._ask(token, path):
            case CannotDo() as why:
                return why
            case bytes() as body:
                try:
                    return Answered(_loads(body))
                except (ValueError, RecursionError):
                    return UNREACHABLE

    def repositories(self, token: GithubToken) -> tuple[Repository, ...] | CannotDo:
        """The repositories of the token's owner it can read, the last pushed first."""
        found: list[Repository] = []
        for page in range(1, PAGES + 1):
            path = "/user/repos?per_page=%d&page=%d&sort=pushed" % (PAGE, page)
            match self._json(token, path):
                case CannotDo() as why:
                    return why
                case Answered(value=value):
                    pass
            listed = repositories_in(value)
            if listed is None:
                return UNREACHABLE
            found += [r for r in listed if r.name.partition("/")[0].lower() == token.owner.lower()]
            if len(listed) < PAGE:
                break
        return tuple(found)

    def repository(self, token: GithubToken, number: RepositoryNumber) -> Repository | CannotDo:
        """One repository, whatever it is called now."""
        match self._json(token, "/repositories/%d" % number):
            case CannotDo() as why:
                return why
            case Answered(value=value):
                return repository_in(value) or NOT_FOUND

    def named(self, token: GithubToken, name: str) -> Repository | CannotDo:
        """One repository by its owner/name, which may be an older one."""
        match self._json(token, "/repos/" + quote(name)):
            case CannotDo() as why:
                return why
            case Answered(value=value):
                return repository_in(value) or NOT_FOUND

    def branches(self, token: GithubToken, repository: Repository) -> tuple[Branch, ...] | CannotDo:
        """The repository's branches, its default one first."""
        found: list[Branch] = []
        for page in range(1, BRANCH_PAGES + 1):
            path = "/repos/%s/branches?per_page=%d&page=%d" % (quote(repository.name), PAGE, page)
            match self._json(token, path):
                case CannotDo() as why:
                    return why
                case Answered(value=value):
                    pass
            listed = branches_in(value)
            if listed is None:
                return UNREACHABLE
            found += listed
            if len(listed) < PAGE:
                break
        return (repository.branch, *(one for one in found if one != repository.branch))

    def has_branch(self, token: GithubToken, repository: Repository, branch: Branch) -> bool | CannotDo:
        """Whether the branch is there."""
        path = "/repos/%s/branches/%s" % (quote(repository.name), quote(branch, safe=""))
        match self._json(token, path):
            case CannotDo() as why:
                return False if why is NOT_FOUND else why
            case Answered():
                return True

    def manuscripts(self, token: GithubToken, repository: Repository) -> Found | CannotDo:
        """The manuscripts in the last commit of the repository's branch, looked for in its likeliest files."""
        at = "/repos/%s/git" % quote(repository.name)
        match self._json(token, "%s/trees/%s?recursive=1" % (at, quote(repository.branch, safe=""))):
            case CannotDo() as why:
                return why
            case Answered(value=value):
                tree = tree_in(value)
        if tree is None:
            return UNREACHABLE
        found: list[Candidate] = []
        for file in likeliest(tree):
            match self._ask(token, "%s/blobs/%s" % (at, file.sha), "application/vnd.github.raw+json"):
                case CannotDo() as why:
                    return why
                case bytes() as body:
                    text = body.decode("utf-8", "replace")
            if is_main(file.path, text):
                found.append(Candidate(MainFile(file.path), title_in(file.path, text)))
        return Found(tuple(found), tree.truncated)


@dataclass(frozen=True)
class Answered:
    """An answer's JSON."""

    value: object


def likeliest(tree: Tree) -> Sequence[TreeFile]:
    """The files that may be a manuscript's main one: those named as one first, then the ones least deep."""

    def place(file: TreeFile) -> tuple[bool, int, str]:
        """Where the file comes in the search."""
        name = file.path.rpartition("/")[2]
        return name.rpartition(".")[0].lower() not in MAIN_NAMES, file.path.count("/"), file.path

    sources = [
        file
        for file in tree.files
        if file.path.lower().endswith((".tex", ".typ")) and file.size <= CANDIDATE_MOST and ":" not in file.path
        if not any(part.startswith(".") for part in file.path.split("/"))
    ]
    return sorted(sources, key=place)[:CANDIDATES]
