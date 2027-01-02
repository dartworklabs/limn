"""The bodies and queries of a home's own requests, each read once into what its answer needs."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TypeAlias

from limn.home.contracts import Chosen, Everybody, NotSaid, Wanted
from limn.home.github_parse import branch_in
from limn.home.links_parse import address_in
from limn.home.values import Branch, BuildRoot, GroupId, GroupName, Login, MainFile, RepositoryNumber, Title, Url
from limn.platform.json_parse import is_list, is_object
from limn.platform.text import is_text
from limn.platform.values import is_int
from limn.web.errors import InputRejected

Json: TypeAlias = Mapping[str, object]
PATH_MAX = 400
DEVICE_MAX = 40
CODE_MAX = 64
NAME_MAX = 40  # letters of a group's name
TITLE_MAX = 200  # letters of a link's title
PEOPLE_MAX = 1000  # names in one list
MANUSCRIPTS = (".tex", ".typ")


@dataclass(frozen=True)
class AddRepository:
    """Connect a manuscript of a repository. build_root is None to find it from what the manuscript reads, branch for the
    default one."""

    repository: RepositoryNumber
    main: MainFile
    build_root: BuildRoot | None
    readers: Wanted
    branch: Branch | None = None


@dataclass(frozen=True)
class AskBranch:
    """A repository's branch, None for its default one."""

    repository: RepositoryNumber
    branch: Branch | None


@dataclass(frozen=True)
class AddFolder:
    """Connect a manuscript of a folder on this server."""

    folder: Path
    main: MainFile
    readers: Wanted


@dataclass(frozen=True)
class AddLink:
    """Put another Limn's address on the list."""

    title: Title
    address: Url
    readers: Wanted


@dataclass(frozen=True)
class AskGroup:
    """A group as it is to be."""

    name: GroupName
    people: frozenset[Login]


@dataclass(frozen=True)
class Redeem:
    """A code to be changed for a token, and the name of the computer that will hold it."""

    code: str
    device: str


def _bad(message: str) -> InputRejected:
    """A field that cannot be used."""
    return InputRejected(message, "bad_field")


def _plain(value: object, most: int) -> str | None:
    """A text of one line, neither empty nor longer than most."""
    return value if is_text(value) and 0 < len(value) <= most and value.isprintable() else None


def path_below(value: object) -> PurePosixPath | None:
    """A path below the repository's root as git lists one: no step up, no hidden part, and no colon, which separates the
    parts of a document's name on the command line."""
    text = _plain(value, PATH_MAX)
    if text is None or ":" in text or "\\" in text:
        return None
    path = PurePosixPath(text)
    if path.is_absolute() or any(part.startswith(".") for part in path.parts):
        return None
    return path


def main_file(value: object) -> MainFile | InputRejected:
    """The manuscript's main file."""
    path = path_below(value)
    if path is None or not path.parts or path.suffix.lower() not in MANUSCRIPTS:
        return _bad("main 은 저장소 안의 .tex 나 .typ 파일 경로입니다.")
    return MainFile(str(path))


def build_root(value: object, main: MainFile) -> BuildRoot | InputRejected:
    """The folder a build copies: "." for everything, or one that holds the main file."""
    path = path_below(value)
    if path is None or not PurePosixPath(main).is_relative_to(path):
        return _bad("build_root 는 원고 파일을 담은 저장소 안의 폴더입니다.")
    return BuildRoot(str(path))


def repository_number(value: object) -> RepositoryNumber | InputRejected:
    """GitHub's number of a repository."""
    return (
        RepositoryNumber(value) if is_int(value) and 0 < value < 1 << 63 else _bad("repository 는 저장소 번호입니다.")
    )


def _names(value: object, most: int) -> frozenset[str] | None:
    """A list of texts of one line each, none longer than most."""
    if not is_list(value) or len(value) > PEOPLE_MAX:
        return None
    names = [name for one in value if (name := _plain(one, most)) is not None]
    return frozenset(names) if len(names) == len(value) else None


def _branch(value: object) -> Branch | None | InputRejected:
    """A branch's name, None when none is given."""
    if value is None:
        return None
    return branch_in(value) or _bad("branch 는 브랜치 이름입니다.")


def branch_request(body: Json) -> Branch | None | InputRejected:
    """The branch a body names, None for what follows when it names none."""
    return _branch(body.get("branch"))


