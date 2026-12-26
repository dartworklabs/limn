"""Aligning two documents' blocks (spec §3 1:1 쌍의 근거, 묶는 순서, 한도) and the place a set of blocks has in the other
document (spec §4 답).

A one-to-one pair needs evidence of its own: a label printed once in each document, or tokens the two blocks share
with no rival in either document close behind. Everything left between two evidenced pairs is a group, matched by
order alone. The order is:

1. label pairs; the longest chain of them in the same order in both documents anchors the rest, and the others
   (floating environments, label pairs that cross the chain) are pairs that leave the order;
2. the blocks between two anchors, by the order-keeping pairs of the largest total score that clear the floor and
   the margin - a heading scored by its section, every other block by itself, all in one run, so that a heading whose
   section looks like another one gives way to the paragraphs that say otherwise;
3. an environment left over there whose score clears both with one left over in another place is a pair that leaves
   the order;
4. what lies between two pairs is one group;
5. a group one side alone holds, beside a pair whose other block holds more than half of it, joins that pair;
6. a group whose two sides run in step - the same kinds of blocks in the same order, of lengths that go together - is
   one group for each block and the one at its place.

The work is bounded: only the scores that can pair two blocks or stand in a pair's way are computed (overlap_rules),
and once PAIR_CELLS of that work is spent, the regions that would need more are not aligned (a section).
"""

from __future__ import annotations

import bisect
from collections.abc import Mapping, Sequence
from typing import TypeAlias

from limn.pins.pairing import token_rules
from limn.pins.pairing.model import (
    Alignment,
    Block,
    BlockCounts,
    BlockIndex,
    Bundle,
    Count,
    Edge,
    How,
    Level,
    Place,
    PlaceHow,
    Side,
    Span,
    Token,
)
from limn.pins.pairing.overlap_rules import Overlaps, Scores, Work

FLOOR = 0.34  # the share of shared weight a token pair needs
MARGIN = 0.10  # how far the best rival in either document must stay behind, more than this
CONTAIN = 0.50  # the share of a lone block's weight a neighbouring pair's other block must hold, more than this
OTHER_ENV = 0.5  # the factor on the score of two environments of other names
PAIR_CELLS = Count(20_000_000)  # the most work one pair's scores may take (overlap_rules.Work)
UNEVEN = 1.6  # how far the lengths of two blocks matched by place may be from their group's ratio
SHORT = 20  # characters added to every length compared
RANGES_MAX = 8  # the most line ranges a place answers
# Scores are compared rounded, so that 17/50 is the floor and 0.60 - 0.50 is the margin, not a float a hair off.
DIGITS = 9
LABEL = "L:"
PRECISION: Mapping[Level, float] = {"block": 0.0, "group": 1.0, "section": 2.0}

Link: TypeAlias = tuple[BlockIndex, BlockIndex]


def same_kind(a: Block, b: Block) -> bool:
    """Whether two blocks may pair: two headings of one level, two environments, or two runs of text (a paragraph
    and a list item are both text)."""
    if a.kind == "heading" or b.kind == "heading":
        return a.kind == b.kind and a.level == b.level
    if a.kind == "env" or b.kind == "env":
        return a.kind == b.kind
    return True


def kind_factor(a: Block, b: Block) -> float:
    """What the shared weight of two blocks counts by: nothing for blocks of other kinds, OTHER_ENV for two
    environments of other names, all of it for the rest."""
    if not same_kind(a, b):
        return 0.0
    return OTHER_ENV if a.kind == "env" and a.env != b.env else 1.0


def block_score(
    a: Block, b: Block, a_tokens: frozenset[Token], b_tokens: frozenset[Token], weight: Mapping[Token, float]
) -> float:
    """The score of two blocks scored by a_tokens and b_tokens (a heading by under, another block by what it holds)."""
    factor = kind_factor(a, b)
    return factor * token_rules.score(a_tokens, b_tokens, weight) if factor else 0.0


