"""Which paragraphs of a translation pair's source moved ahead of the translation (spec §6 원문이 앞선 문단).

Each bundle of the alignment asks one question: was the source side changed after the commit the translation side was
last changed in? Commits are compared by their order in HEAD's history (Rank), never by their times, so commits made
in one second, a rebase's new times and a branch that grew apart do not sway the answer.

A translation block's base is the newest commit among its text lines (blame), or the working tree when one of them is
not committed. Whose base a bundle uses (spec §6 table):

- a bundle with both sides (a 1:1 pair, a group, a section): of its translation blocks, the base of the one changed
  longest ago - the newest would let an edit of one unrelated translation paragraph drop the whole group;
- a bundle whose translation side is empty: the older base of the translation blocks just before and just after it,
  so a block kept in the source alone from the start (a symbol table only one edition has) is listed only when it
  appeared or changed after the translation around it was touched; with no translation block at all there is nothing
  to measure from, and it is not listed;
- a bundle whose source side is empty: its translation blocks' base as for a bundle with both sides; what is looked at
  in the source is the lines removed between the source blocks around it.

A base commit lists a bundle when the source side changed since it (Changed): a line added or changed in one of its
blocks, a file that is not in the base, lines removed between two lines of a block - or right at its first or last
line when no blank line went with them (the first or last sentence of the paragraph went; with a blank line it was a
paragraph of its own). The working tree as a base lists the bundle only when its source side has changes not
committed too: which came first cannot be told (unsure). A change of the translation alone is never listed.

git blame names no commit for a line that is gone, so a translation paragraph that only lost a sentence keeps the base
from before. The blocks the listed rows are measured from (measured_from) are therefore looked at once more: when lines
of one were removed after its base (lost_lines), the caller finds the commit that removed them and makes it the block's
base (rebased), and the rows are decided again.
Pure: blame, diff and commit facts come in LagFacts.

How the source changed since a base commit is put together from two diffs (compose): base to HEAD, which stays while
HEAD does and so is computed once, and HEAD to the working tree. A line the first names is carried to where the
working tree's edits moved it. Put together this way a line changed after the base and changed back in the working
tree still counts as changed: the list may name a paragraph a moment too long, never miss one.
"""

from __future__ import annotations

import bisect
import itertools
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from limn.pins.pairing.align_rules import from_place, place_of
from limn.pins.pairing.block_rules import may_bound_block
from limn.pins.pairing.model import (
    Alignment,
    Base,
    Block,
    BlockIndex,
    Bundle,
    Changed,
    CommitId,
    FileRel,
    Hunk,
    LagFacts,
    LagRow,
    LagWhy,
    LineNo,
    Place,
    Rank,
    Since,
    Worktree,
)
from limn.platform.text import FreeText

ROWS_HEAD = 80  # characters of a row's first source block a reader sees of it (source.head)
_END_RE = re.compile(r"\\end\s*\{")  # what closes an environment on a line that may hold text before it
_NONE: frozenset[BlockIndex] = frozenset()
_WORKTREE_AGE = -1  # the working tree is newer than HEAD (rank 0)


@dataclass(frozen=True)
class _Gap:
    """Where an empty source side stands in the source's reading order: after source block last and before block after
    (-1 and the number of source blocks: the document's head and end). The blocks between the two, if any, left the
    reading order (a floating figure, a label pair that crosses the anchors)."""

    last: int
    after: int


