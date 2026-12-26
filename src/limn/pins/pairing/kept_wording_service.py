"""Which paragraphs a commit left as they were worded, although git gives them new lines (wording_rules).

git blame names the commit that last touched a line. A commit that only wraps a translation anew, indents it, moves a
paragraph or puts a chapter in a file of its own touches every line of it and translates nothing: measured from that
commit, a paragraph whose source had changed before would leave the list for good. worded_since therefore goes back
behind such commits to the one that last changed what the paragraph says. The other way round, the source's paragraphs
after such a commit are new lines, and all of them would be listed: kept_since tells those that say what a paragraph
of the base said.

Both only compare whole paragraphs, and count them: a paragraph said twice today and once then is not kept. What is
asked of git is bounded by a share of the computation's budget (LOOK_SECONDS). What could not be read - git failed,
the time is spent, more files than FILES_MOST differ - is answered as git's lines say.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TypeAlias

from limn.pins.pairing import git_queries
from limn.pins.pairing.git_queries import Budget, Repository
from limn.pins.pairing.lag_rules import newest_base
from limn.pins.pairing.model import (
    Base,
    BlobId,
    Block,
    BlockIndex,
    CommitId,
    FileRel,
    FileVersions,
    Rank,
    SourceLine,
    Wording,
    Worktree,
)
from limn.pins.pairing.wording_rules import wording, wordings

LOOK_SECONDS = 6.0  # seconds of the computation's budget each of the two looks may take
FILES_MOST = 256  # files that differ between two versions, past which they are not compared
ROUNDS_MOST = 16  # commits that change no word gone back behind for one paragraph

# The blocks of one version of a file: reading_service.file_blocks with the parser and the floats bound.
SplitFile: TypeAlias = Callable[[FileRel, Sequence[SourceLine]], tuple[Block, ...]]


@dataclass(frozen=True)
class _Seen:
    """A translation block as one version of the documents has it: the block of today it is, itself there, and the base
    of every line of its file there."""

    today: Block
    there: Block
    lines: Sequence[Base]


class KeptVersions:
    """What was read of a repository's old versions while its HEAD stays: none of it changes, whatever the working tree
    does, so an edit reads nothing again."""

    def __init__(self) -> None:
        """Nothing read yet."""
        self.blocks: dict[tuple[FileRel, BlobId], tuple[Block, ...]] = {}
        self.apart: dict[tuple[CommitId, CommitId], tuple[FileVersions, ...]] = {}
        self.at_head: dict[FileRel, FileVersions] = {}
        # Of a commit and the files looked at, which are one pair's; None: a merge, a first commit, or none of the files.
        self.taken: dict[tuple[CommitId, tuple[FileRel, ...]], tuple[CommitId, Wording] | None] = {}
        self.blamed: dict[tuple[CommitId, FileRel], tuple[Base, ...]] = {}


class Versions:
    """The old versions of the manuscript files of one repository for one look: read within its budget, those in kept
    not again. Each question is answered None when git cannot say."""

    def __init__(self, repo: Repository, split: SplitFile, kept: KeptVersions, budget: Budget) -> None:
        """split gives the blocks of a file's lines."""
        self._repo: Repository = repo
        self._split: SplitFile = split
        self._kept: KeptVersions = kept
        self._budget: Budget = budget

    def blocks(self, versions: Iterable[tuple[FileRel, BlobId | None]]) -> tuple[Block, ...] | None:
        """The blocks of versions of files, one after another; a file that is not there (None) has none."""
        found: list[Block] = []
        for file, blob in versions:
            if blob is None:
                continue
            if (file, blob) not in self._kept.blocks:
                lines = git_queries.lines_at(self._repo, blob, self._budget)
                match lines:
                    case str():
                        return None
                    case tuple():
                        self._kept.blocks[file, blob] = self._split(file, lines)
            found.extend(self._kept.blocks[file, blob])
        return tuple(found)

    def apart(self, old: CommitId, new: CommitId, files: Sequence[FileRel]) -> tuple[FileVersions, ...] | None:
        """The files that differ between two commits and may be of the documents that read files today: files
        themselves, and those of their name endings that only one of the two has - a file renamed, split or joined.
        None too when there are more than FILES_MOST."""
        if (old, new) not in self._kept.apart:
            apart = git_queries.versions_apart(self._repo, old, new, self._budget)
            match apart:
                case str():
                    return None
                case tuple():
                    self._kept.apart[old, new] = apart
        ends = {PurePosixPath(file).suffix for file in files}
        found = tuple(
            one
            for one in self._kept.apart[old, new]
            if one.file in files or ((one.old is None or one.new is None) and PurePosixPath(one.file).suffix in ends)
        )
        return found if len(found) <= FILES_MOST else None

    def since(
        self, base: CommitId, files: Sequence[FileRel], edited: Iterable[FileRel]
    ) -> tuple[FileVersions, ...] | None:
        """The files that differ between the commit base and the working tree (apart), of which edited differ from HEAD:
        the old version of each is the base's."""
        head = self._repo.head
        apart = () if head is None or head == base else self.apart(base, head, files)
        if apart is None or head is None:
            return None
        found = {one.file: one for one in apart}
        for file in edited:
            if file in found:
                continue
            if file not in self._kept.at_head:
                version = git_queries.version_at(self._repo, head, file, self._budget)
                match version:
                    case str():
                        return None
                    case FileVersions():
                        self._kept.at_head[file] = version
            found[file] = self._kept.at_head[file]
        return tuple(found.values())

    def taken_out(
        self, commits: Iterable[CommitId], files: Sequence[FileRel]
    ) -> Mapping[CommitId, tuple[CommitId, Wording]] | None:
        """git_queries.taken_out of commits and files."""
        asked, of = tuple(commits), tuple(files)
        missing = [commit for commit in asked if (commit, of) not in self._kept.taken]
        if missing:
            taken = git_queries.taken_out(self._repo, missing, files, self._budget)
            match taken:
                case str():
                    return None
                case Mapping():
                    self._kept.taken.update(((commit, of), taken.get(commit)) for commit in missing)
        found = ((commit, self._kept.taken[commit, of]) for commit in asked)
        return {commit: one for commit, one in found if one is not None}

    def blame(self, commit: CommitId, file: FileRel) -> tuple[Base, ...] | None:
        """The base of each line of file as commit has it."""
        if (commit, file) not in self._kept.blamed:
            lines = git_queries.blame(self._repo, file, self._budget, commit)
            match lines:
                case str():
                    return None
                case tuple():
                    self._kept.blamed[commit, file] = lines
        return self._kept.blamed[commit, file]

    @property
    def head(self) -> CommitId | None:
        """The commit HEAD is."""
        return self._repo.head


