"""word_matches: where a text that TeX kept and printed elsewhere stands word for word in the manuscript
(docs/adr/0107-lines-by-reading-order.md D5).

Run: uv run pytest -q src/limn/platform/tests/test_word_matches.py
"""

import pytest

from limn.platform.tex_order import ReadingOrder, reading_order
from limn.platform.word_matches import APART_WEIGHT_MIN, runs_in, weight_alone, weight_of, word_for_word


def order_of(*lines: str) -> ReadingOrder:
    """The reading order of a manuscript of these lines."""
    return reading_order({1: "/copy/main.tex"}, {"/copy/main.tex": lines}.get)


def found(text: str, *lines: str, least: float = APART_WEIGHT_MIN) -> list[tuple[str, list[list[int]]]]:
    """The stretches of text that the lines hold word for word: the words, and for each place the lines they are on."""
    order = order_of(*lines)
    runs = runs_in(text)
    pairs = [[(atom, weight_of(run)) for atom in order.atoms.where.get(run, ())] for run in runs]
    return [
        (
            " ".join(runs[match.start : match.start + match.size]),
            [[line for _, line in order.named(order.atoms.places[atom] for atom in path)] for path in match.places],
        )
        for match in word_for_word(pairs, order.atoms, least=least)
    ]


def test_a_text_is_found_at_each_place_that_holds_the_whole_of_it():
    """The place that holds more of the words in a row is the one, and two that hold as many are both told."""
    lines = ["heat loss of", "walls and heat", "loss of gains"]
    assert found("heat loss of walls", *lines) == [("heat loss of walls", [[1, 2]])]
    assert found("heat loss of", *lines) == [("heat loss of", [[1], [2, 3]])]


def test_what_stands_on_either_side_of_the_longest_stretch_is_found_on_its_own():
    """A head of two texts, an author's name and a title, is of two lines."""
    assert found("lovelace walls heat loss of old walls", "ada lovelace walls and", "heat loss of old walls") == [
        ("lovelace walls", [[1]]),
        ("heat loss of old walls", [[2]]),
    ]


def test_two_common_words_or_one_word_alone_tell_no_place():
    """They stand anywhere; only a text that is that word and no more is told by it."""
    assert found("of the", "of the wall") == []
    assert found("conductivity", "the conductivity of walls") == []
    assert found("of the", "of the wall", least=4.0) == [("of the", [[1]])]


@pytest.mark.parametrize(("text", "said"), [("heat", [("heat", [[1]])]), ("hot", []), ("introduction", [])])
def test_a_heading_of_one_word_is_told_by_that_word(text, said):
    """A text of its own that is whole is enough, if it is no shorter than four letters."""
    order = order_of("\\section{Heat}", "\\section{Hot}", "\\section{Introduction to walls}")
    pairs = [[(atom, weight_of(run)) for atom in order.moved.where.get(run, ())] for run in runs_in(text)]
    got = [
        (text, [[order.lines[order.moved.places[atom]] for atom in path] for path in match.places])
        for match in word_for_word(pairs, order.moved)
    ]
    assert got == said


def test_a_long_word_weighs_no_more_than_eight_letters_and_a_hangul_syllable_two():
    """The rest of a long word says no more about its place."""
    assert (weight_of("of"), weight_of("conductivity"), weight_of("벽"), weight_of("열전도율은")) == (2, 8, 2, 8)
    assert (weight_alone("conductivity"), weight_alone("열전도율은"), weight_alone("外壁の温度を測定した")) == (
        8,
        8,
        12,
    )
    assert runs_in("열-손실 (a_1) ∑ 5%") == ["열", "손실", "a", "1", "∑", "5"]


@pytest.mark.parametrize(
    ("clause", "said"),
    [("外壁の温度を測定した", [[1]]), ("測定した", []), ("열전도율은", [])],
    ids=["several words", "one short word", "a word of a script with spaces"],
)
def test_a_clause_without_spaces_is_told_where_it_stands_within_a_text(clause, said):
    """One run of letters holds several words there, so it says as much as two do elsewhere."""
    order = order_of("冬に、%s、結果。" % clause)
    pairs = [[(atom, weight_alone(clause)) for atom in order.atoms.where[clause]]]
    matches = word_for_word(pairs, order.atoms)
    assert [
        [line for _, line in order.named(order.atoms.places[atom] for atom in path)]
        for match in matches
        for path in match.places
    ] == said


def test_a_text_of_many_short_stretches_is_told_all_of_them():
    """A page of names that the source holds in another order is as many matches as it has names, each beside others."""
    names = [f"na{number:04}x fa{number:04}y" for number in range(1200)]
    came = found(" ".join(reversed(names)), *names)
    assert came == [(" ".join(runs_in(name)), [[line]]) for line, name in reversed([*enumerate(names, 1)])]
