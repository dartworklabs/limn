"""The bodies and queries of a home's own requests, each read once into what its answer needs."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TypeAlias

from limn.home.values import BuildRoot, MainFile, RepositoryNumber
from limn.platform.text import is_text
from limn.platform.values import is_int
from limn.web.errors import InputRejected

Json: TypeAlias = Mapping[str, object]
PATH_MAX = 400
DEVICE_MAX = 40
CODE_MAX = 64
MANUSCRIPTS = (".tex", ".typ")


@dataclass(frozen=True)
class AddRepository:
    """Connect a manuscript of a repository. build_root is None to find it from what the manuscript reads."""

    repository: RepositoryNumber
    main: MainFile
    build_root: BuildRoot | None


@dataclass(frozen=True)
class AddFolder:
    """Connect a manuscript of a folder on this server."""

    folder: Path
    main: MainFile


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


def add_request(body: Json) -> AddRepository | AddFolder | InputRejected:
    """POST /api/papers/add."""
    main = main_file(body.get("main"))
    if isinstance(main, InputRejected):
        return main
    source = body.get("source")
    if source == "folder":
        folder = _plain(body.get("folder"), 4096)
        if folder is None or not folder.startswith("/"):
            return _bad("folder 는 이 서버의 폴더 경로입니다.")
        return AddFolder(Path(folder), main)
    if source != "github":
        return _bad("source 는 github 나 folder 입니다.")
    number = repository_number(body.get("repository"))
    if isinstance(number, InputRejected):
        return number
    asked = body.get("build_root")
    root = None if asked is None else build_root(asked, main)
    return root if isinstance(root, InputRejected) else AddRepository(number, main, root)


def refresh_request(body: Json) -> RepositoryNumber | None | InputRejected:
    """POST /api/sources/refresh: the repository to look through, None for the list of them."""
    asked = body.get("repository")
    return None if asked is None else repository_number(asked)


def asked_repository(query: Mapping[str, list[str]]) -> RepositoryNumber | InputRejected:
    """?repository= of GET /api/sources/github/manuscripts."""
    given = query.get("repository", [""])[0]
    return repository_number(int(given) if given.isascii() and given.isdigit() and len(given) < 20 else None)


def redeem_request(body: Json) -> Redeem | InputRejected:
    """POST /api/agents/redeem."""
    code, device = _plain(body.get("code"), CODE_MAX), _plain(body.get("device"), 200)
    if code is None:
        return _bad("code 가 없습니다.")
    return Redeem(code, " ".join((device or "").split())[:DEVICE_MAX] or "computer")