class _Removals:
    """Where a removal in a source file was read among the source blocks, from the file's own blocks: lines removed
    after line k of a file were read after the file's last block ending at or before line k and before its first block
    starting after it - wherever the file's include lines put other files' blocks between those two."""

    def __init__(self, source: Sequence[Block]) -> None:
        self._count: int = len(source)
        self._blocks: dict[FileRel, list[tuple[int, int, int]]] = {}
        for index, block in enumerate(source):
            self._blocks.setdefault(block.file, []).append((block.lo, block.hi, index))
        self._starts: dict[FileRel, list[int]] = {}
        self._latest: dict[FileRel, list[int]] = {}
        self._earliest: dict[FileRel, list[int]] = {}
        for file, blocks in self._blocks.items():
            blocks.sort()
            indices = [index for _lo, _hi, index in blocks]
            self._starts[file] = [lo for lo, _hi, _index in blocks]
            self._latest[file] = list(itertools.accumulate(indices, max))
            self._earliest[file] = list(itertools.accumulate(reversed(indices), min))[::-1]

    def read_between(self, file: FileRel, k: LineNo) -> tuple[int, int] | None:
        """The source blocks lines removed after line k of file were read between, as reading-order indices (-1 and the
        number of blocks: none before or after); None when they were removed between two lines of a block - that block's
        change. A file that holds no block today (an included file emptied whole) may have been read anywhere."""
        blocks = self._blocks.get(file)
        if blocks is None:
            return (-1, self._count)
        started = bisect.bisect_right(self._starts[file], k)  # blocks[:started] start at or before line k
        if started and k < blocks[started - 1][1]:
            return None
        before = self._latest[file][started - 1] if started else -1
        after = self._earliest[file][started] if started < len(blocks) else self._count
        return before, after

    def places(self, changed: Changed) -> frozenset[tuple[int, int]]:
        """Every two source blocks that lines changed removed were read between (read_between), each pair once."""
        found = (self.read_between(file, k) for file, k in changed.removed_after)
        return frozenset(place for place in found if place is not None)


@dataclass(frozen=True)
class _Ask:
    """One bundle's question: its position among the bundles, what a listed row says, the base the source is
    measured from and the translation blocks it is the oldest base of (of), where an empty source side stands (gap),
    and where the row stands in the source's reading order (order: a block index, and 0 before that block or 1 at
    it)."""

    at: int
    why: LagWhy
    base: Base
    of: tuple[int, ...]
    gap: _Gap | None
    order: tuple[int, int]


def _age(base: Base, rank: Mapping[CommitId, Rank]) -> int:
    """How long ago base was made, as a number that grows with age: the working tree is the newest, then HEAD's
    history in its order; a commit outside it counts as the oldest."""
    match base:
        case Worktree():
            return _WORKTREE_AGE
        case str() as commit:
            return rank.get(commit, len(rank))


def _is_text(line: str) -> bool:
    """Whether a block's line (as TeX reads it, a comment cut away) holds text."""
    bare = line.strip()
    return bool(bare) and not bare.startswith("%")


def _block_base(block: Block, lines: Sequence[Base] | None, rank: Mapping[CommitId, Rank]) -> Base:
    """The newest base among the text lines of a translation block (all its lines when none holds text); a line blame
    did not give is not committed."""
    numbers = [n for n in range(block.lo, block.hi + 1) if _is_text(block.lines[n - block.lo])]
    newest: Base | None = None
    for n in numbers or range(block.lo, block.hi + 1):
        base = lines[n - 1] if lines is not None and n - 1 < len(lines) else Worktree()
        if newest is None or _age(base, rank) < _age(newest, rank):
            newest = base
    return Worktree() if newest is None else newest


def _oldest(bases: Iterable[Base], rank: Mapping[CommitId, Rank]) -> Base:
    """The oldest of bases (not empty)."""
    return max(bases, key=lambda base: _age(base, rank))


def _next_in_order(start: int, count: int, moved: frozenset[int]) -> int:
    """The first block index from start on that is in the reading order (not in moved); count when there is none."""
    k = start
    while k < count and k in moved:
        k += 1
    return k