def under(blocks: Sequence[Block], held: Sequence[frozenset[Token]], head: BlockIndex) -> frozenset[Token]:
    """What a heading is scored by: its own line and what every block under it holds, down to the next heading of its
    level or above. The line alone is no evidence: two headings that both name one common term would pair whatever
    their sections say."""
    level = blocks[head].level
    bag: set[Token] = set(held[head])
    for k in range(head + 1, len(blocks)):
        block = blocks[k]
        if block.kind == "heading" and (level is None or block.level is None or block.level <= level):
            break
        bag |= held[k]
    return frozenset(bag)


def _at_least(value: float, bound: float) -> bool:
    return round(value, DIGITS) >= bound


def _over(value: float, bound: float) -> bool:
    return round(value, DIGITS) > bound


def _label_links(
    source: Sequence[Block],
    translation: Sequence[Block],
) -> tuple[dict[BlockIndex, BlockIndex], set[BlockIndex], set[BlockIndex]]:
    """The label pairs (source block -> translation block) and the blocks of each side that labels tear: joined by
    labels to two or more blocks of the other side, or one of the blocks such a block is joined to. A label is evidence
    only when each document writes it once (_labels counts every time it is written)."""
    where_s = _labels(source)
    where_t = _labels(translation)
    links_s: dict[BlockIndex, set[BlockIndex]] = {}
    links_t: dict[BlockIndex, set[BlockIndex]] = {}
    for label, at_s in where_s.items():
        at_t = where_t.get(label, [])
        if len(at_s) != 1 or len(at_t) != 1:
            continue  # a label printed twice in one document names nothing
        i, j = at_s[0], at_t[0]
        if not same_kind(source[i], translation[j]):
            continue
        links_s.setdefault(i, set()).add(j)
        links_t.setdefault(j, set()).add(i)
    torn_s = {i for i, js in links_s.items() if len(js) > 1} | {
        i for is_ in links_t.values() if len(is_) > 1 for i in is_
    }
    torn_t = {j for j, is_ in links_t.items() if len(is_) > 1} | {
        j for js in links_s.values() if len(js) > 1 for j in js
    }
    pairs: dict[BlockIndex, BlockIndex] = {}
    for i, js in links_s.items():
        if len(js) != 1 or i in torn_s:
            continue
        (j,) = js
        if j not in torn_t:
            pairs[i] = j
    return pairs, torn_s, torn_t


def _labels(blocks: Sequence[Block]) -> dict[Token, list[BlockIndex]]:
    """Each label key of a document with the block of every time it is written: a key written twice - in two blocks
    or in one - is listed twice."""
    where: dict[Token, list[BlockIndex]] = {}
    for k, block in enumerate(blocks):
        for token, times in token_rules.labels_of(block).items():
            where.setdefault(token, []).extend([BlockIndex(k)] * times)
    return where


def _names_another(own: Block, here: BlockIndex, where: Mapping[Token, Sequence[BlockIndex]]) -> bool:
    """Whether a label of block own is written in a block of the other document (where: its labels) that is not here."""
    return any(k != here for token in token_rules.labels_of(own) for k in where.get(token, ()))


def _longest_chain(links: Sequence[Link]) -> list[Link]:
    """The longest run of links (sorted by source block) whose translation blocks also increase; among runs of one
    length, the one whose last link is found first."""
    tails: list[BlockIndex] = []  # the smallest last translation block of a run of each length
    tail_at: list[int] = []
    back: list[int] = [-1] * len(links)
    for k, (_, j) in enumerate(links):
        at = bisect.bisect_left(tails, j)
        if at == len(tails):
            tails.append(j)
            tail_at.append(k)
        else:
            tails[at] = j
            tail_at[at] = k
        back[k] = tail_at[at - 1] if at else -1
    chain: list[Link] = []
    k = tail_at[-1] if tail_at else -1
    while k >= 0:
        chain.append(links[k])
        k = back[k]
    return chain[::-1]


def _clear(i: BlockIndex, j: BlockIndex, value: float, row: Scores, col: Scores) -> bool:
    """Whether a pair's score stays more than MARGIN ahead of every other score either block has."""
    rival = max(
        max((s for k, s in row.get(i, {}).items() if k != j), default=0.0),
        max((s for k, s in col.get(j, {}).items() if k != i), default=0.0),
    )
    return _over(value - rival, MARGIN)


