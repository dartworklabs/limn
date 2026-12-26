"""Which comparison PDF a request asks for: the checks before one is built or read, its two sides, a pin's blocks, and
the engine the manuscript asks for."""

from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import Any

from limn.platform.files import NO_STATE_NAMES, StateNames
from limn.platform.git import git
from limn.revisions.commit_scope import revision_pin_scope
from limn.revisions.comparison import RevisionSpec, comparison_key
from limn.revisions.context import RevisionContext
from limn.revisions.engine_service import AskedEngine, EngineName, engine_of_commit, no_engine_asked
from limn.revisions.git_service import read_git
from limn.revisions.history_access_service import folder_in_history, in_history, old_side_text
from limn.revisions.history_parse import REVISION_ID_RE, Json
from limn.revisions.pathspec_service import RevisionDoc, state_folders
from limn.revisions.range_service import RangeEnds, window_range
from limn.revisions.refusal_values import (
    CommitNotRecent,
    DiffFailed,
    EmptyRange,
    HistoryUnread,
    NoHistory,
    NoParent,
    NotInRepo,
    PinNotInDoc,
    RangeRefusal,
    SpecRefusal,
)
from limn.revisions.scope import ScopeItem, scope_meta
from limn.revisions.side_service import NotRead
from limn.revisions.window_service import WindowCache, revision_window


def revision_spec(
    D: RevisionDoc,
    commit: str,
    pin: int | None,
    ctx: RevisionContext,
    base: str | None = None,
    apart: Sequence[Path] = (),
) -> RevisionSpec | SpecRefusal | RangeRefusal:
    """What to compare. With pin (v0.3) the new side is old + only that pin's blocks - unless the pin owns the whole
    commit or none of it, in which case the spec (and its cache entry) is the whole-commit one. The cache identity of a
    scoped comparison is (commit, block set) - two pins with the same blocks share one PDF. With base (issue #188, never
    with pin) the old side is the range's (range_spec). Refused for a commit not in the document's history (in_history;
    a range's must be in the window itself; a malformed one was refused by the request parser), a merge outside the
    window or a range's merge base whose folder holds text the history does not (folder_in_history), a build root outside the repository, a first
    commit, and a pin D does not have. A document not built from LaTeX source has no comparison PDF - a figure
    document's changes are its pages overlaid in the viewer, a HWP or Word document's its paragraphs - and is refused as a document without history is
    (CommitNotRecent), before any git call. The window is the document's history as GET /api/revisions lists it: without
    the files that are another LaTeX document's alone (apart: RevisionContext.history_apart of the document).
    DiffFailed when git cannot list the history, or tell whether a merge outside the window is the document's or what a
    commit's parent is: a read that failed says nothing about the commit, and the next request asks again."""
    if not D.builds_from_source or D.numbers_paragraphs:
        return CommitNotRecent()
    match revision_window(D, None, ctx.windows, apart):
        case HistoryUnread():
            return DiffFailed()  # whether the commit is the document's is not known
        case NoHistory():
            return CommitNotRecent()
        case (repo, listing, rows):
            paths = tuple(listing)
    listed = any(row["id"] == commit for row in rows)
    if not listed:
        readable = False if base is not None else in_history(repo, paths, rows, commit, ctx.windows)
        if readable is None:
            return DiffFailed()
        if not readable:
            return CommitNotRecent()
    try:
        source = D.registered_src.relative_to(repo).as_posix()
        main = D.registered_main.relative_to(D.registered_src)
        tree_source = D.registered_src.relative_to(D.registered_manuscript).as_posix()
    except ValueError:
        return NotInRepo()
    left_out = state_folders(D, repo)
    if not listed:
        folder = folder_in_history(repo, source, rows, commit, ctx.windows, left_out)
        if folder is None:
            return DiffFailed()
        if not folder:
            return CommitNotRecent()
    if base is not None:
        return range_spec(
            repo, source, main, paths, rows, commit, base, tree_source, left_out, ctx.windows, ctx.asked_engine
        )
    rc, out, _ = git(["rev-list", "--parents", "-n", "1", commit], repo)
    parents = out.strip().split()
    if rc != 0:
        return DiffFailed()
    if len(parents) < 2 or not REVISION_ID_RE.fullmatch(parents[1]):
        return NoParent()
    base = parents[1]
    blocks: tuple[ScopeItem, ...] = ()
    meta = None
    extra: list[Any] = []
    if pin is not None:
        sc = revision_pin_scope(D, repo, paths, base, commit, pin, rows, ctx)
        if isinstance(sc, PinNotInDoc):
            return sc
        meta = scope_meta(sc)
        if sc.mode == "pin":
            blocks = sc.blocks  # keyed by the block set, not the pin: pins on the same fix share it
            extra = ["blocks", [list(b) for b in blocks]]
    # A pin's new side is the old one with the pin's blocks in it, so it has the old side's preamble.
    asked = asked_engine(repo, source, main, base if blocks else commit, rows, ctx.asked_engine, ctx.windows)
    key = comparison_key(repo, source, main, base, commit, extra, left_out, asked)
    return RevisionSpec(
        repo,
        source,
        main,
        base,
        commit,
        key,
        paths,
        blocks,
        pin,
        meta,
        tree_source=tree_source,
        left_out=left_out,
        asked_engine=asked,
    )


