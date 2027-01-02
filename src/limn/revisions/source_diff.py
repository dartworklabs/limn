"""The source diff of GET /api/revision-diff: a commit against its first parent, the commit a pin's close reference
names, and a range of commits."""

import contextlib
import os
import selectors
import signal
import subprocess
import time
from collections.abc import Sequence
from pathlib import Path

from limn.platform.git import GIT_TIMEOUT, git, git_command, open_git
from limn.revisions.close_ref_service import referenced_commit
from limn.revisions.commit_scope import repo_rel, revision_pin_scope, unscoped
from limn.revisions.context import RevisionContext, ScopeCache
from limn.revisions.git_service import read_git, revision_first_parent
from limn.revisions.history_access_service import in_history
from limn.revisions.history_parse import REVISION_ID_RE, Json
from limn.revisions.paragraph_compare import paragraph_diff, paragraph_range
from limn.revisions.pathspec_service import RevisionDoc
from limn.revisions.range_service import range_ends
from limn.revisions.refusal_values import (
    CommitNotRecent,
    DiffFailed,
    DiffRefusal,
    DiffUnavailable,
    NoHistory,
    PinNotInDoc,
    RangeRefusal,
)
from limn.revisions.scope import REVISION_DIFF_MAX as scope_REVISION_DIFF_MAX, scope_payload
from limn.revisions.window_service import (
    REVISION_HISTORY_MAX,
    ImageWindow,
    WindowCache,
    pictures_unread,
    revision_window,
)

RANGE_FILES_MAX = 2 * 1024 * 1024  # bytes of `git diff --numstat -z` read for a range's file list


def parse_numstat(raw: bytes) -> list[Json]:
    """`git diff --numstat -z -M` output as [{path, old_path?, add, del}] in git's order: old_path only for a rename or
    copy, add and del the changed line counts (None for a binary file). Paths are decoded as UTF-8 with replacement.
    Pure."""
    out: list[Json] = []
    fields = raw.split(b"\0")
    i = 0
    while i < len(fields):
        head = fields[i]
        i += 1
        if not head:
            continue
        add, _, rest = head.partition(b"\t")
        dele, _, path = rest.partition(b"\t")
        row: Json = {}
        if path:
            row["path"] = path.decode("utf-8", errors="replace")
        else:  # a rename: the old and the new path follow as two fields
            old, new = fields[i : i + 2] if i + 1 < len(fields) else (b"", b"")
            i += 2
            row["path"] = new.decode("utf-8", errors="replace")
            row["old_path"] = old.decode("utf-8", errors="replace")
        row["add"] = int(add) if add.isdigit() else None
        row["del"] = int(dele) if dele.isdigit() else None
        out.append(row)
    return out


