"""One line of GET /api/papers: what is stored of a paper and what its server says now, for the person who asks
(docs/handbook/home.md, §HTTP)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from limn.home.contracts import CannotDo, Condition, Listening, Starting, Stopped
from limn.home.rules import Row, in_order
from limn.home.summary_parse import Summary
from limn.home.values import Connecting, Failed, FolderSource, GithubSource, Moment, Paper, PaperId, Ready, Removed

Json = dict[str, object]

# Why a repository's new commits do not come in, as the page's own reasons: the watch's reason, then ours and the words.
NOT_FOLLOWED: Mapping[str, tuple[str, str]] = {
    "leads_outside": (
        "leads_outside",
        "새 커밋의 링크가 원고 폴더를 다른 곳으로 돌려놓아 가져오지 않았습니다. 저장소의 링크를 고치세요.",
    ),
    "diverged": (
        "diverged",
        "저장소의 이력이 바뀌었습니다. 곧 저절로 다시 받습니다. 지금 받으려면 다시 받기를 누르세요.",
    ),
    "fetch_failed": ("github_unreachable", "GitHub에서 새 내용을 확인하지 못하고 있습니다."),
    "fetch_timeout": ("github_unreachable", "GitHub에서 새 내용을 확인하지 못하고 있습니다."),
    "no_upstream": ("repository_not_found", "연결된 브랜치를 저장소에서 찾을 수 없습니다."),
}
HELD_UP = ("sync_blocked", "새 내용을 가져오지 못하고 있습니다.")
STOPPED = "이 논문의 서버가 멈췄습니다. 자세한 이유는 소유자에게 보입니다."
NO_PDF = "PDF를 만들지 못했습니다: %s"


@dataclass(frozen=True)
class Reader:
    """Who reads the list."""

    login: str
    edits: bool
    owns: bool


@dataclass(frozen=True)
class Seen:
    """One paper with how its server is doing and what it last said; summary is None when it did not answer. note is why
    the last fetching of it anew came to nothing, fresh whether it is one nobody has ever opened, seen_by how many people
    may see it, None for everybody, fetching whether its repository is fetched anew while it stays open."""

    paper: Paper
    condition: Condition
    summary: Summary | None
    note: CannotDo | None = None
    fresh: bool = False
    seen_by: int | None = None
    fetching: bool = False


def _place(paper: Paper) -> Json:
    """Where the manuscript is."""
    match paper.source:
        case GithubSource(name=name, branch=branch):
            return {"source": "github", "repository": name, "branch": branch, "folder": None}
        case FolderSource(folder=folder):
            return {"source": "folder", "repository": None, "branch": None, "folder": str(folder)}


def _trouble(reason: str | None, words: str | None) -> Json:
    """Why something is as it is."""
    return {"reason": reason, "error": words}


def _standing(seen: Seen, owns: bool) -> Json:
    """state, step, answering, stopped and why. Why a server stopped is in its own words, which name files of this
    machine, so an owner alone reads them. A paper that never had a PDF and whose build failed is one that could not
    be connected: the person who added it has to do something."""
    fixed: Json = {"step": None, "answering": False, "starting": False, "stopped": False, **_trouble(None, None)}
    match seen.paper.standing:
        case Connecting():
            return {**fixed, "state": "connecting", "step": "fetch"}
        case Failed(reason=reason, words=words):
            return {**fixed, "state": "failed", **_trouble(reason, words)}
        case Removed() | Ready():
            pass
    match seen.condition:
        case Stopped(words=words, reason=reason):
            return {**fixed, "state": "ready", "stopped": True, **_trouble(reason, (owns and words) or STOPPED)}
        case Starting():
            starting = True
        case Listening():
            starting = False
    summary = seen.summary
    if summary is None:
        return {**fixed, "state": "ready", "starting": starting, "step": "build" if seen.fresh else None}
    if summary.opens:
        return {**fixed, "state": "ready", "answering": True}
    if summary.failed and not summary.building:
        return {**fixed, "state": "failed", "answering": True, **_trouble("build_failed", NO_PDF % summary.failed)}
    step = "link" if summary.phase == "render" else "build"
    return {**fixed, "state": "ready", "answering": True, "step": step}


def _sync(seen: Seen) -> Json | None:
    """Why the repository's new commits do not come in."""
    summary = seen.summary
    if seen.note is not None:
        again = summary is None or summary.sync == "diverged"
        return {**_trouble(seen.note.reason, seen.note.words), "diverged": again}
    if summary is None or not summary.sync:
        return None
    reason, words = NOT_FOLLOWED.get(summary.sync, HELD_UP)
    return {**_trouble(reason, words), "diverged": summary.sync == "diverged"}


