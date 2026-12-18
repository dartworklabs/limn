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
Pure: blame, diff and commit facts come in LagFacts.

How the source changed since a base commit is put together from two diffs (compose): base to HEAD, which stays while
HEAD does and so is computed once, and HEAD to the working tree. A line the first names is carried to where the
working tree's edits moved it. Put together this way a line changed after the base and changed back in the working
tree still counts as changed: the list may name a paragraph a moment too long, never miss one.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from limn.pins.pairing.align_rules import from_place, place_of
from limn.pins.pairing.model import (
    Alignment,
    Base,
    Block,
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
_WORKTREE_AGE = -1  # the working tree is newer than HEAD (rank 0)


@dataclass(frozen=True)
class _Ask:
    """One bundle's question: its position among the bundles, what a listed row says, the base the source is
    measured from, the source blocks around an empty source side (gap), and where the row stands in the source's
    reading order (order: a block index, and 0 before that block or 1 at it)."""

    at: int
    why: LagWhy
    base: Base
    gap: tuple[Block | None, Block | None] | None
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


def _asks(alignment: Alignment, blame: Mapping[FileRel, Sequence[Base]], rank: Mapping[CommitId, Rank]) -> list[_Ask]:
    """Every bundle's question that can be asked, in bundle order (module docstring)."""
    source, translation = alignment.source, alignment.translation

    def base_of(indices: Iterable[int]) -> Base:
        return _oldest((_block_base(translation[j], blame.get(translation[j].file), rank) for j in indices), rank)

    asks: list[_Ask] = []
    last_s = last_t = -1
    for at, bundle in enumerate(alignment.bundles):
        if bundle.source and bundle.translation:
            asks.append(_Ask(at, "changed", base_of(bundle.translation), None, (min(bundle.source), 1)))
        elif bundle.source:
            around = [j for j in (last_t, last_t + 1) if 0 <= j < len(translation)]
            if around:
                asks.append(_Ask(at, "untranslated", base_of(around), None, (min(bundle.source), 1)))
        elif bundle.translation:
            before = source[last_s] if last_s >= 0 else None
            after = source[last_s + 1] if last_s + 1 < len(source) else None
            asks.append(_Ask(at, "source_removed", base_of(bundle.translation), (before, after), (last_s + 1, 0)))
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


def _carry(hunks: Sequence[Hunk], line: int) -> tuple[int, ...]:
    """Where a line of the older version stands in the newer one, across hunks of its file in order: moved by the
    lines added and removed before it, or - when a hunk replaced it - the lines that took its place (none when the
    hunk only removed it)."""
    offset = 0
    for hunk in hunks:
        if hunk.old_n == 0:
            if line <= hunk.old:
                break
            offset += hunk.new_n
        elif line < hunk.old:
            break
        elif line < hunk.old + hunk.old_n:
            return tuple(range(hunk.new, hunk.new + hunk.new_n))
        else:
            offset += hunk.new_n - hunk.old_n
    return (line + offset,)


def _carry_after(hunks: Sequence[Hunk], line: int) -> int:
    """Where a removal after a line of the older version (0: before its first line) stands in the newer one: moved
    like the line, or after the last line that took the place of a replaced range it fell in."""
    offset = 0
    for hunk in hunks:
        if hunk.old_n == 0:
            if line <= hunk.old:
                break
            offset += hunk.new_n
        elif line < hunk.old:
            break
        elif line < hunk.old + hunk.old_n:
            return hunk.old + offset + hunk.new_n - 1
        else:
            offset += hunk.new_n - hunk.old_n
    return line + offset


def compose(committed: Changed, worktree: Changed) -> Changed:
    """How the source changed from a base commit to the working tree, from how it changed from the base to HEAD
    (committed, in HEAD's lines, with its hunks) and from HEAD to the working tree (worktree, in today's lines, with
    its hunks): committed's lines and removals carried across worktree's hunks, joined to worktree's own."""
    by_file: dict[FileRel, list[Hunk]] = {}
    for hunk in sorted(worktree.hunks, key=lambda h: (h.file, h.old)):
        by_file.setdefault(hunk.file, []).append(hunk)

    def lines(found: Iterable[tuple[FileRel, LineNo]]) -> set[tuple[FileRel, LineNo]]:
        return {(f, LineNo(n)) for f, k in found for n in _carry(by_file.get(f, ()), k)}

    def after(found: Iterable[tuple[FileRel, LineNo]]) -> set[tuple[FileRel, LineNo]]:
        return {(f, LineNo(_carry_after(by_file.get(f, ()), k))) for f, k in found}

    return Changed(
        frozenset(lines(committed.lines) | worktree.lines),
        frozenset(after(committed.removed_after) | worktree.removed_after),
        frozenset(after(committed.removed_in_text) | worktree.removed_in_text),
        committed.whole | worktree.whole,
    )


def _block_touched(block: Block, changed: Changed) -> bool:
    """Whether changed changes block: a line of it added or changed, its file new, lines removed between two of its
    lines, or text lines alone removed right before its first line or after its last."""
    if block.file in changed.whole:
        return True
    if any((block.file, LineNo(n)) in changed.lines for n in range(block.lo, block.hi + 1)):
        return True
    if any(f == block.file and block.lo <= k < block.hi for f, k in changed.removed_after):
        return True
    return any(f == block.file and k in (block.hi, block.lo - 1) for f, k in changed.removed_in_text)


def _in_gap(gap: tuple[Block | None, Block | None], file: FileRel, k: LineNo) -> bool:
    """Whether a removal after line k of file lies between the source blocks before and after an empty source side:
    after the first's last line and before the second's first line - in each one's file when they are in two files;
    anywhere in a source with no block at all."""
    before, after = gap
    if before is not None and after is not None and before.file == after.file:
        return file == before.file and before.hi <= k < after.lo
    past_before = before is not None and file == before.file and k >= before.hi
    ahead_of_after = after is not None and file == after.file and k < after.lo
    return (before is None and after is None) or past_before or ahead_of_after


def _gap_touched(gap: tuple[Block | None, Block | None], changed: Changed) -> bool:
    """Whether lines were removed between the source blocks around an empty source side (_in_gap)."""
    return any(_in_gap(gap, f, k) for f, k in changed.removed_after)


def _touched(alignment: Alignment, ask: _Ask, changed: Changed) -> bool:
    """Whether changed changes the source side of ask's bundle: its blocks, or for an empty side its gap."""
    if ask.gap is not None:
        return _gap_touched(ask.gap, changed)
    return any(_block_touched(alignment.source[i], changed) for i in alignment.bundles[ask.at].source)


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


def lag_rows(alignment: Alignment, facts: LagFacts) -> tuple[LagRow, ...]:
    """The pair's lag list: every bundle whose source side changed after its base (module docstring), in the source's
    reading order - an empty source side at the place it stands. A base commit the facts lack is a defect of the
    caller (bases_wanted names every one)."""
    rows: list[tuple[tuple[int, int], LagRow]] = []
    for ask in _asks(alignment, facts.blame, facts.rank):
        match ask.base:
            case Worktree():
                if not _touched(alignment, ask, facts.uncommitted_source):
                    continue
                rows.append((ask.order, _row(alignment, ask, "unsure", None)))
            case str() as commit:
                if not _touched(alignment, ask, facts.since_base[commit]):
                    continue
                rows.append((ask.order, _row(alignment, ask, ask.why, facts.commits.get(commit))))
    rows.sort(key=lambda item: item[0])
    return tuple(row for _order, row in rows)