def asked_engine(
    repo: Path,
    source: str,
    main: Path,
    sha: str,
    rows: Sequence[Json],
    asked: AskedEngine,
    windows: WindowCache | None,
) -> EngineName | None:
    """The engine the manuscript of commit sha asks for (limn.revisions.engine_service.engine_of_commit), kept with the
    history window rows, as a status poll asks every second. None when it does not say or git cannot tell."""
    path = PurePosixPath(source, main.as_posix())

    def read(_head: str) -> str | None:
        """The answer as text for the cache, "" for none; None when git failed."""
        match engine_of_commit(read_git, repo, sha, path, asked):
            case NotRead():
                return None
            case None:
                return ""
            case str() as found:
                return found

    known = windows.answer(rows, ("engine", path.as_posix(), sha), read) if windows is not None else read("HEAD")
    names: tuple[EngineName, ...] = ("pdflatex", "xelatex", "lualatex")
    return next((name for name in names if name == known), None)


def range_spec(
    repo: Path,
    source: str,
    main: Path,
    paths: tuple[str, ...],
    rows: Sequence[Json],
    commit: str,
    base: str,
    tree_source: str = ".",
    left_out: StateNames = NO_STATE_NAMES,
    windows: WindowCache | None = None,
    engine_asked: AskedEngine = no_engine_asked,
) -> RevisionSpec | CommitNotRecent | DiffFailed | RangeRefusal:
    """The comparison of the range base..commit (issue #188), its ends being the source diff's (window_range). A merge
    base that no request may name is refused, too, when its folder holds text the history does not (folder_in_history):
    the PDF is built from all of it. An empty range is EmptyRange - nothing to build. A range whose old side is commit's first
    parent is the single commit's comparison (same key, not ranged); any other is ranged, cached apart. tree_source is
    the build root relative to the manuscript root and left_out the state folder's names (RevisionSpec)."""
    ends = window_range(repo, paths, rows, commit, base, windows)
    if not isinstance(ends, RangeEnds):
        return ends
    chosen = ends.merge_base
    if chosen is not None and old_side_text(repo, paths, rows, chosen, windows) != chosen:
        folder = folder_in_history(repo, source, rows, chosen, windows, left_out, alone=True)
        if folder is None:
            return DiffFailed()
        if not folder:
            return CommitNotRecent()
    if ends.old == commit:
        return EmptyRange()
    first: list[str] = next((row["parents"][:1] for row in rows if row["id"] == commit), [])
    asked = asked_engine(repo, source, main, commit, rows, engine_asked, windows)
    key = comparison_key(repo, source, main, ends.old, commit, left_out=left_out, asked=asked)
    return RevisionSpec(
        repo,
        source,
        main,
        ends.old,
        commit,
        key,
        paths,
        merge_base=ends.merge_base,
        ranged=first != [ends.old],
        tree_source=tree_source,
        left_out=left_out,
        asked_engine=asked,
    )
