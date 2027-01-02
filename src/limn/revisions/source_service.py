"""Both sides of a browser-drawn document for the rendered compare (GET /api/revision-source), numbered as the viewer
numbers lines, and the pictures they show (GET /api/revision-asset)."""

from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

from limn.platform.text import split_lines, split_lines_with_ends
from limn.revisions.git_service import read_git, revision_first_parent
from limn.revisions.history_access_service import in_history
from limn.revisions.history_parse import Json
from limn.revisions.image_service import ImageRead, MissingImage
from limn.revisions.paragraph_service import unread_json
from limn.revisions.pathspec_service import RevisionDoc, literal_path
from limn.revisions.range_service import range_ends
from limn.revisions.refusal_values import (
    BaseAfterHead,
    BaseTooOld,
    CommitNotRecent,
    DiffFailed,
    EmptyRange,
    NoHistory,
    NoMergeBase,
    RangeRefusal,
)
from limn.revisions.side_service import REVISION_SOURCE_MAX, FileAt, FileTooLarge, NotAFile, NotRead, NotThere, file_at
from limn.revisions.window_service import ImageWindow, WindowCache, revision_window
from limn.runtime.documents import Doc


def _side_text(repo: Path, sha: str, rel: str) -> str | Json | None:
    """The document's file rel (repository-relative) as it is at commit sha, as UTF-8 text; None when the file is not in that commit.
    A side that cannot be drawn is {reason, ...} instead of lines, named as the API names its refusals: source_too_large (with bytes and limit, never read past
    the size git reports), source_not_utf8, not_a_file (a symlink or a submodule at that path), source_unreadable (git
    could not read it - in a partial clone, a blob that is not here; HTTP reads never fetch it, limn.platform.git).

    Read by file_at within REVISION_SOURCE_MAX bytes. sha is a whole commit id the caller checked against the history window."""
    match file_at(read_git, repo, sha, rel, REVISION_SOURCE_MAX):
        case NotThere():
            return None
        case NotAFile() | NotRead() | FileTooLarge() as why:
            return {**unread_json(why)}
        case FileAt(_, _, raw):
            try:
                return raw.decode("utf-8")
            except UnicodeDecodeError:
                return {"reason": "source_not_utf8"}


def _side_lines(repo: Path, sha: str, rel: str, windows: WindowCache | ImageWindow | None) -> Json | None:
    """Number a Git side like the current document and optionally describe its own references."""
    result = _side_text(repo, sha, rel)
    match result:
        case dict() | None:
            return result
        case str() as text:
            starts = git_line_starts(text)
            side: Json = {"lines": split_lines(text), **({"git_line_starts": starts} if starts else {})}
            match windows:
                case WindowCache() | None:
                    pass
                case ImageWindow():
                    side.update(windows.images.metadata(repo, sha, text))
            return side


def git_line_starts(text: str) -> list[list[int]]:
    """Where git's lines of text (counted on "\\n" alone, as a hunk header counts them) start among its screen lines (the
    lines split_lines() gives, as every side and GET /api/source number them): the pairs [git line, screen line], 1-based,
    at which the difference between the two numbers changes - from git line g0 on, git line g starts on screen line
    s0 + (g - g0) - the first always [1, 1]. [] when the two agree on every line (no lone CR, the one line end git does
    not split on). A git line ends on the screen line before the next git line starts; so the last git line
    ends too, the line after it - git's line count + 1 - starts after the last screen line (screen line count + 1), which
    is a pair of its own when the last git line holds more than one screen line, with a final newline or without. Pure."""
    pairs: list[list[int]] = []
    git_line, starts_git_line, screen = 1, True, 0
    for screen, piece in enumerate(split_lines_with_ends(text), 1):
        if starts_git_line and (not pairs or screen - git_line != pairs[-1][1] - pairs[-1][0]):
            pairs.append([git_line, screen])
        starts_git_line = piece.endswith("\n")  # LF or CRLF: git's line ends here too
        git_line += starts_git_line
    end_git = git_line if starts_git_line else git_line + 1  # the line after the last, as if one more line followed
    if pairs and screen + 1 - end_git != pairs[-1][1] - pairs[-1][0]:
        pairs.append([end_git, screen + 1])
    return pairs if len(pairs) > 1 else []


