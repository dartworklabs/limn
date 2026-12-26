"""The made-up paper pair (tests/data/pair-corpus/made-up): every one-to-one pair is one a person holds true, also after
a one-sided change of the translation, and the alignment keeps the properties spec §검증 names."""

import json
from collections.abc import Iterator
from functools import cache
from pathlib import Path

import pytest

from limn.pins.pairing.align_rules import FLOOR, MARGIN, under
from limn.pins.pairing.model import Alignment, Block, BlockIndex, Bundle, Token
from limn.pins.pairing.tests.cases import align_texts, block_pairs, block_score, blocks_of_text, perturbations
from limn.pins.pairing.token_rules import tokens_of, weights

CORPUS = Path(__file__).resolve().parents[5] / "tests" / "data" / "pair-corpus" / "made-up"


@cache
def texts() -> tuple[str, str]:
    """The source and the translation of the made-up pair."""
    return (CORPUS / "paper_kr.tex").read_text(encoding="utf-8"), (CORPUS / "paper_en.tex").read_text(encoding="utf-8")


@cache
def expected() -> tuple[set[tuple[int, int]], list[tuple[tuple[int, ...], tuple[int, ...]]]]:
    """The pairs and the groups a person holds true (expected.json)."""
    data = json.loads((CORPUS / "expected.json").read_text(encoding="utf-8"))
    return {(s, t) for s, t in data["pairs"]}, [(tuple(s), tuple(t)) for s, t in data["groups"]]


@cache
def made_up() -> Alignment:
    """The alignment of the made-up pair."""
    source, translation = texts()
    return align_texts(source, translation)


@cache
def changed() -> tuple[tuple[str, str, Alignment], ...]:
    """Every one-sided change of the translation (cases.perturbations), with the alignment it gets."""
    source, translation = texts()
    return tuple((name, text, align_texts(source, text)) for name, text in perturbations(translation))


def text_of(block: Block) -> str:
    """A block's lines as one text, the key a block keeps across a change of the other blocks."""
    return "\n".join(block.lines)


def all_alignments() -> Iterator[Alignment]:
    """The made-up pair's alignment and the alignment of every one-sided change."""
    yield made_up()
    for _name, _text, alignment in changed():
        yield alignment


def test_the_expected_pairs_and_groups_cover_every_block_once():
    pairs, groups = expected()
    alignment = made_up()
    source = [s for s, _t in pairs] + [s for side, _t in groups for s in side]
    translation = [t for _s, t in pairs] + [t for _s, side in groups for t in side]
    assert sorted(source) == list(range(len(alignment.source)))
    assert sorted(translation) == list(range(len(alignment.translation)))


def test_every_pair_is_one_a_person_holds_true():
    pairs, _groups = expected()
    assert block_pairs(made_up()) <= pairs


def test_a_one_sided_change_makes_no_wrong_pair():
    """A pair after a change is right when it joins the blocks the truth joins (a pair, or a block of a group with a
    block of that group: the half of a paragraph the translation split), or joins a source block to a piece of its own
    translation that the change made (half of a split, a merged pair): never to another paragraph. Pairs the
    unchanged alignment makes are lost at most two per run, around the place that changed."""
    pairs, groups = expected()
    alignment = made_up()
    source, translation = alignment.source, alignment.translation
    truth: dict[str, set[str]] = {text_of(source[s]): {text_of(translation[t])} for s, t in pairs}
    for side_s, side_t in groups:
        for s in side_s:
            truth[text_of(source[s])] = {text_of(translation[t]) for t in side_t}
    known = {text_of(b) for b in translation}
    before = {(text_of(source[s]), text_of(translation[t])) for s, t in block_pairs(alignment)}
    assert len(changed()) > 50
    for name, _text, after in changed():
        made = {(text_of(after.source[s]), text_of(after.translation[t])) for s, t in block_pairs(after)}
        for s, t in made:
            true = truth.get(s, set())
            if t in known:
                assert t in true, (name, s, t)
            else:
                assert any(t in x or x in t for x in true), (name, s, t)
        lost = {s for s, _t in before} - {s for s, _t in made}
        assert len(lost) <= 2, (name, sorted(lost))


@pytest.mark.parametrize("side", [0, 1])
def test_a_document_aligned_with_itself_pairs_every_evidenced_block(side):
    """A block is evidenced when it holds a label printed once in its document, or when what it holds scores with
    itself more than the margin above its best rival. Aligned with itself, every evidenced block pairs with itself."""
    text = texts()[side]
    blocks = blocks_of_text(text)
    alignment = align_texts(text, text)
    held = [tokens_of(b) for b in blocks]
    weight = weights(held, held)
    labels = [t for bag in held for t in bag if t.startswith("L:")]
    evidenced: set[int] = set()
    for i, block in enumerate(blocks):
        if any(t.startswith("L:") and labels.count(t) == 1 for t in held[i]):
            evidenced.add(i)
            continue
        own = block_score(block, block, held[i], held[i], weight)
        rival = max(
            (block_score(block, o, held[i], held[k], weight) for k, o in enumerate(blocks) if k != i), default=0
        )
        if own >= FLOOR and round(own - rival, 9) > MARGIN:
            evidenced.add(i)
    assert len(evidenced) > len(blocks) // 2
    assert {(i, i) for i in evidenced} <= block_pairs(alignment)
    assert all(s == t for s, t in block_pairs(alignment))


