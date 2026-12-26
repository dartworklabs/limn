"""Where a set of blocks of one document stands in the other (spec §4 답: ranges, more, after, before, level, how)."""

from limn.pins.pairing.align_rules import RANGES_MAX, from_place, place_of
from limn.pins.pairing.model import (
    Alignment,
    Block,
    BlockIndex,
    Bundle,
    Edge,
    FileRel,
    How,
    Level,
    LineNo,
    Place,
    SourceLine,
    Span,
)


def blocks(*where: tuple[str, int]) -> tuple[Block, ...]:
    """Paragraph blocks of two lines each, at (file, first line)."""
    return tuple(
        Block(FileRel(file), LineNo(lo), LineNo(lo + 1), "para", None, None, False, (SourceLine("a"), SourceLine("b")))
        for file, lo in where
    )


def bundle(level: Level, how: How, source: tuple[int, ...], translation: tuple[int, ...]) -> Bundle:
    return Bundle(level, how, tuple(BlockIndex(i) for i in source), tuple(BlockIndex(j) for j in translation))


def alignment(source: tuple[Block, ...], translation: tuple[Block, ...], *bundles: Bundle) -> Alignment:
    return Alignment(source, translation, bundles, partial=False)


def at(*indices: int) -> tuple[BlockIndex, ...]:
    return tuple(BlockIndex(i) for i in indices)


def span(file: str, lo: int, hi: int) -> Span:
    return Span(FileRel(file), LineNo(lo), LineNo(hi))


def one_file(n: int, file: str = "doc.tex") -> tuple[Block, ...]:
    return blocks(*((file, 1 + 3 * k) for k in range(n)))


def test_adjacent_blocks_of_one_file_join_into_one_range():
    source, translation = one_file(3), one_file(3)
    pairs = alignment(source, translation, *(bundle("block", "tokens", (k,), (k,)) for k in range(3)))
    assert place_of(pairs, "source", at(0, 1, 2)) == Place("block", "tokens", (span("doc.tex", 1, 8),))
    assert place_of(pairs, "source", at(0, 2)) == Place(
        "block", "tokens", (span("doc.tex", 1, 2), span("doc.tex", 7, 8))
    )
    assert place_of(pairs, "source", at()) is None


def test_a_place_over_several_files_lists_them_in_reading_order():
    source = one_file(3)
    translation = blocks(("main.tex", 10), ("sec/a.tex", 1), ("sec/a.tex", 4), ("main.tex", 12))
    pairs = alignment(
        source,
        translation,
        bundle("group", "between", (0, 1), (0, 1, 2)),
        bundle("block", "tokens", (2,), (3,)),
    )
    assert place_of(pairs, "source", at(0, 2)) == Place(
        "group",
        "mixed",
        (span("main.tex", 10, 11), span("sec/a.tex", 1, 5), span("main.tex", 12, 13)),
    )


def test_more_than_eight_ranges_answer_eight_and_more():
    n = 2 * RANGES_MAX + 2
    source = one_file(n)
    translation = one_file(n)
    pairs = alignment(source, translation, *(bundle("block", "label", (k,), (k,)) for k in range(n)))
    every_other = at(*range(0, n, 2))
    place = place_of(pairs, "source", every_other)
    assert place is not None
    assert place.more is True
    assert place.ranges == tuple(span("doc.tex", 1 + 6 * k, 2 + 6 * k) for k in range(RANGES_MAX))
    exactly = place_of(pairs, "source", at(*range(0, 2 * RANGES_MAX, 2)))
    assert exactly is not None
    assert (len(exactly.ranges), exactly.more) == (RANGES_MAX, False)


