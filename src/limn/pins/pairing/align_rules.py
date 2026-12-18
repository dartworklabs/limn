"""Aligning two documents' blocks (spec §3 1:1 쌍의 근거, 묶는 순서, 한도) and the place a set of blocks has in the other
document (spec §4 답).

A one-to-one pair needs evidence of its own: a label printed once in each document, or tokens the two blocks share
with no rival in either document close behind. Everything left between two evidenced pairs is a group, matched by
order alone. The order is:

1. label pairs; the longest chain of them in the same order in both documents anchors the rest, and the others
   (floating environments, label pairs that cross the chain) are pairs that leave the order;
2. headings without a label of their own, by what lies under them;
3. the blocks between two anchors, by the order-keeping pairs of the largest total score that clear the floor and
   the margin;
4. what lies between two pairs is one group;
5. a group one side alone holds, beside a pair whose other block holds more than half of it, joins that pair.

The work is bounded: a region whose two sides multiply past REGION_CELLS is not aligned (a section), and once the
work spent would pass PAIR_CELLS, every later region is a section. The work counts the cells of each region aligned
and every score computed: the scores of a region's blocks against the whole other document (their rivals), and the
scores of headings by what lies under them. Scores are computed only for the regions aligned, so a document of any
size costs at most PAIR_CELLS units of scoring past the linear reading of its tokens.
"""

from __future__ import annotations

import bisect
from collections.abc import Iterable, Mapping, Sequence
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

FLOOR = 0.34  # the share of shared weight a token pair needs
MARGIN = 0.10  # how far the best rival in either document must stay behind, more than this
CONTAIN = 0.50  # the share of a lone block's weight a neighbouring pair's other block must hold, more than this
OTHER_ENV = 0.5  # the factor on the score of two environments of other names
REGION_CELLS = 250_000  # the most cells (source blocks times translation blocks) one region is aligned in
PAIR_CELLS = 4_000_000  # the most work one pair is aligned in: region cells and the scores computed (see above)
RANGES_MAX = 8  # the most line ranges a place answers
# Scores are compared rounded, so that 17/50 is the floor and 0.60 - 0.50 is the margin, not a float a hair off.
DIGITS = 9
LABEL = "L:"
PRECISION: Mapping[Level, float] = {"block": 0.0, "group": 1.0, "section": 2.0}

# Scores of one block against the blocks of the other document it shares anything with: block -> other -> score.
Scores: TypeAlias = dict[BlockIndex, dict[BlockIndex, float]]
Link: TypeAlias = tuple[BlockIndex, BlockIndex]


def same_kind(a: Block, b: Block) -> bool:
    """Whether two blocks may pair: two headings of one level, two environments, or two runs of text (a paragraph
    and a list item are both text)."""
    if a.kind == "heading" or b.kind == "heading":
        return a.kind == b.kind and a.level == b.level
    if a.kind == "env" or b.kind == "env":
        return a.kind == b.kind
    return True


def block_score(
    a: Block, b: Block, a_tokens: frozenset[Token], b_tokens: frozenset[Token], weight: Mapping[Token, float]
) -> float:
    """The score of two blocks holding a_tokens and b_tokens: 0 for blocks of other kinds, halved for two
    environments of other names."""
    if not same_kind(a, b):
        return 0.0
    shared = token_rules.score(a_tokens, b_tokens, weight)
    return shared * OTHER_ENV if a.kind == "env" and a.env != b.env else shared


def under(blocks: Sequence[Block], held: Sequence[frozenset[Token]], head: BlockIndex) -> frozenset[Token]:
    """What lies under a heading: what every block holds down to the next heading of its level or above."""
    level = blocks[head].level
    bag: set[Token] = set()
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


def _holders(held: Sequence[frozenset[Token]], weight: Mapping[Token, float]) -> dict[Token, list[BlockIndex]]:
    """The blocks of one document that hold each token both documents hold."""
    holders: dict[Token, list[BlockIndex]] = {}
    for k, tokens in enumerate(held):
        for token in tokens:
            if token in weight:
                holders.setdefault(token, []).append(BlockIndex(k))
    return holders


def _reach(tokens: frozenset[Token], holders: Mapping[Token, Sequence[BlockIndex]]) -> int:
    """How many blocks of the other document a block holding tokens is scored against, at most: the work of its
    rivals, known before any score is computed."""
    return sum(len(holders.get(token, ())) for token in tokens)


def _against(
    block: Block,
    tokens: frozenset[Token],
    total: float,
    others: Sequence[Block],
    others_total: Sequence[float],
    holders: Mapping[Token, Sequence[BlockIndex]],
    weight: Mapping[Token, float],
) -> dict[BlockIndex, float]:
    """Every score above 0 of one block against the blocks of the whole other document: its rivals. The shared
    weight is summed along the shared tokens, so the work is _reach exactly, whatever the blocks hold; total and
    others_total are the blocks' weights, so a score is shared / (total + other total - shared), the score of
    block_score."""
    shared: dict[BlockIndex, float] = {}
    for token in tokens:
        for k in holders.get(token, ()):
            shared[k] = shared.get(k, 0.0) + weight[token]
    found: dict[BlockIndex, float] = {}
    for k, both in shared.items():
        other = others[k]
        if not same_kind(block, other):
            continue
        union = total + others_total[k] - both
        value = both / union if union > 0 else 0.0
        if block.kind == "env" and block.env != other.env:
            value *= OTHER_ENV
        if value > 0:
            found[k] = value
    return found