def kept_since(
    versions: Versions,
    source: Sequence[Block],
    files: Sequence[FileRel],
    edited: Iterable[FileRel],
    asked: Mapping[Base, frozenset[BlockIndex]],
) -> Mapping[Base, frozenset[BlockIndex]]:
    """Of the source blocks asked for each base, those a block of the base said word for word (LagFacts.kept). source is
    all of the source's blocks today, files the files they stand in, edited those that differ from HEAD. The working
    tree is measured from HEAD."""
    today = wordings(source)
    said = [wording(block.lines) for block in source]
    changed_now = tuple(edited)
    out: dict[Base, frozenset[BlockIndex]] = {}
    for base, blocks in asked.items():
        match base:
            case Worktree():
                commit = versions.head
            case str():
                commit = base
        apart = None if commit is None else versions.since(commit, files, changed_now)
        old = None if apart is None else versions.blocks((one.file, one.old) for one in apart)
        if apart is None or old is None:
            continue
        changed = {one.file for one in apart}
        then = wordings(old) + wordings(block for block in source if block.file not in changed)
        out[base] = frozenset(i for i in blocks if then[said[i]] >= today[said[i]])
    return out


def worded_since(
    versions: Versions,
    translation: Sequence[Block],
    blame: Mapping[FileRel, tuple[Base, ...]],
    rank: Mapping[CommitId, Rank],
    source_files: Sequence[FileRel],
) -> tuple[tuple[Block, CommitId], ...]:
    """The translation blocks whose words are older than their base, each with the commit that last changed them. Words
    that stood in one of source_files, a file of the source today, are not followed there: the commit that took them
    from it put another language in their place and made the two documents a pair."""
    files = tuple(blame)
    found: dict[Block, CommitId] = {}
    seen = [_Seen(block, block, blame[block.file]) for block in translation if block.file in blame]
    for _round in range(ROUNDS_MOST):
        by_base: dict[CommitId, list[_Seen]] = {}
        for one in seen:
            base = newest_base(one.there, one.lines, rank)
            match base:
                case Worktree():
                    continue
                case str():
                    if one.there is not one.today:
                        found[one.today] = base
                    by_base.setdefault(base, []).append(one)
        taken = versions.taken_out(by_base, files)
        if taken is None:
            break
        before: list[_Seen] = []
        for commit, (parent, gone) in taken.items():
            moved = [one for one in by_base[commit] if _own_words(one, commit) in gone]
            if moved:
                before.extend(_before(versions, commit, parent, moved, files, source_files))
        if not before:
            break
        seen = before
    return tuple(found.items())


def _own_words(one: _Seen, commit: CommitId) -> Wording:
    """What the lines of a block that commit put there say: all of it was among what the commit took out, when it
    changed no word."""
    numbered = enumerate(one.there.lines, one.there.lo)
    return wording(line for n, line in numbered if n <= len(one.lines) and one.lines[n - 1] == commit)


def _before(
    versions: Versions,
    commit: CommitId,
    parent: CommitId,
    blocks: Sequence[_Seen],
    files: Sequence[FileRel],
    source_files: Sequence[FileRel],
) -> list[_Seen]:
    """Those of blocks, as commit has them, that parent, the commit before it, said word for word in a file other than
    source_files - as parent has them."""
    apart = [one for one in versions.apart(parent, commit, files) or () if one.file not in source_files]
    old = versions.blocks((one.file, one.old) for one in apart)
    new = versions.blocks((one.file, one.new) for one in apart)
    if old is None or new is None:
        return []
    then: dict[Wording, list[Block]] = {}
    for block in old:
        then.setdefault(wording(block.lines), []).append(block)
    now = wordings(new)
    out: list[_Seen] = []
    for one in blocks:
        said = wording(one.there.lines)
        places = then.get(said, [])
        if not places or len(places) < now[said]:
            continue
        there = next((block for block in places if block.file == one.there.file), places[0])
        lines = versions.blame(parent, there.file)
        if lines is not None:
            out.append(_Seen(one.today, there, lines))
    return out