def _asks(alignment: Alignment, blame: Mapping[FileRel, Sequence[Base]], rank: Mapping[CommitId, Rank]) -> list[_Ask]:
    """Every bundle's question that can be asked, in bundle order (module docstring). The neighbours of an empty side
    are the blocks before and after it in the reading order: the label pairs that left it come after every bundle in
    it, so a floating figure is never taken for the block next to a paragraph. A translation whose blocks all left the
    reading order measures an empty translation side from its first block."""
    source, translation = alignment.source, alignment.translation
    left = alignment.bundles[len(alignment.bundles) - alignment.moved :]
    moved_s = frozenset(i for bundle in left for i in bundle.source)
    moved_t = frozenset(j for bundle in left for j in bundle.translation)

    def base_of(indices: Iterable[int]) -> Base:
        return _oldest((_block_base(translation[j], blame.get(translation[j].file), rank) for j in indices), rank)

    asks: list[_Ask] = []
    last_s = last_t = -1
    for at, bundle in enumerate(alignment.bundles):
        if bundle.source and bundle.translation:
            asks.append(
                _Ask(at, "changed", base_of(bundle.translation), bundle.translation, None, (min(bundle.source), 1))
            )
        elif bundle.source:
            next_t = _next_in_order(last_t + 1, len(translation), moved_t)
            around = [j for j in (last_t, next_t) if 0 <= j < len(translation)] or ([0] if translation else [])
            if around:
                asks.append(_Ask(at, "untranslated", base_of(around), tuple(around), None, (min(bundle.source), 1)))
        elif bundle.translation:
            gap = _Gap(last_s, _next_in_order(last_s + 1, len(source), moved_s))
            base = base_of(bundle.translation)
            asks.append(_Ask(at, "source_removed", base, bundle.translation, gap, (last_s + 1, 0)))
        last_s = max(last_s, *bundle.source) if bundle.source else last_s
        last_t = max(last_t, *bundle.translation) if bundle.translation else last_t
    return asks


def bases_wanted(
    alignment: Alignment, blame: Mapping[FileRel, Sequence[Base]], rank: Mapping[CommitId, Rank]
) -> frozenset[CommitId]:
    """The base commits lag_rows measures the source from, for the facts to give how the source changed since each
    (LagFacts.since_base); the working tree is measured by LagFacts.uncommitted_source."""
    out: set[CommitId] = set()
    for ask in _asks(alignment, blame, rank):
        match ask.base:
            case Worktree():
                pass
            case str() as commit:
                out.add(commit)
    return frozenset(out)


def measured_from(alignment: Alignment, facts: LagFacts) -> tuple[tuple[Block, CommitId], ...]:
    """The translation blocks the listed rows are measured from, each once with its base, those whose base is a
    commit: the ones to look at for lines removed since (module docstring)."""
    translation = alignment.translation
    found: list[tuple[Block, CommitId]] = []
    for j in sorted({j for ask in _listed(alignment, facts) for j in ask.of}):
        base = _block_base(translation[j], facts.blame.get(translation[j].file), facts.rank)
        match base:
            case Worktree():
                pass
            case str() as commit:
                found.append((translation[j], commit))
    return tuple(found)


def _open_ends(block: Block) -> list[int]:
    """The lines after which running text of block itself may have stood at its two ends: the one before its first line
    and its last. None at an end that a heading or an environment closes, nor before a list item's first line: text
    beside those is another block's."""
    if block.kind in ("heading", "env"):
        return []
    ends = [] if may_bound_block(block.lines[0]) else [block.lo - 1]
    return ends if _END_RE.search(block.lines[-1]) else [*ends, block.hi]


def lost_lines(alignment: Alignment, block: Block, changed: Changed) -> bool:
    """Whether changed took lines out of the translation block for sure: running text (Changed.removed_running) between
    two of its lines, or right before its first or after its last where its text is open (_open_ends). Lines that made a
    block of their own say nothing about the block they touched, even where the text before and after them is one
    paragraph now; nor does a removal at an end where another block follows without a blank line. The answer is then no:
    a row stays listed rather than leave wrongly."""
    if any((block.file, LineNo(k)) in changed.removed_running for k in range(block.lo, block.hi)):
        return True
    others = [b for b in alignment.translation if b.file == block.file]
    ends = [k for k in _open_ends(block) if not any(b.hi == k if k < block.lo else b.lo == k + 1 for b in others)]
    return any((block.file, LineNo(k)) in changed.removed_in_text & changed.removed_running for k in ends)


