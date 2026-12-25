"""One translation pair's lag list computed from git (spec §6 어디서 언제 계산하나): the maintenance run's work, outside the
pin lock - never a GET's.

A computation reads the repository that holds the manuscript, which translation files HEAD holds and which files git
tracks, blames each translation file once, takes HEAD's history order, asks lag_rules which base commits the source is
measured from, takes how the source files changed from each to HEAD, diffs them from HEAD to the working tree, puts
the two together (lag_rules.compose) and reads the base commits' names and times; then lag_rules decides the rows.
git ends a line at LF alone while the blocks are numbered by split_lines, which a lone CR ends too: what git says of a
file whose lines the two count otherwise (ReadDoc.git_lines) is put in the blocks' lines before the rows are decided.
What HEAD's commits say - the history order, a base's diff to HEAD - is kept for the HEAD it was read at (KeptHistory),
so editing the working tree costs one diff of the source; the base diffs a new HEAD needs run DIFF_WORKERS at a time.
One Budget bounds all of it. More than BASES_MAX base commits, or any git failure, gives no rows at all - never a list
that saw only part of the history.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from limn.pins.pairing import git_queries
from limn.pins.pairing.git_queries import BASES_MAX, Budget, Repository
from limn.pins.pairing.lag_rules import bases_wanted, compose, in_own_lines, lag_rows
from limn.pins.pairing.model import (
    Alignment,
    Base,
    Changed,
    CommitId,
    FileRel,
    LagError,
    LagFacts,
    LagRow,
    LineNo,
    Rank,
    SourceLine,
    Worktree,
)


@dataclass(frozen=True)
class LagComputed:
    """What one computation found: the repository it read (None when there is none to read), and the rows or why
    there are none."""

    repo: Repository | None
    outcome: tuple[LagRow, ...] | LagError


DIFF_WORKERS = 4  # base diffs one computation runs at a time


@dataclass
class _AtHead:
    """What one repository's committed history said at one HEAD: its order, and the source files' diff from each base
    commit asked to HEAD, by the files diffed."""

    head: CommitId | None
    rank: Mapping[CommitId, Rank] | None = None
    diffs: dict[tuple[tuple[FileRel, ...], CommitId], Changed] = field(default_factory=dict)


class KeptHistory:
    """What git said about each repository's committed history, kept for the HEAD commit it was read at and dropped
    when HEAD moves (spec open item 2): HEAD's history order, and how source files changed from a base commit to HEAD.
    Neither changes while HEAD stays, whatever the working tree does."""

    def __init__(self) -> None:
        """Nothing read yet."""
        self._kept: dict[Path, _AtHead] = {}
        self._guard: threading.Lock = threading.Lock()

    def _at(self, repo: Repository) -> _AtHead:
        """What is kept for repo at its HEAD, emptied when HEAD moved; call holding the guard."""
        kept = self._kept.get(repo.top)
        if kept is None or kept.head != repo.head:
            kept = self._kept[repo.top] = _AtHead(repo.head)
        return kept

    def order(self, repo: Repository, budget: Budget) -> Mapping[CommitId, Rank] | LagError:
        """The order of repo's history at its HEAD."""
        with self._guard:
            rank = self._at(repo).rank
        if rank is not None:
            return rank
        got = git_queries.order(repo, budget)
        match got:
            case str() as error:
                return error
            case Mapping():
                with self._guard:
                    self._at(repo).rank = got
                return got

    def committed(
        self, repo: Repository, bases: Sequence[CommitId], files: Sequence[FileRel], budget: Budget
    ) -> Mapping[CommitId, Changed] | LagError:
        """How files changed from each of bases to repo's HEAD: those not kept read DIFF_WORKERS at a time. Any
        failure gives the first one met in bases' order, the diffs that did not fail kept still."""
        key = tuple(sorted(files))
        with self._guard:
            kept = dict(self._at(repo).diffs)
        missing = [base for base in bases if (key, base) not in kept]

        def diff(base: CommitId) -> Changed | LagError:
            return git_queries.committed_since(repo, base, key, budget)

        got: list[Changed | LagError] = []
        if missing:
            with ThreadPoolExecutor(max_workers=DIFF_WORKERS) as pool:
                got = list(pool.map(diff, missing))
        failed: LagError | None = None
        found: dict[CommitId, Changed] = {}
        for base, one in zip(missing, got, strict=True):
            match one:
                case str() as error:
                    failed = failed or error
                case Changed():
                    found[base] = one
        with self._guard:
            self._at(repo).diffs.update(((key, base), one) for base, one in found.items())
        if failed is not None:
            return failed
        return {base: kept[key, base] if (key, base) in kept else found[base] for base in bases}