def _weight_of(held: Sequence[frozenset[Token]], weight: Mapping[Token, float]) -> list[float]:
    """The weight every block holds."""
    return [sum(weight.get(token, 0.0) for token in tokens) for tokens in held]


def _clear(i: BlockIndex, j: BlockIndex, value: float, row: Scores, col: Scores) -> bool:
    """Whether a pair's score stays more than MARGIN ahead of every other score either block has."""
    rival = max(
        max((s for k, s in row.get(i, {}).items() if k != j), default=0.0),
        max((s for k, s in col.get(j, {}).items() if k != i), default=0.0),
    )
    return _over(value - rival, MARGIN)


def _monotone(scores: Mapping[tuple[int, int], float], n: int, m: int) -> list[tuple[int, int]]:
    """The order-keeping pairs of positions (0..n-1, 0..m-1) of the largest total score."""
    if not scores:
        return []
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    step = [[0] * (m + 1) for _ in range(n + 1)]
    for a in range(1, n + 1):
        for b in range(1, m + 1):
            value, move = best[a - 1][b], 1
            if best[a][b - 1] > value:
                value, move = best[a][b - 1], 2
            here = scores.get((a - 1, b - 1))
            if here is not None and best[a - 1][b - 1] + here > value:
                value, move = best[a - 1][b - 1] + here, 3
            best[a][b], step[a][b] = value, move
    pairs: list[tuple[int, int]] = []
    a, b = n, m
    while a and b:
        if step[a][b] == 3:
            pairs.append((a - 1, b - 1))
            a, b = a - 1, b - 1
        elif step[a][b] == 1:
            a -= 1
        else:
            b -= 1
    return pairs[::-1]


def _under_sizes(blocks: Sequence[Block], held: Sequence[frozenset[Token]]) -> list[int]:
    """For every heading, how many tokens (counted per block) lie under it: the work of its bag, known before any bag
    is built. One pass with a stack of open headings."""
    ends: dict[int, int] = {}
    open_heads: list[int] = []
    for k, block in enumerate(blocks):
        if block.kind != "heading":
            continue
        while open_heads:
            top = blocks[open_heads[-1]].level
            if top is not None and block.level is not None and block.level > top:
                break
            ends[open_heads.pop()] = k
        open_heads.append(k)
    for k in open_heads:
        ends[k] = len(blocks)
    prefix = [0]
    for tokens in held:
        prefix.append(prefix[-1] + len(tokens))
    return [prefix[ends[k]] - prefix[k + 1] for k in sorted(ends)]


def _heading_work(
    source: Sequence[Block],
    translation: Sequence[Block],
    held: tuple[Sequence[frozenset[Token]], Sequence[frozenset[Token]]],
) -> tuple[int, int]:
    """The cells of the heading alignment (headings of one side times the other) and its work: building every bag,
    and scoring every heading against every heading of the other document."""
    sizes_s = _under_sizes(source, held[0])
    sizes_t = _under_sizes(translation, held[1])
    cells = len(sizes_s) * len(sizes_t)
    bags_s, bags_t = sum(sizes_s), sum(sizes_t)
    return cells, cells + bags_s + bags_t + len(sizes_t) * bags_s + len(sizes_s) * bags_t