def _monotone(scores: Mapping[tuple[int, int], float]) -> list[tuple[int, int]]:
    """The order-keeping pairs of positions of the largest total score: among the pairs scored (each above 0), a run
    whose positions increase on both sides. Of runs of one total, the one whose last pair comes first. The work goes with
    the pairs scored, not with the positions there are: ends holds, by the translation position a run ends at, the
    best run of each, kept so that both positions and totals increase."""
    pairs = sorted(scores, key=lambda at: (at[0], -at[1]))  # one source position's pairs never follow each other
    ends: list[int] = []
    totals: list[float] = []
    last: list[int] = []  # the pair each run of ends ends with
    back: list[int] = []
    for k, (a, b) in enumerate(pairs):
        at = bisect.bisect_left(ends, b)
        total = scores[(a, b)] + (totals[at - 1] if at else 0.0)
        back.append(last[at - 1] if at else -1)
        if at < len(ends) and ends[at] == b and totals[at] >= total:
            continue
        if at and totals[at - 1] >= total:
            continue
        past = at
        while past < len(ends) and totals[past] <= total:
            past += 1
        ends[at:past], totals[at:past], last[at:past] = [b], [total], [k]
    chain: list[tuple[int, int]] = []
    k = last[-1] if last else -1
    while k >= 0:
        chain.append(pairs[k])
        k = back[k]
    return chain[::-1]


def _region(
    seq_s: Sequence[BlockIndex],
    seq_t: Sequence[BlockIndex],
    row: Scores,
    col: Scores,
    torn: tuple[set[BlockIndex], set[BlockIndex]],
) -> list[Bundle]:
    """The bundles of the blocks between two anchors: token pairs that clear the floor and the margin, in order, and
    a group between two of them. A block labels tear never pairs and ends in a group."""
    at_t = {j: b for b, j in enumerate(seq_t)}
    scores: dict[tuple[int, int], float] = {}
    for a, i in enumerate(seq_s):
        if i in torn[0]:
            continue
        for j, value in row.get(i, {}).items():
            b = at_t.get(j)
            if b is None or j in torn[1] or not _at_least(value, FLOOR):
                continue
            scores[(a, b)] = value
    kept = [(a, b) for a, b in _monotone(scores) if _clear(seq_s[a], seq_t[b], scores[(a, b)], row, col)]
    out: list[Bundle] = []
    marks = [(-1, -1), *kept, (len(seq_s), len(seq_t))]
    for (a0, b0), (a1, b1) in zip(marks, marks[1:], strict=False):
        run_s, run_t = tuple(seq_s[a0 + 1 : a1]), tuple(seq_t[b0 + 1 : b1])
        if run_s or run_t:
            out.append(Bundle("group", "between", run_s, run_t))
        if a1 < len(seq_s):
            out.append(Bundle("block", "tokens", (seq_s[a1],), (seq_t[b1],)))
    return out


def _strayed(
    sequence: Sequence[Bundle],
    source: Sequence[Block],
    translation: Sequence[Block],
    scores: tuple[Scores, Scores],
    torn: tuple[set[BlockIndex], set[BlockIndex]],
) -> list[Link]:
    """The environments left in groups that clear the floor and the margin with one left in another place: a figure TeX
    or the translator put elsewhere, a formula of a section that moved. What an environment holds is mostly in no
    language, so its score stands without the order; a paragraph's does not, and one that moved stays in its group. A
    label of either that names another block speaks against the two."""
    row, col = scores
    where_s, where_t = _labels(source), _labels(translation)
    left_s = {i for b in sequence if b.level == "group" for i in b.source} - torn[0]
    left_t = {j for b in sequence if b.level == "group" for j in b.translation} - torn[1]
    return [
        (i, j)
        for i in sorted(left_s)
        if source[i].kind == "env"
        for j, value in row.get(i, {}).items()
        if j in left_t and _at_least(value, FLOOR) and _clear(i, j, value, row, col)
        if not _names_another(source[i], j, where_t) and not _names_another(translation[j], i, where_s)
    ]


