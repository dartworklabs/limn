"""papers.json (limn-papers/1) as the papers of a home, and back. A file with anything in it that this version cannot use
is refused whole: a home that started with fewer papers would write the rest away."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from limn.home.rules import ID_RE
from limn.home.values import (
    Branch,
    BuildRoot,
    Connecting,
    Failed,
    FolderSource,
    Former,
    GithubSource,
    Inside,
    InstanceName,
    Login,
    MainFile,
    Moment,
    Origin,
    Paper,
    PaperId,
    Papers,
    PinsSeen,
    Port,
    Ready,
    ReasonCode,
    Removed,
    RepositoryName,
    RepositoryNumber,
    ServeArg,
    Source,
    Standing,
    Title,
    Unknown,
    Url,
    Words,
)
from limn.platform.json_parse import is_list, is_object
from limn.platform.text import is_text
from limn.platform.values import is_int

SCHEMA = "limn-papers/1"
_PAPER_FIELDS = frozenset(
    [
        "id",
        "state",
        "reason",
        "source",
        "main",
        "build_root",
        "title",
        "added_by",
        "added_at",
        "serve_args",
        "former",
        "inside",
        "instance",
        "clones",
    ]
)


@dataclass(frozen=True)
class NotPapers:
    """Why the text is no list of papers this version can use."""

    why: str


class _Unusable(Exception):
    """What is wrong, on its way to papers_in."""


def below(path: object) -> str | None:
    """path when it is a relative path that stays below its folder, written the plain way; None when it is not."""
    if not is_text(path) or not path or "\\" in path or "\0" in path:
        return None
    plain = PurePosixPath(path)
    return path if not plain.is_absolute() and ".." not in plain.parts and str(plain) == path else None


def _text(held: Mapping[str, object], name: str) -> str:
    """The text field name of held."""
    value = held.get(name)
    if not is_text(value):
        raise _Unusable("%s is not text" % name)
    return value


def _path(held: Mapping[str, object], name: str) -> str:
    """The field name of held as a path below the manuscript's folder."""
    path = below(held.get(name))
    if path is None:
        raise _Unusable("%s is not a path below the manuscript's folder" % name)
    return path


def _source(held: object) -> Source:
    """Where a paper's manuscript is."""
    if is_object(held) and held.get("kind") == "github":
        number = held.get("number")
        if not is_int(number):
            raise _Unusable("the repository has no number")
        return GithubSource(
            RepositoryNumber(number), RepositoryName(_text(held, "name")), Branch(_text(held, "branch"))
        )
    if is_object(held) and held.get("kind") == "folder":
        folder = Path(_text(held, "folder"))
        if not folder.is_absolute():
            raise _Unusable("the folder is not an absolute path")
        return FolderSource(folder, held.get("pulled") is True)
    raise _Unusable("its source is neither a repository nor a folder")


def _standing(held: Mapping[str, object]) -> Standing:
    """Where a paper stands."""
    state = held.get("state")
    if state == "connecting":
        return Connecting()
    if state == "ready":
        return Ready()
    if state == "removed":
        return Removed()
    reason = held.get("reason")
    if state == "failed" and is_object(reason):
        return Failed(ReasonCode(_text(reason, "code")), Words(_text(reason, "words")))
    raise _Unusable("its state is none this version knows")


def _former(held: object) -> Former | None:
    """The address of an imported instance."""
    if held is None:
        return None
    if not is_object(held):
        raise _Unusable("former is not an address")
    url, port = held.get("url"), held.get("port")
    if not is_int(port) or not 0 < port < 65536 or not (url is None or is_text(url)):
        raise _Unusable("former is not an address")
    return Former(None if url is None else Url(url), Port(port))


def _origin(held: object) -> Origin | None:
    """The instance a paper came from."""
    if held is None:
        return None
    if not is_object(held):
        raise _Unusable("instance is no object")
    state = Path(_text(held, "state"))
    if not state.is_absolute():
        raise _Unusable("the instance's state is not an absolute path")
    return Origin(InstanceName(_text(held, "name")), state, PinsSeen(_text(held, "pins")))


