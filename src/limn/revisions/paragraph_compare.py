"""The changes of a HWP or Word document: its two versions compared by their paragraphs, as the source diff's answers
have them."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypeAlias

from limn.platform.line_diff import changed_stretches
from limn.platform.paragraph_parts import Unreadable
from limn.revisions.commit_scope import revision_pin_scope, unscoped
from limn.revisions.context import RevisionContext, ScopeCache
from limn.revisions.git_service import commit_parents, read_git
from limn.revisions.history_parse import HistoryRow, Json
from limn.revisions.paragraph_service import ParagraphsAt, Unread, paragraphs_at, unread_json
from limn.revisions.pathspec_service import RevisionDoc, literal_path
from limn.revisions.refusal_values import DiffUnavailable, NoHistory, PinNotInDoc
from limn.revisions.scope import (
    REVISION_DIFF_MAX as scope_REVISION_DIFF_MAX,
    Block as scope_Block,
    FileChange,
    PinScope,
    scope_payload,
    scoped_patch,
)
from limn.revisions.side_service import FileTooLarge, NotAFile, NotRead, NotThere


@dataclass(frozen=True)
class Compared:
    """A document's two versions as one FileChange whose lines are its paragraphs. It has no blocks when both sides hold
    the same content, and one side has no path when the document is not there."""

    file: FileChange


@dataclass(frozen=True)
class OnlyFormat:
    """The two contents differ and their paragraphs do not: the change is in the formatting, the pictures, the shape of a
    table or whatever else the paragraphs do not hold. file has no blocks."""

    file: FileChange


@dataclass(frozen=True)
class SidesUnread:
    """The paragraphs of at least one side cannot be read, so nothing is compared. None for a side that can."""

    old: Unread | None
    new: Unread | None


ParagraphChange: TypeAlias = Compared | OnlyFormat | SidesUnread


def paragraph_change(repo: Path, rel: str, old: str | None, new: str) -> ParagraphChange:
    """What happened to the HWP or Word document rel (repository-relative) between the commits old (None: before the
    first commit) and new. Git holds a binary file, so both contents are read from it and compared by their paragraphs."""
    before = NotThere() if old is None else paragraphs_at(read_git, repo, old, rel)
    after = paragraphs_at(read_git, repo, new, rel)
    match before:
        case ParagraphsAt() | NotThere():
            match after:
                case ParagraphsAt() | NotThere():
                    return _compared(rel, before, after)
                case NotAFile() | NotRead() | FileTooLarge() | Unreadable() as why:
                    return SidesUnread(None, why)
        case NotAFile() | NotRead() | FileTooLarge() | Unreadable() as why:
            match after:
                case ParagraphsAt() | NotThere():
                    return SidesUnread(why, None)
                case NotAFile() | NotRead() | FileTooLarge() | Unreadable() as also:
                    return SidesUnread(why, also)


def _compared(rel: str, before: ParagraphsAt | NotThere, after: ParagraphsAt | NotThere) -> Compared | OnlyFormat:
    """The two versions of the document rel compared. Pure."""
    old_path, old_mode, old_oid, old = _place(rel, before)
    new_path, new_mode, new_oid, new = _place(rel, after)
    blocks = tuple(scope_Block(*stretch) for stretch in changed_stretches(old, new))
    file = FileChange(old_path, new_path, old, new, blocks, False, (old_mode, new_mode))
    return OnlyFormat(file) if old_oid and new_oid and old_oid != new_oid and not blocks else Compared(file)


def _place(rel: str, side: ParagraphsAt | NotThere) -> tuple[str | None, str, str, tuple[bytes, ...]]:
    """(path, mode, content id, lines) of one side as FileChange has them for a file that is there or is not. Pure."""
    match side:
        case ParagraphsAt(mode, oid, lines):
            return rel, mode, oid, lines
        case NotThere():
            return None, "", "", ()


def paragraph_answer(change: ParagraphChange) -> Json:
    """The diff and truncated of GET /api/revision-diff for a HWP or Word document: a patch in git's own form whose line N
    is paragraph N, cut like any other. When there is none to show, one more field says why: format_only (true) when the
    paragraphs are the same and the document is not, or unread ({old?, new?}, each {reason, ...}) naming the sides whose
    paragraphs could not be read. Pure."""
    match change:
        case OnlyFormat():
            return {"diff": "", "truncated": False, "format_only": True}
        case SidesUnread(old, new):
            unread = {side: unread_json(why) for side, why in (("old", old), ("new", new)) if why is not None}
            return {"diff": "", "truncated": False, "unread": unread}
        case Compared(file):
            blocks = {(0, index) for index in range(len(file.blocks))}
            differs = blocks or file.old_path != file.new_path or file.modes[0] != file.modes[1]
            patch = scoped_patch([file], blocks, bool(blocks))[0].encode() if differs else b""
            cut = patch[:scope_REVISION_DIFF_MAX].decode("utf-8", errors="ignore")
            return {"diff": cut, "truncated": len(patch) > scope_REVISION_DIFF_MAX}


def _read_paragraph_change(
    repo: Path, paths: Sequence[str], old: str | None, new: str, cache: ScopeCache
) -> ParagraphChange | NoHistory | DiffUnavailable:
    """paragraph_change for the one document the history pathspec paths names, within one of cache's slots: a document may
    be large, and both versions are in memory at once. DiffUnavailable when no slot came free in time."""
    rel = literal_path(paths)
    if rel is None:
        return NoHistory()
    with cache.slot() as got:
        return paragraph_change(repo, rel, old, new) if got else DiffUnavailable()


def paragraph_diff(
    D: RevisionDoc,
    repo: Path,
    paths: Sequence[str],
    rows: Sequence[HistoryRow],
    commit: str,
    pin: int | None,
    ctx: RevisionContext,
) -> Json | NoHistory | DiffUnavailable | PinNotInDoc:
    """revision_diff for a HWP or Word document: commit, already checked against its history, against its first parent."""
    parents = commit_parents(repo, commit)
    if parents is None:
        return DiffUnavailable()
    base = parents[0] if parents else None
    match _read_paragraph_change(repo, paths, base, commit, ctx.cache):
        case NoHistory() | DiffUnavailable() as refused:
            return refused
        case Compared() | OnlyFormat() | SidesUnread() as change:
            out: Json = {"id": commit, **paragraph_answer(change)}
    if pin is None:
        return out
    match change:
        case Compared(file) | OnlyFormat(file) if base is not None:
            scope = revision_pin_scope(D, repo, paths, base, commit, pin, rows, ctx, [file])
        case Compared() | OnlyFormat() | SidesUnread():
            scope = unscoped(D, repo, pin, ctx)
    match scope:
        case PinNotInDoc():
            return scope
        case PinScope():
            return {**out, "scope": scope_payload(scope)}


def paragraph_range(
    repo: Path, paths: Sequence[str], old: str, commit: str, cache: ScopeCache
) -> Json | NoHistory | DiffUnavailable:
    """The diff, truncated and files of range_diff's answer for a HWP or Word document, with what paragraph_answer adds.
    The one row of files counts the paragraphs taken out and put in, or has null for both when a side cannot be read;
    there is no row when the document is the same on both sides."""
    match _read_paragraph_change(repo, paths, old, commit, cache):
        case NoHistory() | DiffUnavailable() as refused:
            return refused
        case SidesUnread() as change:
            files: list[Json] = [{"path": literal_path(paths), "add": None, "del": None}]
        case OnlyFormat(file) as change:
            files = [{"path": file.new_path, "add": 0, "del": 0}]
        case Compared(file) as change:
            row: Json = {
                "path": file.new_path or file.old_path,
                "add": sum(block.new_n for block in file.blocks),
                "del": sum(block.old_n for block in file.blocks),
            }
            same = file.old_path == file.new_path and not file.blocks and file.modes[0] == file.modes[1]
            files = [] if same else [row]
    return {**paragraph_answer(change), "files": files}