def _without(sequence: Sequence[Bundle], strayed: Sequence[Link]) -> list[Bundle]:
    """sequence without the blocks of strayed, bundles left empty dropped."""
    gone_s, gone_t = {i for i, _ in strayed}, {j for _, j in strayed}
    out: list[Bundle] = []
    for bundle in sequence:
        side_s = tuple(i for i in bundle.source if i not in gone_s)
        side_t = tuple(j for j in bundle.translation if j not in gone_t)
        if side_s or side_t:
            out.append(Bundle(bundle.level, bundle.how, side_s, side_t))
    return out


def _length(block: Block) -> int:
    """How much a block prints, in characters, white space left out; a line's worth is added, so that a word more or
    less in a heading is no change of length."""
    return SHORT + sum(len("".join(line.split())) for line in block.lines)


def _in_step(group: Bundle, source: Sequence[Block], translation: Sequence[Block]) -> list[Bundle]:
    """A group as one group for each block and the one at its place, when nothing says the two sides differ: as many
    blocks on both, of the same kinds in the same order, each as long as its partner by the ratio of the whole group
    (UNEVEN at most between them). The group as it is otherwise. Its blocks are still matched by order alone, so each
    is a group and no pair."""
    links = list(zip(group.source, group.translation, strict=False))
    if len(links) < 2 or len(group.source) != len(group.translation):
        return [group]
    if any(not same_kind(source[i], translation[j]) or source[i].env != translation[j].env for i, j in links):
        return [group]
    long_s, long_t = [_length(source[i]) for i, _ in links], [_length(translation[j]) for _, j in links]
    ratio = sum(long_t) / sum(long_s)
    if any(not 1 / UNEVEN < t / (s * ratio) < UNEVEN for s, t in zip(long_s, long_t, strict=True)):
        return [group]
    return [Bundle(group.level, group.how, (i,), (j,)) for i, j in links]


def _lone(bundle: Bundle) -> bool:
    return bundle.level == "group" and bool(bundle.source) != bool(bundle.translation)


def _absorbs(
    lone: Bundle,
    pair: Bundle,
    held: tuple[Sequence[frozenset[Token]], Sequence[frozenset[Token]]],
    weight: Mapping[Token, float],
) -> bool:
    """Whether a one-to-one pair takes in a group one side alone holds: its block on the other side holds more than
    CONTAIN of one of the group's blocks' weight."""
    if pair.level != "block":
        return False
    if lone.source:
        other = held[1][pair.translation[0]]
        return any(_over(token_rules.held(held[0][x], other, weight), CONTAIN) for x in lone.source)
    other = held[0][pair.source[0]]
    return any(_over(token_rules.held(held[1][x], other, weight), CONTAIN) for x in lone.translation)


def _absorb(
    bundles: Sequence[Bundle],
    held: tuple[Sequence[frozenset[Token]], Sequence[frozenset[Token]]],
    weight: Mapping[Token, float],
) -> list[Bundle]:
    """A group one side alone holds joins a one-to-one pair beside it (the one before it first) when the pair's
    block on the other side holds more than CONTAIN of one of its blocks' weight: the rest of a paragraph the other
    language split. Then neighbouring groups are one group. One pass each, so the work is linear."""
    joined: list[Bundle] = []
    k = 0
    while k < len(bundles):
        piece = bundles[k]
        if _lone(piece):
            if joined and _absorbs(piece, joined[-1], held, weight):
                last = joined[-1]
                joined[-1] = Bundle(
                    "group", "between", last.source + piece.source, last.translation + piece.translation
                )
                k += 1
                continue
            if k + 1 < len(bundles) and _absorbs(piece, bundles[k + 1], held, weight):
                after = bundles[k + 1]
                joined.append(
                    Bundle("group", "between", piece.source + after.source, piece.translation + after.translation)
                )
                k += 2
                continue
        joined.append(piece)
        k += 1
    out: list[Bundle] = []
    run_s: list[BlockIndex] = []
    run_t: list[BlockIndex] = []
    for piece in [*joined, None]:
        if piece is not None and piece.level == "group":
            run_s.extend(piece.source)
            run_t.extend(piece.translation)
            continue
        if run_s or run_t:
            out.append(Bundle("group", "between", tuple(run_s), tuple(run_t)))
            run_s, run_t = [], []
        if piece is not None:
            out.append(piece)
    return out