def sequence(alignment: Alignment) -> tuple[list[Bundle], list[Bundle]]:
    """The bundles in reading order and the label pairs set aside after them (model.Alignment.bundles)."""
    bundles = list(alignment.bundles)
    for cut in range(len(bundles), -1, -1):
        if in_order(bundles[:cut]) and all(b.level == "block" and b.how == "label" for b in bundles[cut:]):
            return bundles[:cut], bundles[cut:]
    raise AssertionError("no reading-order prefix followed by label pairs only")


def in_order(bundles: list[Bundle]) -> bool:
    """Whether both sides of bundles rise strictly in reading order, empty sides left out."""
    for side in ("source", "translation"):
        seen = [i for b in bundles for i in getattr(b, side)]
        if seen != sorted(seen) or len(set(seen)) != len(seen):
            return False
    return True


def test_bundles_keep_reading_order_except_floats_and_crossed_labels():
    for alignment in all_alignments():
        ordered, aside = sequence(alignment)
        assert in_order(ordered)
        for bundle in aside:
            (s,) = bundle.source
            (t,) = bundle.translation
            assert bundle.how == "label"
            if alignment is made_up():
                assert alignment.source[s].floating and alignment.translation[t].floating
    _ordered, aside = sequence(made_up())
    assert len(aside) == 3


def family(block: Block) -> tuple[str, int | None]:
    """What two blocks must share to pair: text (a paragraph or an item), an environment, or a heading of one level."""
    if block.kind in ("para", "item"):
        return "text", None
    return block.kind, block.level


def test_paired_blocks_are_of_one_kind():
    for alignment in all_alignments():
        for s, t in block_pairs(alignment):
            assert family(alignment.source[s]) == family(alignment.translation[t])


def test_every_block_is_in_one_bundle():
    for alignment in all_alignments():
        for side in ("source", "translation"):
            seen = sorted(i for b in alignment.bundles for i in getattr(b, side))
            assert seen == list(range(len(getattr(alignment, side))))


def clears(own: float, rivals: list[float]) -> bool:
    """Whether a score reaches the floor and its best rival stays more than the margin behind."""
    return own >= FLOOR and round(own - max(rivals, default=0.0), 9) > MARGIN


def label_once(
    alignment: Alignment, s: int, t: int, held: tuple[list[frozenset[Token]], list[frozenset[Token]]]
) -> bool:
    """Whether source block s and translation block t share a label each document prints once."""
    source, translation = held
    shared = {x for x in source[s] & translation[t] if x.startswith("L:")}
    return any(sum(x in bag for bag in source) == 1 and sum(x in bag for bag in translation) == 1 for x in shared)


def evidenced_by_tokens(alignment: Alignment, s: int, t: int) -> bool:
    """Whether source block s and translation block t clear the floor and the margin against every rival in either
    document: by what each holds, or, for two headings, by what lies under each against every heading of their level."""
    source, translation = alignment.source, alignment.translation
    held_s = [tokens_of(b) for b in source]
    held_t = [tokens_of(b) for b in translation]
    weight = weights(held_s, held_t)
    own = block_score(source[s], translation[t], held_s[s], held_t[t], weight)
    rivals = [block_score(source[s], translation[j], held_s[s], held_t[j], weight) for j in range(len(translation))]
    rivals = [r for j, r in enumerate(rivals) if j != t]
    rivals += [
        block_score(source[i], translation[t], held_s[i], held_t[t], weight) for i in range(len(source)) if i != s
    ]
    if clears(own, rivals):
        return True
    a, b = source[s], translation[t]
    if not a.kind == b.kind == "heading":
        return False
    bag_s = {i: under(source, held_s, BlockIndex(i)) for i, x in enumerate(source) if x.kind == "heading"}
    bag_t = {j: under(translation, held_t, BlockIndex(j)) for j, x in enumerate(translation) if x.kind == "heading"}
    own = block_score(a, b, bag_s[s], bag_t[t], weight)
    rivals = [block_score(a, translation[j], bag_s[s], bag, weight) for j, bag in bag_t.items() if j != t]
    rivals += [block_score(source[i], b, bag, bag_t[t], weight) for i, bag in bag_s.items() if i != s]
    return clears(own, rivals)


def test_every_pair_has_a_label_or_clears_the_floor_and_margin():
    for alignment in all_alignments():
        held = ([tokens_of(b) for b in alignment.source], [tokens_of(b) for b in alignment.translation])
        for bundle in alignment.bundles:
            if bundle.level != "block":
                continue
            (s,) = bundle.source
            (t,) = bundle.translation
            if bundle.how == "label":
                assert label_once(alignment, s, t, held)
            else:
                assert bundle.how == "tokens"
                assert evidenced_by_tokens(alignment, s, t), (s, t)