def _paper(held: object) -> Paper:
    """One entry of the list."""
    if not is_object(held):
        raise _Unusable("an entry is no object")
    wanted = _text(held, "id")
    if not ID_RE.fullmatch(wanted):
        raise _Unusable("%r is no paper's id" % wanted[:60])
    args = held.get("serve_args", [])
    if not is_list(args):
        raise _Unusable("serve_args is no list")
    clones = held.get("clones", [])
    if not is_list(clones) or not all(is_text(name) for name in clones):
        raise _Unusable("clones is no list of repositories")
    kept = [arg for arg in args if is_text(arg)]
    if len(kept) != len(args):
        raise _Unusable("serve_args holds something that is no text")
    try:
        return Paper(
            PaperId(wanted),
            _standing(held),
            _source(held.get("source")),
            MainFile(_path(held, "main")),
            BuildRoot(_path(held, "build_root")),
            Title(_text(held, "title")),
            Login(_text(held, "added_by")),
            Moment(_text(held, "added_at")),
            tuple(ServeArg(arg) for arg in kept),
            _former(held.get("former")),
            Inside(_path(held, "inside") if "inside" in held else "."),
            _origin(held.get("instance")),
            tuple(RepositoryName(name) for name in clones if is_text(name)),
            Unknown({key: value for key, value in held.items() if key not in _PAPER_FIELDS}),
        )
    except _Unusable as wrong:
        raise _Unusable("%s: %s" % (wanted, wrong)) from None


def paper_in(held: object) -> Paper | NotPapers:
    """One paper written as papers.json has it."""
    try:
        return _paper(held)
    except _Unusable as wrong:
        return NotPapers(str(wrong))


def papers_in(document: object) -> Papers | NotPapers:
    """The papers of a parsed papers.json."""
    if not is_object(document) or document.get("schema") != SCHEMA:
        return NotPapers("it is not a %s file" % SCHEMA)
    listed = document.get("papers")
    if not is_list(listed):
        return NotPapers("it has no list of papers")
    try:
        papers = tuple(_paper(held) for held in listed)
    except _Unusable as wrong:
        return NotPapers(str(wrong))
    if len({paper.id for paper in papers}) != len(papers):
        return NotPapers("two papers have one id")
    return Papers(papers, Unknown({k: v for k, v in document.items() if k not in ("schema", "papers")}))


def _source_fields(source: Source) -> dict[str, object]:
    """A source as it is stored."""
    match source:
        case GithubSource(number=number, name=name, branch=branch):
            return {"kind": "github", "number": number, "name": name, "branch": branch}
        case FolderSource(folder=folder, pulled=pulled):
            return {"kind": "folder", "folder": str(folder), "pulled": pulled}


def _standing_fields(standing: Standing) -> dict[str, object]:
    """A standing as it is stored."""
    match standing:
        case Connecting():
            return {"state": "connecting"}
        case Failed(reason=reason, words=words):
            return {"state": "failed", "reason": {"code": reason, "words": words}}
        case Ready():
            return {"state": "ready"}
        case Removed():
            return {"state": "removed"}


def _origin_fields(origin: Origin | None) -> dict[str, object]:
    """Where a paper came from, as it is stored."""
    if origin is None:
        return {}
    return {"instance": {"name": origin.name, "state": str(origin.state), "pins": origin.pins}}


def paper_fields(paper: Paper) -> dict[str, object]:
    """A paper as it is stored."""
    return {
        "id": paper.id,
        **_standing_fields(paper.standing),
        "source": _source_fields(paper.source),
        "main": paper.main,
        "build_root": paper.build_root,
        "title": paper.title,
        "added_by": paper.added_by,
        "added_at": paper.added_at,
        **({"serve_args": list(paper.serve_args)} if paper.serve_args else {}),
        **({"former": {"url": paper.former.url, "port": paper.former.port}} if paper.former is not None else {}),
        **({"inside": paper.inside} if paper.inside != "." else {}),
        **_origin_fields(paper.origin),
        **({"clones": list(paper.clones)} if paper.clones else {}),
        **paper.unknown,
    }


def document_of(papers: Papers) -> dict[str, object]:
    """papers.json's document."""
    return {"schema": SCHEMA, "papers": [paper_fields(paper) for paper in papers.listed], **papers.unknown}