def readers_request(body: Json, otherwise: Wanted) -> Wanted | InputRejected:
    """The readers a body asks for: null for everybody, or the people and groups by name; otherwise when it says
    nothing of them."""
    if "readers" not in body:
        return otherwise
    asked = body["readers"]
    if asked is None:
        return Everybody()
    people, groups = (_names(asked.get(key), 400) if is_object(asked) else None for key in ("people", "groups"))
    if people is None or groups is None:
        return _bad("readers 는 null 이거나 people 과 groups 목록입니다.")
    return Chosen(frozenset(Login(one) for one in people), frozenset(GroupId(one) for one in groups))


def group_request(body: Json) -> AskGroup | InputRejected:
    """POST /api/groups/add and /api/groups/<id>/change."""
    given, people = body.get("name"), _names(body.get("people"), 400)
    name = _plain(" ".join(given.split()), NAME_MAX) if is_text(given) else None
    if name is None or people is None:
        return _bad("그룹에는 %d자까지의 이름과 사람 목록이 있어야 합니다." % NAME_MAX)
    return AskGroup(GroupName(name), frozenset(Login(one) for one in people))


def add_request(body: Json) -> AddRepository | AddFolder | InputRejected:
    """POST /api/papers/add."""
    main = main_file(body.get("main"))
    if isinstance(main, InputRejected):
        return main
    readers = readers_request(body, NotSaid())
    if isinstance(readers, InputRejected):
        return readers
    source = body.get("source")
    if source == "folder":
        folder = _plain(body.get("folder"), 4096)
        if folder is None or not folder.startswith("/"):
            return _bad("folder 는 이 서버의 폴더 경로입니다.")
        return AddFolder(Path(folder), main, readers)
    if source != "github":
        return _bad("source 는 github 나 folder 입니다.")
    number = repository_number(body.get("repository"))
    if isinstance(number, InputRejected):
        return number
    asked = body.get("build_root")
    root, branch = None if asked is None else build_root(asked, main), branch_request(body)
    if isinstance(root, InputRejected):
        return root
    return branch if isinstance(branch, InputRejected) else AddRepository(number, main, root, readers, branch)


def link_title(value: object) -> Title | InputRejected:
    """What the list calls a link: one line, its spaces made single."""
    title = _plain(" ".join(value.split()), TITLE_MAX) if is_text(value) else None
    return _bad("이름은 %d자까지의 한 줄입니다." % TITLE_MAX) if title is None else Title(title)


def link_address(value: object) -> Url | InputRejected:
    """Where a link leads."""
    address = address_in(value.strip()) if is_text(value) else None
    return _bad("주소는 https:// 나 http:// 로 시작하는 웹 주소입니다.") if address is None else address


def link_request(body: Json) -> AddLink | InputRejected:
    """POST /api/links/add."""
    title, address = link_title(body.get("title")), link_address(body.get("address"))
    readers = readers_request(body, NotSaid())
    if isinstance(title, InputRejected):
        return title
    if isinstance(address, InputRejected):
        return address
    return readers if isinstance(readers, InputRejected) else AddLink(title, address, readers)


def _at(number: RepositoryNumber | InputRejected, branch: Branch | None | InputRejected) -> AskBranch | InputRejected:
    """The branch of the repository, once both can be used."""
    if isinstance(number, InputRejected):
        return number
    return branch if isinstance(branch, InputRejected) else AskBranch(number, branch)


def refresh_request(body: Json) -> AskBranch | None | InputRejected:
    """POST /api/sources/refresh: the repository to look through, None for the list of them."""
    asked = body.get("repository")
    return None if asked is None else _at(repository_number(asked), branch_request(body))


def asked_repository(query: Mapping[str, list[str]]) -> AskBranch | InputRejected:
    """?repository= and ?branch= of GET /api/sources/github/manuscripts."""
    given = query.get("repository", [""])[0]
    number = repository_number(int(given) if given.isascii() and given.isdigit() and len(given) < 20 else None)
    return _at(number, _branch(query.get("branch", [None])[0]))


def redeem_request(body: Json) -> Redeem | InputRejected:
    """POST /api/agents/redeem."""
    code, device = _plain(body.get("code"), CODE_MAX), _plain(body.get("device"), 200)
    if code is None:
        return _bad("code 가 없습니다.")
    return Redeem(code, " ".join((device or "").split())[:DEVICE_MAX] or "computer")