class SourcePair(NamedTuple):
    """The registered source path and the two authorized commits, after range resolution."""

    repo: Path
    rel: str
    old: str | None
    tail: Json


def _source_pair(
    D: RevisionDoc, commit: str, base: str | None, files: Sequence[Path], windows: WindowCache | ImageWindow | None
) -> SourcePair | NoHistory | CommitNotRecent | DiffFailed | RangeRefusal:
    """Authorize both source and asset reads with exactly the same document, window and merge-base rules."""
    if base is not None:
        found = range_ends(D, commit, base, files, windows)
        if not isinstance(found, tuple):
            return found
        repo, paths, ends = found
        old: str | None = ends.old
        tail: Json = {"merge_base": ends.merge_base} if ends.merge_base is not None else {}
    else:
        window = revision_window(D, files, windows)
        if isinstance(window, NoHistory):
            return window
        repo, paths, rows = window
        readable = in_history(repo, paths, rows, commit, windows)
        if readable is None:
            return DiffFailed()
        if not readable:
            return CommitNotRecent()
        parent = revision_first_parent(repo, commit)
        if parent is None:
            return DiffFailed()
        old, tail = parent or None, {}
    # Both sides are read at the very path the history window lists the commits of: the document's file as it was
    # registered (_files_scope, registered_file), one literal pathspec. Nothing is resolved again here, so a folder that
    # is now a symlink - to a dot-named folder, another folder or another repository - never names another file.
    rel = literal_path(paths)
    if rel is None:
        return NoHistory()
    return SourcePair(repo, rel, old, tail)


def revision_asset(
    doc: Doc, commit: str, base: str | None, files: Sequence[Path], windows: ImageWindow, side: str, ref: int
) -> ImageRead | NoHistory | CommitNotRecent | DiffFailed | RangeRefusal:
    """Re-establish the selected side and ordinal before reading any historical picture bytes. DiffFailed when git could
    not read that side or the picture."""
    pair = _source_pair(doc, commit, base, files, windows)
    match pair:
        case (
            NoHistory()
            | CommitNotRecent()
            | DiffFailed()
            | BaseAfterHead()
            | NoMergeBase()
            | EmptyRange()
            | BaseTooOld()
        ):
            return pair
        case SourcePair(repo, rel, old, _):
            sha = old if side == "old" else commit
            if sha is None:
                return MissingImage()
            match _side_text(repo, sha, rel):
                case str() as text:
                    return windows.images.asset(repo, sha, text, ref)
                case {"reason": "source_unreadable"}:
                    return DiffFailed()
                case dict() | None:
                    return MissingImage()


def revision_sources(
    D: RevisionDoc,
    commit: str,
    base: str | None,
    files: Sequence[Path],
    windows: WindowCache | ImageWindow | None = None,
) -> Json | NoHistory | CommitNotRecent | DiffFailed | RangeRefusal:
    """GET /api/revision-source: a browser-drawn document's own file (files: its one history file) on the two sides the
    source diff compares - the commit's first parent (no side for a root commit) and the commit, or with base the range's
    old side (range_ends: base, or the merge base of a base on another line) and the commit - each side as _side_lines
    gives it ({lines, git_line_starts?}). The viewer draws both and marks the blocks that changed (docs/superpowers/specs/2026-11-05-markdown-rendered-
    compare.md). Only a commit of the document's history (in_history) is read, and base under the range's rules, so no other
    object of the repository is named. Answers {id, base, merge_base?, path, old, new}: base the old side's SHA-1 (None
    for a root commit), path the file's repository-relative path as it was registered (the history window's own),
    old/new the sides (None: the file is not there - added or deleted by the commit, or a folder on its path is a
    symlink in that commit). An empty range (base == commit) has the same side twice. Reads only."""
    pair = _source_pair(D, commit, base, files, windows)
    match pair:
        case (
            NoHistory()
            | CommitNotRecent()
            | DiffFailed()
            | BaseAfterHead()
            | NoMergeBase()
            | EmptyRange()
            | BaseTooOld()
        ):
            return pair
        case SourcePair(repo, rel, old, tail):
            return {
                "id": commit,
                "base": old,
                **tail,
                "path": rel,
                "old": None if old is None else _side_lines(repo, old, rel, windows),
                "new": _side_lines(repo, commit, rel, windows),
            }