def rebased(
    blame: Mapping[FileRel, tuple[Base, ...]], bases: Iterable[tuple[Block, CommitId]]
) -> Mapping[FileRel, tuple[Base, ...]]:
    """blame with every line of each block of bases last changed in the commit given for it."""
    out = dict(blame)
    for block, commit in bases:
        lines = out[block.file]
        own = range(block.lo, block.hi + 1)
        out[block.file] = tuple(commit if n in own else base for n, base in enumerate(lines, 1))
    return out


def _hunks_by_file(hunks: Iterable[Hunk]) -> dict[FileRel, list[Hunk]]:
    """hunks by their file, each file's in the order of their old lines."""
    out: dict[FileRel, list[Hunk]] = {}
    for hunk in sorted(hunks, key=lambda h: (h.file, h.old)):
        out.setdefault(hunk.file, []).append(hunk)
    return out


def _by_file(found: Iterable[tuple[FileRel, LineNo]]) -> dict[FileRel, list[int]]:
    """Lines of files by their file, each file's in order."""
    out: dict[FileRel, list[int]] = {}
    for file, line in sorted(found):
        out.setdefault(file, []).append(line)
    return out


def _passed(hunk: Hunk, line: int) -> bool:
    """Whether hunk lies wholly before line of the older version (or before a removal after it, for _carry_after): the
    lines it added come after an earlier line, or the range it replaced ends before line."""
    return hunk.old < line if hunk.old_n == 0 else hunk.old + hunk.old_n <= line


def _carry(hunks: Sequence[Hunk], lines: Iterable[int]) -> set[int]:
    """Where lines of the older version stand in the newer one, across hunks of their file in order of their old
    lines: moved by the lines added and removed before them, or - when a hunk replaced one - the lines that took its
    place (none when the hunk only removed it). One walk over lines in order, a replaced range named once."""
    out: set[int] = set()
    named: set[int] = set()
    i = offset = 0
    for line in sorted(set(lines)):
        while i < len(hunks) and _passed(hunks[i], line):
            offset += hunks[i].new_n - hunks[i].old_n
            i += 1
        hunk = hunks[i] if i < len(hunks) else None
        if hunk is not None and hunk.old_n > 0 and hunk.old <= line:
            if i not in named:
                named.add(i)
                out.update(range(hunk.new, hunk.new + hunk.new_n))
        else:
            out.add(line + offset)
    return out


def _beside(hunk: Hunk, k: int) -> bool:
    """Whether a removal after line k of the older version is right beside lines hunk put in the newer one: where it
    added lines (after line k), or at or in the range it replaced."""
    return hunk.old == k if hunk.old_n == 0 else hunk.old - 1 <= k <= hunk.old + hunk.old_n - 1


def _carry_after(hunks: Sequence[Hunk], removals: Iterable[int], sure: bool = False) -> set[int]:
    """Where removals after lines of the older version (0: before its first line) stand in the newer one, across hunks
    of their file in order of their old lines: moved like a line. A removal right beside lines a hunk added or put in
    place of others may have stood anywhere among them - the lines it was removed from are in neither version - so it
    stands after the line before them and after each of them (after the line before, when the hunk only removed); with
    sure, such a one is left out."""
    out: set[int] = set()
    named: set[int] = set()
    i = offset = 0
    for k in sorted(set(removals)):
        while i < len(hunks) and _passed(hunks[i], k):
            offset += hunks[i].new_n - hunks[i].old_n
            i += 1
        near = [j for j in (i, i + 1) if j < len(hunks) and _beside(hunks[j], k)]
        if not near:
            out.add(k + offset)
        for j in () if sure else near:
            if j in named:
                continue
            named.add(j)
            hunk = hunks[j]
            first = hunk.new - 1 if hunk.new_n > 0 else hunk.new
            out.update(range(first, max(first, hunk.new + hunk.new_n - 1) + 1))
    return out


