"""How a pin sees a commit: reads the commit's files from git within the scope limits and decides with
limn.revisions.scope which of its blocks are the pin's."""

import json
import time
from collections.abc import Sequence
from pathlib import Path

from limn.revisions.close_ref_service import referenced_commit
from limn.revisions.context import SCOPE_SECONDS_MAX, RevisionContext
from limn.revisions.git_service import git_exec
from limn.revisions.history_parse import HistoryRow
from limn.revisions.needs import PinChange, PinProjection
from limn.revisions.pathspec_service import RevisionDoc, registered_file
from limn.revisions.refusal_values import PinNotInDoc, StepFailed
from limn.revisions.scope import (
    REVISION_DIFF_MAX as scope_REVISION_DIFF_MAX,
    Block as scope_Block,
    FileChange,
    PinScope,
    RepoRange,
    git_lines,
    parse_raw_entries,
    parse_u0_blocks,
    pin_scope,
)

SCOPE_FILES_MAX = 60  # a commit touching more manuscript files than this stays a whole-commit view
SCOPE_BYTES_MAX = 16 * 1024 * 1024  # both sides of every changed file together


def unscoped(D: RevisionDoc, repo: Path, pin: int, ctx: RevisionContext) -> PinScope | PinNotInDoc:
    """The scope of a pin of document D in a commit whose files cannot be told apart for it: the whole commit."""
    projection = ctx.pins(pin, D.key, lambda path: repo_rel(D, repo, path))
    return PinNotInDoc() if projection is None else PinScope(projection.id, "commit", "none", 0, 0)


def matching_pin_changes(pin: PinProjection, head: str, named: str | None) -> Sequence[PinChange]:
    """The pin's recorded changes that count on commit head: all of them when head is the commit its close_ref names
    (named: referenced_commit), else none - on any other commit the pin's own range decides. Pure."""
    return pin.changes if named == head else ()


def _blob(repo: Path, oid: str, budget: list[int]) -> bytes | None:
    """The bytes of one git blob, charged against budget[0] (bytes left for the whole commit, updated in place). None
    when git fails, times out, or the budget runs out - revision_changes() then shows the whole commit."""
    ran = git_exec(["cat-file", "blob", oid], repo, 15, budget[0] + 4096)
    if isinstance(ran, StepFailed) or ran[0] != 0:
        return None
    data = ran[1]
    budget[0] -= len(data)
    if budget[0] < 0:
        return None
    return data


def revision_changes(repo: Path, base: str, head: str, paths: Sequence[str]) -> list[FileChange] | None:
    """The commit's manuscript files as FileChange values (renames detected), or None when they cannot be read or are
    over the scoping limits - the caller then shows the whole commit, exactly as before 0.3. git runs without a
    shell; only whole commit ids from revision_history() and git's own object ids reach its arguments."""
    try:
        ran = git_exec(
            ["diff", "--raw", "-z", "-M", "--no-abbrev", "--no-ext-diff", base, head, "--"] + list(paths),
            repo,
            30,
            2 * 1024 * 1024,
        )
        if isinstance(ran, StepFailed) or ran[0] != 0:
            return None
        entries = parse_raw_entries(ran[1])
        if len(entries) > SCOPE_FILES_MAX:
            return None
        budget = [SCOPE_BYTES_MAX]
        files: list[FileChange] = []
        deadline = time.monotonic() + SCOPE_SECONDS_MAX
        for old_path, new_path, old_oid, new_oid, modes, text in entries:
            if time.monotonic() > deadline:
                return None
            if not text:  # symlink or submodule: never lines (the whole-commit snapshot refuses it)
                files.append(FileChange(old_path, new_path, (), (), (), False, modes))
                continue
            old = _blob(repo, old_oid, budget) if old_path is not None and old_oid.strip("0") else b""
            if old is None:
                return None
            new = _blob(repo, new_oid, budget) if new_path is not None and new_oid.strip("0") else b""
            if new is None:
                return None
            if b"\0" in old[:8000] or b"\0" in new[:8000]:
                files.append(FileChange(old_path, new_path, (), (), (), True, modes))
                continue
            if old == new:
                blocks: list[scope_Block] = []
            elif old_path is None or new_path is None:
                blocks = [scope_Block(0, len(git_lines(old)), 0, len(git_lines(new)))]
            else:
                # --inter-hunk-context=0: a diff.interHunkContext setting must not merge two pins' blocks into one
                ran = git_exec(
                    [
                        "diff",
                        "-U0",
                        "--inter-hunk-context=0",
                        "--no-color",
                        "--no-ext-diff",
                        "--no-textconv",
                        old_oid,
                        new_oid,
                    ],
                    repo,
                    30,
                    4 * scope_REVISION_DIFF_MAX + len(old) + len(new),
                )
                if isinstance(ran, StepFailed) or ran[0] != 0:
                    return None
                blocks = parse_u0_blocks(ran[1])
            files.append(FileChange(old_path, new_path, git_lines(old), git_lines(new), tuple(blocks), False, modes))
        return files
    except (ValueError, UnicodeError):
        return None