def _stop_git_group(proc: subprocess.Popen[bytes]) -> None:
    """Stop a streamed Git command and its descendants; an already exited group needs no cleanup."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)


def _read_capped(cmd: list[str], repo: Path) -> tuple[bytes, bool] | DiffFailed | DiffUnavailable:
    """The stdout of `git <cmd>` cut at REVISION_DIFF_MAX bytes and whether it was longer (the process group is stopped
    as soon as it is), within GIT_TIMEOUT seconds. DiffFailed when git exits with an error before the cap,
    DiffUnavailable when it cannot start or runs out of time."""
    cap = scope_REVISION_DIFF_MAX
    chunks: list[bytes] = []
    try:
        with open_git(cmd, repo) as proc:
            assert proc.stdout is not None  # stdout=PIPE
            size = 0
            deadline = time.monotonic() + GIT_TIMEOUT
            try:
                with selectors.DefaultSelector() as sel:
                    sel.register(proc.stdout, selectors.EVENT_READ)
                    while size <= cap:
                        ready = sel.select(max(0, deadline - time.monotonic()))
                        if not ready:
                            raise subprocess.TimeoutExpired(git_command(cmd), GIT_TIMEOUT)
                        part = os.read(proc.stdout.fileno(), min(65536, cap + 1 - size))
                        if not part:
                            break
                        chunks.append(part)
                        size += len(part)
                too_large = size > cap
                if too_large:
                    _stop_git_group(proc)
                proc.wait(timeout=max(0.1, deadline - time.monotonic()))
            except (OSError, subprocess.TimeoutExpired):
                _stop_git_group(proc)
                proc.wait()
                raise
            if proc.returncode != 0 and not too_large:
                return DiffFailed()
    except (OSError, subprocess.TimeoutExpired):
        return DiffUnavailable()
    return b"".join(chunks)[:cap], too_large


def revision_diff(
    D: RevisionDoc,
    commit: str,
    pin: int | None,
    ctx: RevisionContext,
    files: Sequence[Path] | None = None,
    base: str | None = None,
    apart: Sequence[Path] = (),
    image_window: ImageWindow | None = None,
) -> Json | DiffRefusal | RangeRefusal:
    """GET /api/revision-diff: the selected commit's unified diff against its first parent (a merge too, as in the
    comparison PDF; a root commit against nothing) (commit is a whole commit id, checked by the request parser). With pin
    (v0.3), an additive `scope` says which of its hunks belong to that pin (scope_payload); the whole-commit `diff` is
    returned unchanged either way. With base (issue #188, never together with pin - the request parser refuses that),
    the range's answer instead (range_diff). Only a commit of the document's history (in_history) is read; DiffFailed
    also says that git could not tell whether commit is one. files are a figure or Markdown document's history files,
    which scope both the list and the diff (revision_scope); None for a LaTeX document, whose list and diff leave out
    apart (revision_scope). A HWP or Word document's diff is of its paragraphs (paragraph_change), with what
    paragraph_answer adds."""
    if base is not None:
        return range_diff(D, commit, base, files, image_window or ctx.windows, apart, cache=ctx.cache)
    window = revision_window(D, files, image_window or ctx.windows, apart)
    if isinstance(window, NoHistory):
        return window
    repo, paths, rows = window
    # Only read commits of the current document's history. Never exposes arbitrary Git objects or another document's history.
    readable = in_history(repo, paths, rows, commit, image_window or ctx.windows)
    if readable is None:
        return DiffFailed()
    if not readable:
        return CommitNotRecent()
    if D.numbers_paragraphs:
        return paragraph_diff(D, repo, paths, rows, commit, pin, ctx)
    cmd = [
        "-C",
        str(repo),
        "show",
        "--format=",
        "-m",  # a merge is shown against its parents one by one (not as a combined diff, which is usually empty) ...
        "--first-parent",  # ... and only against the first, as the comparison PDF does; no effect on other commits
        "--no-ext-diff",
        "--no-textconv",
        "--no-renames",
        "--unified=3",
        commit,
        "--",
    ] + paths
    read = _read_capped(cmd, repo)
    if not isinstance(read, tuple):
        return read
    out: Json = {"id": commit, "diff": read[0].decode("utf-8", errors="replace"), "truncated": read[1]}
    if pin is not None:
        base = revision_first_parent(repo, commit)
        sc = revision_pin_scope(D, repo, paths, base, commit, pin, rows, ctx) if base else unscoped(D, repo, pin, ctx)
        if isinstance(sc, PinNotInDoc):
            return sc
        out["scope"] = scope_payload(sc)
    return out


def pin_diff(
    D: RevisionDoc,
    pin: int,
    ctx: RevisionContext,
    files: Sequence[Path] | None = None,
    apart: Sequence[Path] = (),
    image_window: ImageWindow | None = None,
) -> Json | DiffRefusal | RangeRefusal:
    """GET /api/revision-diff with pin and no commit: the pin-scoped diff (revision_diff) of the commit the pin's
    close_ref names (referenced_commit) - its id says which. PinNotInDoc for a pin D does not have, CommitNotRecent when
    the reference names no commit of the document's history, DiffFailed when git cannot tell. files, apart and
    image_window are revision_diff's."""
    match revision_window(D, files, image_window or ctx.windows, apart):
        case NoHistory() as missing:
            return missing
        case (repo, paths, rows):
            pass
    projection = ctx.pins(pin, D.key, lambda path: repo_rel(D, repo, path))
    if projection is None:
        return PinNotInDoc()
    commit = referenced_commit(repo, paths, rows, projection.close_ref, image_window or ctx.windows)
    if commit is None:
        return DiffFailed()
    if not commit:
        return DiffFailed() if pictures_unread(image_window) else CommitNotRecent()
    return revision_diff(D, commit, pin, ctx, files, None, apart, image_window)


def range_diff(
    D: RevisionDoc,
    commit: str,
    base: str,
    files: Sequence[Path] | None = None,
    windows: WindowCache | ImageWindow | None = None,
    apart: Sequence[Path] = (),
    *,
    cache: ScopeCache,
) -> Json | DiffRefusal | RangeRefusal:
    """GET /api/revision-diff with base: the cumulative diff of the manuscript from the range's old side to commit
    (range_ends: base, or the merge base for a base on another line), renames paired (-M, ranges only), cut like a
    commit's. The answer adds base (the old side used), merge_base (only when the merge base was used), commits (the
    number of the document's commits in the range), commit_ids (those commits in ancestry order, at most
    REVISION_HISTORY_MAX - what the viewer paints) and files ([{path, old_path?, add, del}], complete even when diff is cut). An
    empty range (base == commit) answers an empty diff, commits 0 and no commit ids or files. files and apart scope
    the range as they scope the history (revision_scope). A HWP or Word document's range is one of its paragraphs
    (paragraph_change), read in one of cache's slots; add and del then count paragraphs."""
    found = range_ends(D, commit, base, files, windows, apart)
    if not isinstance(found, tuple):
        return found
    repo, paths, ends = found
    tail: Json = {"base": ends.old}
    if ends.merge_base is not None:
        tail["merge_base"] = ends.merge_base
    if ends.old == commit:
        return {"id": commit, "diff": "", "truncated": False, **tail, "commits": 0, "commit_ids": [], "files": []}
    if D.numbers_paragraphs:
        found = paragraph_range(repo, paths, ends.old, commit, cache)
    else:
        found = _file_range(repo, paths, ends.old, commit)
    if not isinstance(found, dict):
        return found
    span = "%s..%s" % (ends.old, commit)
    rc, listed, _ = git(["rev-list", "--topo-order", span, "--"] + paths, repo)
    every = listed.split()
    if rc != 0 or not all(map(REVISION_ID_RE.fullmatch, every)):
        return DiffUnavailable()
    ids = every[:REVISION_HISTORY_MAX]
    match windows:
        case WindowCache() | None:
            extra = 0
        case ImageWindow():
            ids, extra = windows.range_ids(repo, span, ids)
            if windows.images.limited:
                tail["images_limited"] = True
    return {"id": commit, **found, **tail, "commits": len(every) + extra, "commit_ids": ids}


def _file_range(repo: Path, paths: Sequence[str], old: str, commit: str) -> Json | DiffFailed | DiffUnavailable:
    """The diff, truncated and files of range_diff's answer as git compares the two commits."""
    cmd = [
        "-C",
        str(repo),
        "diff",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        "-M",
        "--unified=3",
        old,
        commit,
        "--",
        *paths,
    ]
    read = _read_capped(cmd, repo)
    if not isinstance(read, tuple):
        return read
    stat = read_git(
        ["diff", "--numstat", "-z", "-M", "--no-ext-diff", old, commit, "--", *paths],
        repo,
        GIT_TIMEOUT,
        RANGE_FILES_MAX,
    )
    if stat is None:
        return DiffUnavailable()
    return {"diff": read[0].decode("utf-8", errors="replace"), "truncated": read[1], "files": parse_numstat(stat)}