def compose(committed: Changed, worktree: Changed) -> Changed:
    """How the source changed from a base commit to the working tree, from how it changed from the base to HEAD
    (committed, in HEAD's lines, with its hunks) and from HEAD to the working tree (worktree, in today's lines, with
    its hunks): committed's lines and removals carried across worktree's hunks, joined to worktree's own. Linear in
    the lines and hunks."""
    by_file = _hunks_by_file(worktree.hunks)

    def lines(found: Iterable[tuple[FileRel, LineNo]]) -> set[tuple[FileRel, LineNo]]:
        return {(f, LineNo(n)) for f, ks in _by_file(found).items() for n in _carry(by_file.get(f, ()), ks)}

    def after(found: Iterable[tuple[FileRel, LineNo]], sure: bool = False) -> set[tuple[FileRel, LineNo]]:
        return {(f, LineNo(n)) for f, ks in _by_file(found).items() for n in _carry_after(by_file.get(f, ()), ks, sure)}

    return Changed(
        frozenset(lines(committed.lines) | worktree.lines),
        frozenset(after(committed.removed_after) | worktree.removed_after),
        frozenset(after(committed.removed_in_text) | worktree.removed_in_text),
        committed.whole | worktree.whole,
        removed_running=frozenset(after(committed.removed_running, sure=True) | worktree.removed_running),
    )


def in_own_lines(changed: Changed, git_lines: Mapping[FileRel, Sequence[LineNo]]) -> Changed:
    """changed, read in git's lines, in the lines the blocks are numbered by, for the files git_lines names (ReadDoc.
    git_lines: the git line each line stands in, in order): a changed line is every line git's holds, a removal after
    git's line stands after the last of them (0 stays 0: before the first). A removal after a git line that changed too
    may have been from the middle of that line, so it stands after every line it holds. Other files are as they were,
    and so are the hunks, which carry git's lines (compose). A git line past the file's end - the file changed since it
    was read - is dropped: the next computation reads both again."""

    def last(file: FileRel, k: LineNo) -> LineNo:
        """The last line that stands in git's line k of file or before it."""
        counted = git_lines.get(file)
        return k if counted is None else LineNo(bisect.bisect_right(counted, k))

    def held(file: FileRel, k: LineNo) -> set[tuple[FileRel, LineNo]]:
        """The lines git's line k of file holds."""
        return {(file, LineNo(n)) for n in range(last(file, LineNo(k - 1)) + 1, last(file, k) + 1)}

    def after(removed: Iterable[tuple[FileRel, LineNo]]) -> frozenset[tuple[FileRel, LineNo]]:
        """The lines that removals after git's lines stand after."""
        found: set[tuple[FileRel, LineNo]] = set()
        for file, k in removed:
            found.add((file, last(file, k)))
            if (file, k) in changed.lines:
                found |= held(file, k)
        return frozenset(found)

    if not git_lines:
        return changed
    return Changed(
        frozenset(line for file, k in changed.lines for line in held(file, k)),
        after(changed.removed_after),
        after(changed.removed_in_text),
        changed.whole,
        changed.hunks,
        frozenset((file, last(file, k)) for file, k in changed.removed_running if (file, k) not in changed.lines),
    )


def _block_touched(block: Block, changed: Changed) -> bool:
    """Whether changed changes block: a line of it added or changed, its file new, lines removed between two of its
    lines, or text lines alone removed right before its first line or after its last."""
    if block.file in changed.whole:
        return True
    if any((block.file, LineNo(n)) in changed.lines for n in range(block.lo, block.hi + 1)):
        return True
    if any((block.file, LineNo(k)) in changed.removed_after for k in range(block.lo, block.hi)):
        return True
    return any((block.file, LineNo(k)) in changed.removed_in_text for k in (block.lo - 1, block.hi))


