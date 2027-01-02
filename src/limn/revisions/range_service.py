"""The two sides a range of commits compares (issue #188): which base a request may name, and the merge base in its
place when the base is on another line."""

from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

from limn.platform.git import git
from limn.revisions.history_access_service import is_ancestor, old_side_text, whole_history, window_base
from limn.revisions.history_parse import REVISION_ID_RE, HistoryRow
from limn.revisions.pathspec_service import RevisionDoc
from limn.revisions.refusal_values import (
    BaseAfterHead,
    BaseTooOld,
    CommitNotRecent,
    DiffFailed,
    NoHistory,
    NoMergeBase,
    RangeRefusal,
)
from limn.revisions.window_service import ImageWindow, WindowCache, pictures_unread, revision_window


class RangeEnds(NamedTuple):
    """The two sides a range compares: old, the commit the diff starts from (the requested base, or the merge base when
    base is not an ancestor of the head), merge_base that merge base (None when base itself is used), and head."""

    old: str
    head: str
    merge_base: str | None


def outside_base(repo: Path, paths: Sequence[str], base: str) -> CommitNotRecent | BaseTooOld | DiffFailed:
    """Why base (a whole commit id that window_base refused) cannot be a range's base: BaseTooOld when it is this document's
    commit beyond the window - an ancestor of HEAD that changed the pathspec paths - DiffFailed when git cannot tell, else
    CommitNotRecent. Says only whether the commit is in the document's own history, never what it holds."""
    older = is_ancestor(repo, base, "HEAD")
    if not older:
        return DiffFailed() if older is None else CommitNotRecent()
    rc, out, _ = git(["rev-list", "-1", base, "--"] + list(paths), repo)
    if rc != 0:
        return DiffFailed()
    return BaseTooOld() if out.strip() == base else CommitNotRecent()


def resolve_range(repo: Path, base: str, head: str) -> RangeEnds | BaseAfterHead | NoMergeBase | DiffFailed:
    """The sides a range from base to head compares: base itself when it is head or an ancestor of head; the merge base
    of the two when base is on another line (like a three-dot comparison); BaseAfterHead when base descends from head,
    NoMergeBase when the two share no ancestor, DiffFailed when git cannot tell. Both are whole commit ids the caller has
    checked against the history window. An error beside git's merge base counts as for is_ancestor: the answer stands
    only when both histories can be read to their end, and that the two share none only when these do not."""
    if base == head:
        return RangeEnds(base, head, None)
    older = is_ancestor(repo, base, head)
    if older:
        return RangeEnds(base, head, None)
    newer = None if older is None else is_ancestor(repo, head, base)
    if newer is None:
        return DiffFailed()
    if newer:
        return BaseAfterHead()
    rc, out, said = git(["merge-base", base, head], repo)
    mb = out.strip()
    if said:
        mine, other = whole_history(repo, base), whole_history(repo, head)
        if mine is None or other is None or (not mb and mine & other):
            return DiffFailed()
    if rc == 1 or (rc == 0 and not mb):
        return NoMergeBase()
    if rc != 0 or not REVISION_ID_RE.fullmatch(mb):
        return DiffFailed()
    return RangeEnds(mb, head, mb)


def window_range(
    repo: Path,
    paths: Sequence[str],
    rows: Sequence[HistoryRow],
    commit: str,
    base: str,
    windows: WindowCache | ImageWindow | None,
) -> RangeEnds | CommitNotRecent | DiffFailed | RangeRefusal:
    """The resolved ends of the range base..commit, commit being one of the window rows: base must be one of them or the
    first parent of one (window_base; otherwise outside_base says why, and DiffFailed stands for a commit that may be a
    picture change git could not read); then resolve_range. A merge base is the old side only when its text is in the
    document's history (old_side_text), else CommitNotRecent."""
    if not window_base(rows, base):
        outside = outside_base(repo, paths, base)
        return DiffFailed() if outside == CommitNotRecent() and pictures_unread(windows) else outside
    match resolve_range(repo, base, commit):
        case RangeEnds(merge_base=str() as chosen) as ends:
            found = old_side_text(repo, paths, rows, chosen, windows)
            if found is None:
                return DiffFailed()
            return ends if found else CommitNotRecent()
        case (RangeEnds() | BaseAfterHead() | NoMergeBase() | DiffFailed()) as answer:
            return answer


def range_ends(
    D: RevisionDoc,
    commit: str,
    base: str,
    files: Sequence[Path] | None = None,
    windows: WindowCache | ImageWindow | None = None,
    apart: Sequence[Path] = (),
) -> tuple[Path, list[str], RangeEnds] | NoHistory | CommitNotRecent | DiffFailed | RangeRefusal:
    """The repository, pathspec and resolved ends of document D's range base..commit: commit must be in the history
    window (revision_window of files and apart); base and the old side are window_range's."""
    window = revision_window(D, files, windows, apart)
    if isinstance(window, NoHistory):
        return window
    repo, paths, rows = window
    if commit not in {row["id"] for row in rows}:
        return DiffFailed() if pictures_unread(windows) else CommitNotRecent()
    ends = window_range(repo, paths, rows, commit, base, windows)
    return ends if not isinstance(ends, RangeEnds) else (repo, paths, ends)
