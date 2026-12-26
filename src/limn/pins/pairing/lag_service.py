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
When rows are listed, the translation blocks they are measured from are looked at once more for lines removed since:
blame names no commit for those (_removals_seen), and the rows are decided again from the commits that removed them.
A commit that changes no word - lines wrapped anew, a paragraph moved, a file split - moves no paragraph's base and
lists none (kept_wording_service): the bases are taken from before it, and a row whose source paragraphs all stood in
the base word for word is left out.
One Budget bounds all of it. More than BASES_MAX base commits, or any git failure, gives no rows at all - never a list
that saw only part of the history. Only that second look may stop short: what it could not find leaves a row listed.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path

from limn.pins.pairing import git_queries
from limn.pins.pairing.git_queries import BASES_MAX, Budget, Repository
from limn.pins.pairing.kept_wording_service import (
    LOOK_SECONDS,
    KeptVersions,
    SplitFile,
    Versions,
    kept_since,
    worded_since,
)
from limn.pins.pairing.lag_rules import (
    bases_wanted,
    changed_sources,
    compose,
    in_own_lines,
    lag_rows,
    lost_lines,
    measured_from,
    rebased,
)
from limn.pins.pairing.model import (
    Alignment,
    Base,
    Block,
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
# The newest edits of a file looked through for the one that took lines out of a block: a diff each, as BASES_MAX.
EDITS_MAX = 256


@dataclass
class _AtHead:
    """What one repository's committed history said at one HEAD: its order, the source files' diff from each base commit
    asked to HEAD, by the files diffed, and the old versions read to compare what they say."""

    head: CommitId | None
    rank: Mapping[CommitId, Rank] | None = None
    diffs: dict[tuple[tuple[FileRel, ...], CommitId], Changed] = field(default_factory=dict)
    versions: KeptVersions = field(default_factory=KeptVersions)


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

    def versions(self, repo: Repository) -> KeptVersions:
        """What was read of repo's old versions at its HEAD."""
        with self._guard:
            return self._at(repo).versions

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
    split: SplitFile,
    git_lines: Mapping[FileRel, Sequence[LineNo]] | None = None,
) -> LagComputed:
    """The lag list of an alignment whose documents read the files source and translation (each file's lines, as the
    alignment read them), in the manuscript tree root (module docstring). split gives an old version's blocks. git_lines is both documents' ReadDoc.git_lines;
    None when git counts the lines of every file alike."""
    repo = git_queries.repository(root, budget)
    match repo:
        case str() as error:
            return LagComputed(None, error)
        case Repository():
            pass
    outcome = rows_in(repo, alignment, source, translation, history, budget, split, git_lines)
    return LagComputed(repo, outcome)


def rows_in(
    repo: Repository,
    alignment: Alignment,
    source: Mapping[FileRel, Sequence[SourceLine]],
    translation: Mapping[FileRel, Sequence[SourceLine]],
    history: KeptHistory,
    budget: Budget,
    split: SplitFile,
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
    versions = Versions(repo, split, history.versions(repo), budget.share(LOOK_SECONDS))
    own_s = [file for file in files_s if file not in translation]
    worded = worded_since(versions, alignment.translation, blame, rank, own_s)
    if worded:
        blame = dict(rebased(blame, worded))
    facts = _facts(repo, alignment, blame, rank, files_s, known, history, budget, counted)
    match facts:
        case str() as error:
            return error
        case LagFacts():
            pass
    removed = _removals_seen(repo, alignment, facts, [f for f in files_t if f in held], history, budget, counted)
    if removed:
        again = _facts(repo, alignment, rebased(blame, removed), rank, files_s, known, history, budget, counted)
        match again:
            case str():
                pass
            case LagFacts():
                facts = again
    versions = Versions(repo, split, history.versions(repo), budget.share(LOOK_SECONDS))
    edited = {hunk.file for hunk in facts.uncommitted_source.hunks}
    kept = kept_since(versions, alignment.source, files_s, sorted(edited), changed_sources(alignment, facts))
    return lag_rows(alignment, replace(facts, kept=kept))


def _facts(
    repo: Repository,
    alignment: Alignment,
    blame: Mapping[FileRel, tuple[Base, ...]],
    rank: Mapping[CommitId, Rank],
    files_s: Sequence[FileRel],
    known: frozenset[FileRel],
    history: KeptHistory,
    budget: Budget,
    counted: Mapping[FileRel, Sequence[LineNo]],
) -> LagFacts | LagError:
    """What git says for the rows once the bases of the translation's lines are known (blame): how the source files
    files_s, of which git tracks known, changed since each base the rows need, and the bases' names and times."""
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
            return LagFacts(blame, rank, since, in_own_lines(uncommitted, counted), commits)


def _removals_seen(
    repo: Repository,
    alignment: Alignment,
    facts: LagFacts,
    files_t: Sequence[FileRel],
    history: KeptHistory,
    budget: Budget,
    counted: Mapping[FileRel, Sequence[LineNo]],
) -> tuple[tuple[Block, CommitId], ...]:
    """The translation blocks the listed rows are measured from that lost lines in a commit after their base, each
    with the newest such commit, a descendant of the base. files_t is the translation files HEAD holds. A block whose
    commit cannot be told - git failed, the budget is spent, the lines went in the working tree, in a merge or before
    the newest EDITS_MAX edits - is left out, and so keeps its base."""
    blocks = measured_from(alignment, facts)
    shrunk: list[tuple[Block, CommitId]] = []
    for block, base in blocks:
        diffs = history.committed(repo, [base], files_t, budget)
        match diffs:
            case str():
                return ()
            case Mapping():
                if any(file == block.file for file, _line in diffs[base].removed_after):
                    shrunk.append((block, base))
    if not shrunk:
        return ()
    uncommitted = git_queries.uncommitted(repo, files_t, (), budget)
    match uncommitted:
        case str():
            return ()
        case Changed() as today:
            pass

    since: dict[CommitId, Changed] = {}

    def lost_since(block: Block, commit: CommitId) -> bool | LagError:
        """Whether block lost lines after commit, or why git cannot say."""
        if commit not in since:
            diffs = history.committed(repo, [commit], files_t, budget)
            match diffs:
                case str() as error:
                    return error
                case Mapping():
                    since[commit] = in_own_lines(compose(diffs[commit], today), counted)
        return lost_lines(alignment, block, since[commit])

    def lost_in(block: Block, base: CommitId) -> CommitId | None:
        """The newest commit after base that took lines out of block, or None when none is sure to have. Every edit is
        asked, newest first: a paragraph that lost a line, was given another and lost that one lost lines after some
        commits and not after ones between them, so no half of them can be left out."""
        edits = git_queries.edits_since(repo, base, block.file, budget)
        match edits:
            case str():
                return None
            case tuple():
                newest = edits[:EDITS_MAX]
        for at, (commit, before) in enumerate(newest):
            if at % DIFF_WORKERS == 0:  # read the next few at a time; one that fails is asked for again below
                history.committed(repo, [older for _, older in newest[at : at + DIFF_WORKERS]], files_t, budget)
            match lost_since(block, before), lost_since(block, commit):
                case (True, False):
                    return commit
                case (bool(), bool()):
                    pass
                case (str(), _) | (_, str()):
                    return None
        return None

    in_tree = in_own_lines(today, counted)
    found: list[tuple[Block, CommitId]] = []
    for block, base in shrunk:
        if lost_lines(alignment, block, in_tree) or lost_since(block, base) is not True:
            continue
        commit = lost_in(block, base)
        if commit is not None:
            found.append((block, commit))
    return tuple(found)