def repo_rel(D: RevisionDoc, repo: Path, path: Path) -> str | None:
    """path - a pin's file or a recorded change of document D, as the pin owner places it in the run's registered
    coordinates (limn.pins.location.lookup.recorded_place) - relative to the repository root repo (registered_repo) in
    POSIX form, by registered_file: lexical, so a folder replaced by a symlink after startup does not move a pin to
    another file. None when it is not one of D's files (outside its folder, under a dot-named part) or outside repo."""
    named = registered_file(D, path)
    if named is None:
        return None
    try:
        return named.relative_to(repo).as_posix()
    except ValueError:
        return None


def _scope_facts(pin: PinProjection, changes: Sequence[RepoRange]) -> str:
    """The pin facts one scope decision is cached under (ScopeCache), as one string: every projected fact, with changes
    - the ranges that count on the commit asked about - in place of the pin's recorded ones. Two pins get the same
    string only when all of these facts are equal. Each fact is read by name, so the key does not depend on how the
    injected value prints."""
    anchor = pin.anchor
    return json.dumps(
        [
            pin.id,
            pin.relative_path,
            pin.lo,
            pin.hi,
            pin.stale,
            None if anchor is None else [anchor.head, anchor.tail, anchor.head_off, anchor.tail_off],
            changes,
            pin.close_ref,
        ]
    )


def revision_pin_scope(
    D: RevisionDoc,
    repo: Path,
    paths: Sequence[str],
    base: str,
    head: str,
    pid: int,
    rows: Sequence[HistoryRow],
    ctx: RevisionContext,
    read: list[FileChange] | None = None,
) -> PinScope | PinNotInDoc:
    """How pin pid of document D sees commit head (compared with its first parent base).
    rows are the document's history window (revision_window); recorded changes count only on the commit the pin's
    close_ref names (referenced_commit). Their paths are placed by the pin-owned read view with the same rule as the pin's own file
    (issue #24) - so a moved or cloned checkout keeps the agent's lines - in the run's registered coordinates, and named
    in the repository lexically (repo_rel), so a folder replaced by a symlink after startup changes neither the pin's
    file nor its recorded ranges; a path the rule cannot place is dropped and the pin's hunks are inferred as before.
    While git cannot tell which commit the close_ref names, the recorded ranges may be of this one: the pin's own range
    would be a guess, so the answer is mode "commit" then, not stored.
    Unless the same pin facts were decided for this commit and path range before (ctx.cache), reads the commit's files
    within one of the cache's slots and decides with revisions.scope.pin_scope(); an unreadable commit is mode "commit"
    and not stored. read are the commit's files when the caller has them already (a HWP or Word document's paragraphs)."""
    projected = ctx.pins(pid, D.key, lambda path: repo_rel(D, repo, path))
    if projected is None:
        return PinNotInDoc()
    named = referenced_commit(repo, paths, rows, projected.close_ref, ctx.windows) if projected.changes else ""
    if named is None:
        return pin_scope(None, projected, ())
    changes = [RepoRange(change.file, change.lo, change.hi) for change in matching_pin_changes(projected, head, named)]
    # The path range is part of the question: a LaTeX document's range leaves out another document's main file only while
    # its build on screen does not read it (BuildQueries.history_apart), so the same commit can read other files later.
    key = (str(repo), base, head, json.dumps(list(paths)), _scope_facts(projected, changes))
    hit = ctx.cache.get(key)
    if hit is not None:
        return hit
    files = read
    if files is None:
        with ctx.cache.slot() as got:
            files = revision_changes(repo, base, head, paths) if got else None
    out = pin_scope(files, projected, [c for c in changes if c.path])
    if files is not None:
        ctx.cache.put(key, out)
    return out