def _touched(
    alignment: Alignment,
    ask: _Ask,
    changed: Changed,
    removed: Mapping[Base, frozenset[tuple[int, int]]],
    kept: frozenset[BlockIndex],
) -> bool:
    """Whether changed changes the source side of ask's bundle: a block of it that is not one of kept (LagFacts.kept),
    or for an empty side the gap where it stands. removed is what the lines removed since each base a gap is measured from were read between
    (_Removals.places): a place that leaves room for the stretch between the gap's neighbours may be in it, so a
    removal beside an include line, read before or after the included file, counts for a gap in either."""
    gap = ask.gap
    if gap is not None:
        return any(before < gap.after and after > gap.last for before, after in removed[ask.base])
    return any(i not in kept and _block_touched(alignment.source[i], changed) for i in alignment.bundles[ask.at].source)


def _head(block: Block) -> FreeText:
    """The first ROWS_HEAD characters of a block's text, its lines joined with one space."""
    return " ".join(" ".join(block.lines).split())[:ROWS_HEAD]


def _side(alignment: Alignment, bundle: Bundle, source: bool) -> Place:
    """The source side (source True) or the translation side of bundle as a place: its blocks' ranges, or for an empty
    side the line it stands after or before."""
    mine, other = (bundle.source, bundle.translation) if source else (bundle.translation, bundle.source)
    found = (
        place_of(alignment, "translation" if source else "source", other)
        if other
        else from_place(alignment, "source" if source else "translation", mine)
    )
    if found is None:
        raise ValueError("a bundle with no block on either side")
    return found


def _row(alignment: Alignment, ask: _Ask, why: LagWhy, since: Since | None) -> LagRow:
    """The row of ask's bundle."""
    bundle = alignment.bundles[ask.at]
    head = _head(alignment.source[min(bundle.source)]) if bundle.source else None
    return LagRow(why, bundle.level, _side(alignment, bundle, True), _side(alignment, bundle, False), head, since)


def _listed(alignment: Alignment, facts: LagFacts) -> list[_Ask]:
    """The questions whose answer is yes: the source side changed after the base (module docstring)."""
    asks = _asks(alignment, facts.blame, facts.rank)
    since: dict[Base, Changed] = {**facts.since_base, Worktree(): facts.uncommitted_source}
    removals = _Removals(alignment.source)
    removed = {base: removals.places(since[base]) for base in {ask.base for ask in asks if ask.gap is not None}}
    return [ask for ask in asks if _touched(alignment, ask, since[ask.base], removed, facts.kept.get(ask.base, _NONE))]


def changed_sources(alignment: Alignment, facts: LagFacts) -> Mapping[Base, frozenset[BlockIndex]]:
    """The source blocks the listed rows are listed for, by the base each was changed since: the ones to compare with
    what the base said (LagFacts.kept)."""
    since: dict[Base, Changed] = {**facts.since_base, Worktree(): facts.uncommitted_source}
    found: dict[Base, set[BlockIndex]] = {}
    for ask in _listed(alignment, facts):
        for i in alignment.bundles[ask.at].source:
            if _block_touched(alignment.source[i], since[ask.base]):
                found.setdefault(ask.base, set()).add(i)
    return {base: frozenset(blocks) for base, blocks in found.items()}


def newest_base(block: Block, lines: Sequence[Base], rank: Mapping[CommitId, Rank]) -> Base:
    """The commit block was last changed in, from the base of each line of its file (lines)."""
    return _block_base(block, lines, rank)


def lag_rows(alignment: Alignment, facts: LagFacts) -> tuple[LagRow, ...]:
    """The pair's lag list: every bundle whose source side changed after its base (module docstring), in the source's
    reading order - an empty source side at the place it stands. A base commit the facts lack is a defect of the
    caller (bases_wanted names every one)."""
    rows: list[tuple[tuple[int, int], LagRow]] = []
    for ask in _listed(alignment, facts):
        match ask.base:
            case Worktree():
                rows.append((ask.order, _row(alignment, ask, "unsure", None)))
            case str() as commit:
                rows.append((ask.order, _row(alignment, ask, ask.why, facts.commits.get(commit))))
    rows.sort(key=lambda item: item[0])
    return tuple(row for _order, row in rows)