def _bags(blocks: Sequence[Block], held: Sequence[frozenset[Token]]) -> dict[BlockIndex, frozenset[Token]]:
    """What every heading of a document is scored by (under)."""
    return {BlockIndex(k): under(blocks, held, BlockIndex(k)) for k, b in enumerate(blocks) if b.kind == "heading"}


def _texts(blocks: Sequence[Block], held: Sequence[frozenset[Token]]) -> dict[BlockIndex, frozenset[Token]]:
    """What every block that is no heading is scored by: what it holds."""
    return {BlockIndex(k): held[k] for k, block in enumerate(blocks) if block.kind != "heading"}


def align(source: Sequence[Block], translation: Sequence[Block], partial: bool) -> Alignment:
    """The bundles of two documents' blocks (spec §3 묶는 순서): the sequence in reading order, then the pairs that
    left it, in the source's order."""
    blocks_s, blocks_t = tuple(source), tuple(translation)
    held_s = [token_rules.tokens_of(b) for b in blocks_s]
    held_t = [token_rules.tokens_of(b) for b in blocks_t]
    weight = token_rules.weights(held_s, held_t)

    labelled, torn_s, torn_t = _label_links(blocks_s, blocks_t)
    floating = {i for i, j in labelled.items() if blocks_s[i].floating or blocks_t[j].floating}
    chain = _longest_chain(sorted((i, j) for i, j in labelled.items() if i not in floating))
    in_chain = set(chain)
    moved = [(i, j) for i, j in sorted(labelled.items()) if (i, j) not in in_chain]
    gone_s, gone_t = {i for i, _ in moved}, {j for _, j in moved}

    def factor(i: BlockIndex, j: BlockIndex) -> float:
        return kind_factor(blocks_s[i], blocks_t[j])

    families = (
        Overlaps(_texts(blocks_s, held_s), _texts(blocks_t, held_t), weight, factor, FLOOR - MARGIN),
        Overlaps(_bags(blocks_s, held_s), _bags(blocks_t, held_t), weight, factor, FLOOR - MARGIN),
    )
    work = Work(PAIR_CELLS)
    sequence: list[Bundle] = []
    row: Scores = {}
    col: Scores = {}
    bounds = [(-1, -1), *chain, (len(blocks_s), len(blocks_t))]
    for (s0, t0), (s1, t1) in zip(bounds, bounds[1:], strict=False):
        if s0 >= 0:
            sequence.append(Bundle("block", "label", (BlockIndex(s0),), (BlockIndex(t0),)))
        seq_s = tuple(BlockIndex(i) for i in range(s0 + 1, s1) if i not in gone_s)
        seq_t = tuple(BlockIndex(j) for j in range(t0 + 1, t1) if j not in gone_t)
        if not seq_s and not seq_t:
            continue
        # A region one side alone holds is one group: nothing to score.
        if seq_s and seq_t and not all(family.score(seq_s, seq_t, row, col, work) for family in families):
            sequence.append(Bundle("section", "limit", seq_s, seq_t))
            continue
        sequence.extend(_region(seq_s, seq_t, row, col, (torn_s, torn_t)))

    strayed = _strayed(sequence, blocks_s, blocks_t, (row, col), (torn_s, torn_t))
    joined = _absorb(_without(sequence, strayed), (held_s, held_t), weight)
    bundles = [part for b in joined for part in (_in_step(b, blocks_s, blocks_t) if b.level == "group" else [b])]
    how_of: dict[Link, How] = {**{link: "label" for link in moved}, **{link: "tokens" for link in strayed}}
    bundles.extend(Bundle("block", how_of[(i, j)], (i,), (j,)) for i, j in sorted(how_of))
    return Alignment(blocks_s, blocks_t, tuple(bundles), partial, Count(len(how_of)))


