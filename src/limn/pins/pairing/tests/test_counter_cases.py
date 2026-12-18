"""The counter-examples of the design review: no one-to-one pair joins two blocks that are not each other's translation.

Each case is a made-up source and translation with the true pairs written down (cases.CASES). The alignment may leave
a true pair in a group; it may never make a pair outside the truth. A paragraph the translation splits in two is fixed
apart (cases.HALVES): a group when the rest holds what the source holds, a pair with one half when it holds nothing
(spec §3, remaining limit 1).
"""

import pytest

from limn.pins.pairing.tests.cases import CASES, HALVES, align_texts, block_pairs


def wrong_pairs(name: str) -> set[tuple[int, int]]:
    """The one-to-one pairs the alignment makes for a case that are not in its truth."""
    case = CASES[name]
    return {pair for pair in block_pairs(align_texts(case.source, case.translation)) if pair not in case.truth.items()}


def test_two_unevidenced_paragraphs_swapped():
    assert wrong_pairs("two unevidenced paragraphs swapped") == set()


def test_one_paragraph_dropped_and_another_added():
    assert wrong_pairs("one paragraph dropped and another added") == set()


def test_sections_of_one_level_in_another_order():
    assert wrong_pairs("sections of one level in another order") == set()


def test_two_paragraphs_with_the_same_keys_swapped():
    assert wrong_pairs("two paragraphs with the same keys swapped") == set()


def test_two_labelled_figures_in_another_order():
    assert wrong_pairs("two labelled figures in another order") == set()


def test_one_label_printed_twice():
    assert wrong_pairs("one label printed twice") == set()


def test_a_block_with_two_labels_split_in_two():
    case = CASES["a block with two labels split in two"]
    alignment = align_texts(case.source, case.translation)
    assert wrong_pairs("a block with two labels split in two") == set()
    torn = [b for b in alignment.bundles if 1 in b.source]
    assert [(b.level, b.source, b.translation) for b in torn] == [("group", (1,), (1, 2))]


@pytest.mark.parametrize("name", sorted(HALVES))
def test_a_split_makes_no_pair_outside_the_truth(name):
    half = HALVES[name]
    alignment = align_texts(half.case.source, half.case.translation)
    pairs = block_pairs(alignment)
    allowed = set(half.case.truth.items()) | (
        {(half.source[0], half.translation[0])} if half.level == "block" else set()
    )
    assert pairs <= allowed


def bundle_of(name: str, block: int) -> tuple[str, tuple[int, ...], tuple[int, ...]]:
    """The level and both sides of the bundle that holds source block `block` in a split case's alignment."""
    half = HALVES[name]
    alignment = align_texts(half.case.source, half.case.translation)
    (found,) = [b for b in alignment.bundles if block in b.source]
    return found.level, found.source, found.translation


def test_a_split_whose_rest_holds_what_the_source_holds_is_a_group():
    half = HALVES["the rest holds what the source holds"]
    assert bundle_of("the rest holds what the source holds", 1) == (half.level, half.source, half.translation)
    assert half.level == "group"


def test_a_split_whose_rest_holds_nothing_pairs_with_one_half():
    half = HALVES["the rest holds nothing"]
    assert bundle_of("the rest holds nothing", 1) == (half.level, half.source, half.translation)
    assert half.level == "block"