def _heading_pairs(
    source: Sequence[Block],
    translation: Sequence[Block],
    held: tuple[Sequence[frozenset[Token]], Sequence[frozenset[Token]]],
    weight: Mapping[Token, float],
    taken: tuple[Iterable[BlockIndex], Iterable[BlockIndex]],
    chain: Sequence[Link],
) -> list[Link]:
    """Headings without a label pair, paired by what lies under them: the order-keeping pairs of the largest total
    score that clear the floor and the margin against every heading of either document, and agree in order with the
    chain. The caller keeps its work within the limits (_heading_work)."""
    all_s = [BlockIndex(i) for i, b in enumerate(source) if b.kind == "heading"]
    all_t = [BlockIndex(j) for j, b in enumerate(translation) if b.kind == "heading"]
    bag_s = {i: under(source, held[0], i) for i in all_s}
    bag_t = {j: under(translation, held[1], j) for j in all_t}
    row: Scores = {}
    col: Scores = {}
    for i in all_s:
        for j in all_t:
            value = block_score(source[i], translation[j], bag_s[i], bag_t[j], weight)
            if value > 0:
                row.setdefault(i, {})[j] = value
                col.setdefault(j, {})[i] = value
    taken_s, taken_t = set(taken[0]), set(taken[1])
    heads_s = [i for i in all_s if i not in taken_s]
    heads_t = [j for j in all_t if j not in taken_t]
    scores = {
        (a, b): value
        for a, i in enumerate(heads_s)
        for b, j in enumerate(heads_t)
        if _at_least(value := row.get(i, {}).get(j, 0.0), FLOOR)
    }
    # A heading pair agrees with the chain when as many anchors stand before it on both sides: the chain increases on
    # both sides and holds neither heading, so that is every anchor on the same side of both.
    chain_s = [x for x, _ in chain]
    chain_t = [y for _, y in chain]
    found: list[Link] = []
    for a, b in _monotone(scores, len(heads_s), len(heads_t)):
        i, j = heads_s[a], heads_t[b]
        agrees = bisect.bisect_left(chain_s, i) == bisect.bisect_left(chain_t, j)
        if agrees and _clear(i, j, scores[(a, b)], row, col):
            found.append((i, j))
    return found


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
            if b is not None and j not in torn[1] and _at_least(value, FLOOR):
                scores[(a, b)] = value
    kept = [
        (a, b)
        for a, b in _monotone(scores, len(seq_s), len(seq_t))
        if _clear(seq_s[a], seq_t[b], scores[(a, b)], row, col)
    ]
    out: list[Bundle] = []
    marks = [(-1, -1), *kept, (len(seq_s), len(seq_t))]
    for (a0, b0), (a1, b1) in zip(marks, marks[1:], strict=False):
        run_s, run_t = tuple(seq_s[a0 + 1 : a1]), tuple(seq_t[b0 + 1 : b1])
        if run_s or run_t:
            out.append(Bundle("group", "between", run_s, run_t))
        if a1 < len(seq_s):
            out.append(Bundle("block", "tokens", (seq_s[a1],), (seq_t[b1],)))
    return out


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


def align(source: Sequence[Block], translation: Sequence[Block], partial: bool) -> Alignment:
    """The bundles of two documents' blocks (spec §3 묶는 순서): the sequence in reading order, then the label pairs
    that left it, in the source's order."""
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

    spent = 0
    heads: list[Link] = []
    head_cells, head_work = _heading_work(blocks_s, blocks_t, (held_s, held_t))
    if head_cells <= REGION_CELLS and head_work <= PAIR_CELLS:
        spent += head_work
        heads = _heading_pairs(
            blocks_s,
            blocks_t,
            (held_s, held_t),
            weight,
            (set(labelled) | torn_s, set(labelled.values()) | torn_t),
            chain,
        )
    how_of: dict[Link, How] = {**{link: "tokens" for link in heads}, **{link: "label" for link in chain}}
    anchors = sorted(how_of)
    holders_s, holders_t = _holders(held_s, weight), _holders(held_t, weight)
    total_s, total_t = _weight_of(held_s, weight), _weight_of(held_t, weight)

    sequence: list[Bundle] = []
    over = False
    bounds = [(-1, -1), *anchors, (len(blocks_s), len(blocks_t))]
    for (s0, t0), (s1, t1) in zip(bounds, bounds[1:], strict=False):
        if s0 >= 0:
            sequence.append(
                Bundle("block", how_of[(BlockIndex(s0), BlockIndex(t0))], (BlockIndex(s0),), (BlockIndex(t0),))
            )
        seq_s = tuple(BlockIndex(i) for i in range(s0 + 1, s1) if i not in gone_s)
        seq_t = tuple(BlockIndex(j) for j in range(t0 + 1, t1) if j not in gone_t)
        if not seq_s and not seq_t:
            continue
        cells = len(seq_s) * len(seq_t)
        if cells > REGION_CELLS:
            sequence.append(Bundle("section", "limit", seq_s, seq_t))
            continue
        work = 0
        if seq_s and seq_t:  # a region one side alone holds is one group: nothing to score
            work = cells + sum(_reach(held_s[i], holders_t) for i in seq_s)
            work += sum(_reach(held_t[j], holders_s) for j in seq_t)
        if over or spent + work > PAIR_CELLS:
            over = True
            sequence.append(Bundle("section", "limit", seq_s, seq_t))
            continue
        spent += work
        row: Scores = {}
        col: Scores = {}
        if seq_s and seq_t:
            row = {i: _against(blocks_s[i], held_s[i], total_s[i], blocks_t, total_t, holders_t, weight) for i in seq_s}
            col = {j: _against(blocks_t[j], held_t[j], total_t[j], blocks_s, total_s, holders_s, weight) for j in seq_t}
        sequence.extend(_region(seq_s, seq_t, row, col, (torn_s, torn_t)))

    bundles = _absorb(sequence, (held_s, held_t), weight)
    bundles.extend(Bundle("block", "label", (i,), (j,)) for i, j in moved)
    return Alignment(blocks_s, blocks_t, tuple(bundles), partial, Count(len(moved)))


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
    wanted = set(blocks)
    return [k for k, bundle in enumerate(alignment.bundles) if wanted.intersection(_side(bundle, leaving))]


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