def _ranges(blocks: Sequence[Block], indices: Sequence[BlockIndex]) -> list[Span]:
    """Line ranges of blocks in reading order, blocks next to each other in one file joined into one range."""
    spans: list[Span] = []
    last = -2
    for k in sorted(set(indices)):
        block = blocks[k]
        if spans and k == last + 1 and spans[-1].file == block.file:
            spans[-1] = Span(block.file, spans[-1].lo, block.hi)
        else:
            spans.append(Span(block.file, block.lo, block.hi))
        last = k
    return spans


def _side(bundle: Bundle, side: Side) -> tuple[BlockIndex, ...]:
    return bundle.source if side == "source" else bundle.translation


def _hits(alignment: Alignment, leaving: Side, blocks: Sequence[BlockIndex]) -> list[int]:
    """The positions of the bundles that hold one of blocks on the leaving side, in order."""
    held_in = alignment.held_in[leaving]
    return sorted({held_in[block] for block in blocks if block in held_in})


def _precision(found: Sequence[Bundle]) -> tuple[Level, PlaceHow]:
    """The least precise level of the bundles found, and their how - mixed when they differ. found is not empty."""
    level: Level = max((b.level for b in found), key=PRECISION.__getitem__)
    hows = {b.how for b in found}
    return level, (found[0].how if len(hows) == 1 else "mixed")


def from_place(alignment: Alignment, leaving: Side, blocks: Sequence[BlockIndex]) -> Place | None:
    """The leaving side of the place of blocks (place_of): blocks themselves - the blocks the request reached, not the
    rest of their bundles (spec §4: from is the leaving block, so leaving from a group's second paragraph puts the
    arrival's head at the height being read) - as line ranges in reading order (RANGES_MAX at most, more past that),
    with place_of's level and how; None for no bundle holding one of them."""
    hit = _hits(alignment, leaving, blocks)
    if not hit:
        return None
    own = alignment.source if leaving == "source" else alignment.translation
    found = [alignment.bundles[k] for k in hit]
    level, how = _precision(found)
    spans = _ranges(own, blocks)
    return Place(level, how, tuple(spans[:RANGES_MAX]), more=len(spans) > RANGES_MAX)


def place_of(alignment: Alignment, leaving: Side, blocks: Sequence[BlockIndex]) -> Place | None:
    """Where blocks of the leaving document stand in the other one; None for no blocks.

    The place covers the other side of every bundle that holds one of the blocks. When that side is empty, the place
    stands after the last line of the other document's block before it (the nearest earlier bundle with blocks on
    that side), or, at the head of the document, before the first line of the block after it."""
    hit = _hits(alignment, leaving, blocks)
    if not hit:
        return None
    other: Side = "translation" if leaving == "source" else "source"
    other_blocks = alignment.translation if leaving == "source" else alignment.source
    found = [alignment.bundles[k] for k in hit]
    level, how = _precision(found)
    spans = _ranges(other_blocks, [x for b in found for x in _side(b, other)])
    if spans:
        return Place(level, how, tuple(spans[:RANGES_MAX]), more=len(spans) > RANGES_MAX)
    first = hit[0]
    for bundle in reversed(alignment.bundles[:first]):
        if indices := _side(bundle, other):
            block = other_blocks[max(indices)]
            return Place(level, how, (), after=Edge(block.file, block.hi))
    for bundle in alignment.bundles[first + 1 :]:
        if indices := _side(bundle, other):
            block = other_blocks[min(indices)]
            return Place(level, how, (), before=Edge(block.file, block.lo))
    return Place(level, how, ())


def blocks_by_level(alignment: Alignment) -> BlockCounts:
    """How many bundles of each level the alignment holds."""
    levels = [b.level for b in alignment.bundles]
    return BlockCounts(Count(levels.count("block")), Count(levels.count("group")), Count(levels.count("section")))
