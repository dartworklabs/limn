"""What the commands of this machine ask a running home (limn.home.control_application), each read into what it takes."""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeAlias

from limn.home.contracts import Arrival, Chosen, NotSaid, PinsNotSaid, PinsOfHome, PinsOfInstance, Wanted, WhosePins
from limn.home.github_parse import branch_in
from limn.home.links_parse import address_in
from limn.home.papers_parse import NotPapers, paper_in
from limn.home.rules import ID_RE
from limn.home.values import (
    Branch,
    InstanceName,
    LinkId,
    Login,
    MainFile,
    Paper,
    PaperId,
    PinCount,
    RepositoryName,
    Title,
    Url,
)
from limn.platform.json_parse import is_object
from limn.platform.text import is_text
from limn.platform.values import is_int


@dataclass(frozen=True)
class AskPapers:
    """Every paper, as it stands."""


@dataclass(frozen=True)
class AskAdd:
    """Put a folder's paper on the list, wherever the folder is."""

    paper: Paper
    readers: Wanted = field(default_factory=NotSaid)


@dataclass(frozen=True)
class AskMain:
    """What the home would make of a main file."""

    folder: Path
    main: MainFile


@dataclass(frozen=True)
class AskRemove:
    """Take a paper off the list."""

    paper: PaperId


@dataclass(frozen=True)
class AskSettle:
    """Close the address a paper had before."""

    paper: PaperId


@dataclass(frozen=True)
class AskBackup:
    """Make a backup now."""


@dataclass(frozen=True)
class AskRestore:
    """Put papers back from a backup, or the one."""

    archive: Path
    paper: PaperId | None


@dataclass(frozen=True)
class AskImport:
    """Take an instance in."""

    arrival: Arrival


@dataclass(frozen=True)
class AskRepository:
    """What GitHub says of a repository of this name."""

    name: RepositoryName


@dataclass(frozen=True)
class AskBranches:
    """What a paper can follow at GitHub."""

    paper: PaperId


@dataclass(frozen=True)
class AskFollow:
    """Have a paper follow a branch at GitHub, None for the one AskBranches answers."""

    paper: PaperId
    branch: Branch | None


@dataclass(frozen=True)
class AskLinks:
    """Every link, as it stands."""


@dataclass(frozen=True)
class AskLinkAdd:
    """Put another Limn's address on the list, in the name of an owner."""

    title: Title
    address: Url
    login: Login
    readers: Wanted


@dataclass(frozen=True)
class AskLinkRemove:
    """Take a link off the list, in the name of an owner."""

    link: LinkId
    login: Login


Asked: TypeAlias = (
    AskPapers
    | AskAdd
    | AskMain
    | AskRemove
    | AskSettle
    | AskBackup
    | AskRestore
    | AskImport
    | AskRepository
    | AskBranches
    | AskFollow
    | AskLinks
    | AskLinkAdd
    | AskLinkRemove
)
_Object: TypeAlias = "dict[str, object]"
_WHOSE: dict[str, WhosePins] = {"home": PinsOfHome(), "instance": PinsOfInstance()}


def _paper_id(held: _Object) -> PaperId | None:
    """The paper the request names."""
    name = held.get("paper")
    return PaperId(name) if is_text(name) and ID_RE.fullmatch(name) else None


def _path(held: _Object, name: str) -> Path | None:
    """An absolute path of the request."""
    value = held.get(name)
    return Path(value) if is_text(value) and value.startswith("/") and "\0" not in value else None


def _readers(held: _Object) -> Wanted | None:
    """Who is to see the paper: the owners alone, or what follows when nobody says; None for anything else."""
    alone = held.get("owners_only")
    if alone is None:
        return NotSaid()
    return Chosen() if alone is True else None


def _add(held: _Object) -> Asked | None:
    """AskAdd."""
    match paper_in(held.get("paper")):
        case Paper() as paper:
            return None if (readers := _readers(held)) is None else AskAdd(paper, readers)
        case NotPapers():
            return None


def _main(held: _Object) -> Asked | None:
    """AskMain."""
    folder, main = _path(held, "folder"), held.get("main")
    return AskMain(folder, MainFile(main)) if folder is not None and is_text(main) else None


def _remove(held: _Object) -> Asked | None:
    """AskRemove."""
    paper = _paper_id(held)
    return None if paper is None else AskRemove(paper)


def _settle(held: _Object) -> Asked | None:
    """AskSettle."""
    paper = _paper_id(held)
    return None if paper is None else AskSettle(paper)


def _restore(held: _Object) -> Asked | None:
    """AskRestore."""
    archive, paper = _path(held, "archive"), _paper_id(held)
    if archive is None or (paper is None and held.get("paper") is not None):
        return None
    return AskRestore(archive, paper)


def _whose(held: _Object) -> WhosePins | None:
    """Whose pins are wanted; None for an answer nobody can give."""
    said = held.get("whose")
    if said is None:
        return PinsNotSaid()
    return _WHOSE.get(said) if is_text(said) else None


def _import(held: _Object) -> Asked | None:
    """AskImport."""
    if (whose := _whose(held)) is None or (readers := _readers(held)) is None:
        return None
    state, name, pins, opened = _path(held, "state"), held.get("instance"), held.get("pins"), held.get("open")
    if state is None or not is_text(name) or ID_RE.fullmatch(name) is None or not is_int(pins) or not is_int(opened):
        return None
    match paper_in(held.get("paper")):
        case Paper() as paper:
            return AskImport(
                Arrival(paper, InstanceName(name), state, PinCount(pins), PinCount(opened), whose, readers)
            )
        case NotPapers():
            return None


def _repository(held: _Object) -> Asked | None:
    """AskRepository."""
    name = held.get("name")
    return AskRepository(RepositoryName(name)) if is_text(name) else None


def _branches(held: _Object) -> Asked | None:
    """AskBranches."""
    paper = _paper_id(held)
    return None if paper is None else AskBranches(paper)


def _follow(held: _Object) -> Asked | None:
    """AskFollow."""
    paper, said = _paper_id(held), held.get("branch")
    branch = branch_in(said)
    return None if paper is None or (branch is None and said is not None) else AskFollow(paper, branch)


def _link_add(held: _Object) -> Asked | None:
    """AskLinkAdd."""
    title, address, login = held.get("title"), address_in(held.get("address")), held.get("login")
    readers = _readers(held)
    if not is_text(title) or not title.isprintable() or not title.strip() or address is None:
        return None
    return None if not is_text(login) or readers is None else AskLinkAdd(Title(title), address, Login(login), readers)


def _link_remove(held: _Object) -> Asked | None:
    """AskLinkRemove."""
    link, login = held.get("link"), held.get("login")
    if not is_text(link) or ID_RE.fullmatch(link) is None or not is_text(login):
        return None
    return AskLinkRemove(LinkId(PaperId(link)), Login(login))


_READ: dict[str, Callable[[_Object], Asked | None]] = {
    "papers": lambda _held: AskPapers(),
    "add": _add,
    "main": _main,
    "remove": _remove,
    "settle": _settle,
    "backup": lambda _held: AskBackup(),
    "restore": _restore,
    "import": _import,
    "repository": _repository,
    "branches": _branches,
    "follow": _follow,
    "links": lambda _held: AskLinks(),
    "link_add": _link_add,
    "link_remove": _link_remove,
}


def asked_in(document: object) -> Asked | None:
    """What a command asks; None for anything this version does not know."""
    if not is_object(document):
        return None
    what = document.get("do")
    read = _READ.get(what) if is_text(what) else None
    return None if read is None else read(document)