def may_remove(paper: Paper, reader: Reader, pins: int | None) -> bool:
    """Whether reader may take paper off the list: an owner, or who added it while it has no pin. pins is None when
    nobody knows."""
    return reader.owns or (reader.edits and paper.added_by == reader.login and pins == 0)


def may_choose_readers(paper: Paper, reader: Reader) -> bool:
    """Whether reader may say who sees paper: an owner, or the editor who added it."""
    return reader.owns or (reader.edits and paper.added_by == reader.login)


def may_follow(paper: Paper, reader: Reader) -> bool:
    """Whether reader may say what paper follows at GitHub: an editor of one that comes from there, an owner of a folder,
    whose files are then no longer the ones that are shown."""
    match paper.source:
        case GithubSource():
            return reader.edits
        case FolderSource():
            return reader.owns


def known_pins(seen: Seen) -> int | None:
    """How many pins the paper has: none when its server never ran, None when that cannot be told."""
    if seen.summary is not None:
        return seen.summary.pins
    return 0 if seen.fresh else None


def _hangs(standing: Json) -> bool:
    """Whether a new start may help: the server stopped, or takes connections and does not say how the paper is. One that
    is starting, or makes the first PDF, is left alone."""
    quiet = standing["answering"] is False and standing["starting"] is False and standing["step"] is None
    return standing["state"] == "ready" and quiet


def paper_answer(seen: Seen, reader: Reader) -> Json:
    """One line of the list."""
    paper, summary = seen.paper, seen.summary
    standing, ready = _standing(seen, reader.owns), type(paper.standing) is Ready
    url = "/p/%s/" % paper.id
    fetched = type(paper.source) is GithubSource and ready
    return {
        "id": paper.id,
        "url": url,
        "title": paper.title,
        "main": paper.main,
        "build_root": None if paper.serve_args else paper.build_root,
        **_place(paper),
        **standing,
        "updated": None if summary is None else summary.updated,
        "by": None if summary is None else summary.by,
        "review": 0 if summary is None else summary.review.get(reader.login, 0),
        "open": 0 if summary is None else summary.open,
        "cover": None if summary is None or summary.cover is None else url + summary.cover,
        "building": summary is not None and summary.building,
        "stale": summary is not None and summary.opens and bool(summary.failed),
        "sync": _sync(seen),
        "fetching": seen.fetching,
        "seen_by": seen.seen_by,
        "can": {
            "retry": reader.edits and standing["state"] == "failed",
            "restart": reader.edits and _hangs(standing),
            "refetch": reader.edits and fetched,
            "follow": ready and may_follow(paper, reader),
            "remove": may_remove(paper, reader, known_pins(seen)),
            "readers": may_choose_readers(paper, reader),
        },
    }


def papers_answer(every: Sequence[Seen], reader: Reader) -> Json:
    """GET /api/papers."""
    lines = {seen.paper.id: paper_answer(seen, reader) for seen in every}
    rows = [_row(seen, reader) for seen in every]
    return {"papers": [lines[PaperId(wanted)] for wanted in in_order(rows)]}


def _row(seen: Seen, reader: Reader) -> Row:
    """What decides the paper's place."""
    summary = seen.summary
    waits = summary is not None and summary.review.get(reader.login, 0) > 0
    updated = seen.paper.added_at if summary is None or summary.updated is None else Moment(summary.updated)
    return Row(seen.paper.id, waits, updated)