def compute_lag(
    alignment: Alignment,
    source: Mapping[FileRel, Sequence[SourceLine]],
    translation: Mapping[FileRel, Sequence[SourceLine]],
    root: Path,
    history: KeptHistory,
    budget: Budget,
    git_lines: Mapping[FileRel, Sequence[LineNo]] | None = None,
) -> LagComputed:
    """The lag list of an alignment whose documents read the files source and translation (each file's lines, as the
    alignment read them), in the manuscript tree root (module docstring). git_lines is both documents' ReadDoc.git_lines;
    None when git counts the lines of every file alike."""
    repo = git_queries.repository(root, budget)
    match repo:
        case str() as error:
            return LagComputed(None, error)
        case Repository():
            pass
    outcome = rows_in(repo, alignment, source, translation, history, budget, git_lines)
    return LagComputed(repo, outcome)


def rows_in(
    repo: Repository,
    alignment: Alignment,
    source: Mapping[FileRel, Sequence[SourceLine]],
    translation: Mapping[FileRel, Sequence[SourceLine]],
    history: KeptHistory,
    budget: Budget,
    git_lines: Mapping[FileRel, Sequence[LineNo]] | None = None,
) -> tuple[LagRow, ...] | LagError:
    """compute_lag's work once the repository is known (repo, read by git_queries.repository)."""
    counted = git_lines or {}
    files_s, files_t = list(source), list(translation)
    known = git_queries.tracked(repo, files_s, budget)
    match known:
        case str() as error:
            return error
        case frozenset():
            pass
    held = git_queries.in_head(repo, files_t, budget)
    match held:
        case str() as error:
            return error
        case frozenset():
            pass
    blame: dict[FileRel, tuple[Base, ...]] = {}
    for file in files_t:
        if file in held:
            got = git_queries.blame(repo, file, budget)
            match got:
                case str() as error:
                    return error
                case tuple():
                    own = counted.get(file)
                    blame[file] = (
                        got if own is None else tuple(got[g - 1] if g <= len(got) else Worktree() for g in own)
                    )
        else:
            blame[file] = tuple(Worktree() for _ in translation[file])
    rank = history.order(repo, budget)
    match rank:
        case str() as error:
            return error
        case Mapping():
            pass
    wanted = bases_wanted(alignment, blame, rank)
    if len(wanted) > BASES_MAX:
        return "too_much_history"
    untracked = [file for file in files_s if file not in known]
    uncommitted = git_queries.uncommitted(repo, files_s, untracked, budget)
    match uncommitted:
        case str() as error:
            return error
        case Changed():
            pass
    bases = sorted(wanted, key=lambda c: rank.get(c, len(rank)))
    committed = history.committed(repo, bases, [file for file in files_s if file in known], budget)
    match committed:
        case str() as error:
            return error
        case Mapping():
            since = {base: in_own_lines(compose(committed[base], uncommitted), counted) for base in bases}
    commits = git_queries.commit_facts(repo, wanted, budget)
    match commits:
        case str() as error:
            return error
        case Mapping():
            return lag_rows(alignment, LagFacts(blame, rank, since, in_own_lines(uncommitted, counted), commits))