def test_the_level_is_the_least_precise_and_how_is_mixed_when_they_differ():
    source, translation = one_file(4), one_file(4)
    pairs = alignment(
        source,
        translation,
        bundle("block", "label", (0,), (0,)),
        bundle("block", "tokens", (1,), (1,)),
        bundle("group", "between", (2,), (2,)),
        bundle("section", "limit", (3,), (3,)),
    )

    def level_how(*indices: int) -> tuple[str, str]:
        place = place_of(pairs, "source", at(*indices))
        assert place is not None
        return place.level, place.how

    assert level_how(0) == ("block", "label")
    assert level_how(0, 1) == ("block", "mixed")
    assert level_how(1, 2) == ("group", "mixed")
    assert level_how(2) == ("group", "between")
    assert level_how(0, 3) == ("section", "mixed")
    assert level_how(3) == ("section", "limit")


def test_an_empty_side_answers_after_the_block_before_it():
    source = one_file(3)
    translation = blocks(("main.tex", 1), ("sec/b.tex", 20))
    pairs = alignment(
        source,
        translation,
        bundle("block", "tokens", (0,), (0,)),
        bundle("group", "between", (1,), ()),
        bundle("block", "tokens", (2,), (1,)),
    )
    assert place_of(pairs, "source", at(1)) == Place("group", "between", (), after=Edge(FileRel("main.tex"), LineNo(2)))


def test_an_empty_side_at_the_head_of_the_document_answers_before():
    source = one_file(2)
    translation = blocks(("sec/a.tex", 5))
    pairs = alignment(
        source,
        translation,
        bundle("group", "between", (0,), ()),
        bundle("block", "tokens", (1,), (0,)),
    )
    assert place_of(pairs, "source", at(0)) == Place(
        "group", "between", (), before=Edge(FileRel("sec/a.tex"), LineNo(5))
    )


def test_an_empty_side_stands_right_beside_a_group():
    """After the last block of the group before it, or before the first of the group after it."""
    source, translation = one_file(2), one_file(2)
    after = alignment(
        source, translation, bundle("group", "between", (0,), (0, 1)), bundle("group", "between", (1,), ())
    )
    before = alignment(
        source, translation, bundle("group", "between", (0,), ()), bundle("group", "between", (1,), (0, 1))
    )
    doc = FileRel("doc.tex")
    assert place_of(after, "source", at(1)) == Place("group", "between", (), after=Edge(doc, LineNo(5)))
    assert place_of(before, "source", at(0)) == Place("group", "between", (), before=Edge(doc, LineNo(1)))


def test_the_rule_is_the_same_from_either_side():
    left = one_file(4, "kr.tex")
    right = one_file(3, "en.tex")
    forward = alignment(
        left,
        right,
        bundle("group", "between", (0,), ()),
        bundle("block", "tokens", (1,), (0,)),
        bundle("group", "between", (2,), ()),
        bundle("block", "label", (3,), (1,)),
        bundle("group", "between", (), (2,)),
    )
    backward = alignment(
        right,
        left,
        *(Bundle(b.level, b.how, b.translation, b.source) for b in forward.bundles),
    )
    for k in range(4):
        assert place_of(forward, "source", at(k)) == place_of(backward, "translation", at(k))
    for k in range(3):
        assert place_of(forward, "translation", at(k)) == place_of(backward, "source", at(k))
    assert place_of(forward, "source", at(0)) == Place(
        "group", "between", (), before=Edge(FileRel("en.tex"), LineNo(1))
    )
    assert place_of(forward, "source", at(2)) == Place("group", "between", (), after=Edge(FileRel("en.tex"), LineNo(2)))
    assert place_of(forward, "translation", at(2)) == Place(
        "group", "between", (), after=Edge(FileRel("kr.tex"), LineNo(11))
    )


def test_the_leaving_side_is_the_blocks_asked_with_the_level_of_their_bundles():
    """Spec §4: from is the leaving block - the one the request reached - not the whole leaving side of its bundle,
    so leaving from a group's second paragraph puts the arrival's head at the height being read."""
    source, translation = one_file(3), one_file(1)
    pairs = alignment(source, translation, bundle("group", "between", (0, 1, 2), (0,)))
    assert from_place(pairs, "source", at(1)) == Place("group", "between", (span("doc.tex", 4, 5),))
    assert from_place(pairs, "source", at(1, 2)) == Place("group", "between", (span("doc.tex", 4, 8),))
    assert from_place(pairs, "source", at()) is None
