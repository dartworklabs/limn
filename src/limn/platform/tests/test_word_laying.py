"""word_laying: the words of a paragraph are laid on the manuscript's in every best way there is
(docs/adr/0107-lines-by-reading-order.md, theorem 2).

The search counts the best ways with a table; here every way is tried, so the two have to agree.

Run: uv run pytest -q src/limn/platform/tests/test_word_laying.py
"""

from collections.abc import Iterator
from dataclasses import dataclass, replace

import pytest
from hypothesis import given, settings, strategies as st

from limn.platform.read_windows import Window
from limn.platform.tex_order import reading_order
from limn.platform.tex_reader import folded
from limn.platform.word_laying import AGAIN_COST, JUMP_COST, Laying, PlacedWord, choices
from limn.platform.word_matches import NEXT_BONUS, RUN_WEIGHT_MAX, Pair

SIZE = 6  # the words of the source


@dataclass(frozen=True)
class Page:
    """Printed runs, each with the atoms it may be, and what stands beside what: `doors` are the atoms that a run on an
    atom may go right on besides the one before it. `jumps` and `twins`: as word_laying.choices takes them."""

    pairs: list[list[Pair]]
    doors: dict[int, list[int]]
    jumps: set[int]
    twins: set[int]

    def beside(self, number: int, atom: int) -> list[int]:
        """The atoms a run on atom goes right on."""
        return [atom - 1, *self.doors.get(atom, ())]


@st.composite
def pages(draw: st.DrawFn) -> Page:
    """A few runs on a few atoms."""
    weights = st.sampled_from([1.0, 2.0, 4.8, 5.0, RUN_WEIGHT_MAX])
    runs = st.dictionaries(st.integers(0, SIZE - 1), weights, max_size=4)
    pairs: list[list[Pair]] = [sorted(run.items()) for run in draw(st.lists(runs, min_size=1, max_size=5))]
    atoms = st.integers(0, SIZE - 1)
    doors = draw(st.dictionaries(atoms, st.lists(atoms, max_size=1), max_size=2))
    doors = {atom: [door for door in found if door < atom - 1] for atom, found in doors.items()}
    seconds = st.sets(st.integers(1, 5))
    return Page(pairs, doors, *({at for at in draw(seconds) if at < len(pairs)} for _ in ("jumps", "twins")))


def ways(page: Page) -> Iterator[tuple[float, dict[int, int]]]:
    """Every way to lay runs of the page on atoms: what it weighs, and the atom of each run it lays."""
    told = [number for number, run in enumerate(page.pairs) if run]

    def after(way: dict[int, int], weight: float) -> Iterator[tuple[float, dict[int, int]]]:
        """way, and every way that goes on from it."""
        yield weight, way
        last = max(way, default=-1)
        for number in range(last + 1, len(page.pairs)):
            for atom, more in page.pairs[number]:
                if last < 0:
                    yield from after({number: atom}, more)
                    continue
                above = way[last]
                next_to = told.index(number) == told.index(last) + 1  # no run that may stand somewhere is between them
                gains: list[float] = []
                if above < atom:
                    gains.append(NEXT_BONUS if next_to and above in page.beside(number, atom) else 0.0)
                if above == atom and next_to:
                    less = min(more, dict(page.pairs[last])[atom])
                    gains.append(-less if number in page.twins else -AGAIN_COST if less >= RUN_WEIGHT_MAX else 0.0)
                if any(last < jump <= number for jump in page.jumps):
                    gains.append(-JUMP_COST)
                if gains:
                    yield from after({**way, number: atom}, weight + more + max(gains))

    yield from after({}, 0.0)


@settings(deadline=None, max_examples=400)
@given(pages())
def test_every_atom_of_every_best_way_is_answered_and_no_other(page: Page):
    """Theorem 2: a run is told each atom that some best way lays it on."""
    every = list(ways(page))
    most = max(weight for weight, _ in every)
    best = [way for weight, way in every if weight > most - 1e-6]
    chosen, weight = choices(page.pairs, SIZE, page.beside, page.jumps, page.twins)
    assert weight == pytest.approx(most)
    assert [set(run) for run in chosen] == [
        {way[number] for way in best if number in way} for number in range(len(page.pairs))
    ]


def told(
    rows: list[str], *lines: str, window: tuple[int, int] | None = None, **of_first: int | bool
) -> list[tuple[str, str]]:
    """Each word of a text printed in these rows with how it is known and the lines of the manuscript it is told. window:
    the first and the last line that the text was read at, None for all of them; of_first: what else holds for the first
    row's first word."""
    names = {1: "/copy/main.tex"}
    order = reading_order(names, {"/copy/main.tex": lines}.get)
    first, last = window or (1, len(lines))
    words = [
        PlacedWord(0, folded(text), 1, row, 12.0 * row, (row, float(at)), Window(first - 1, last - 1))
        for row, texts in enumerate(rows, 1)
        for at, text in enumerate(texts.split())
    ]
    words[0] = replace(words[0], **of_first)
    came = Laying(order, words).lines()
    return [
        (word.text, f"{at.how} {' '.join(str(line) for _, line in at.at)}")
        for word, at in zip(words, came, strict=True)
    ]


def lines_told(rows: list[str], *lines: str) -> str:
    """The lines each word is told, of a text all of whose words are written on them."""
    came = told(rows, *lines)
    assert all(how.startswith("written ") for _, how in came), came
    return ", ".join(how.removeprefix("written ") for _, how in came)


def test_words_that_repeat_are_told_apart_by_their_order():
    """Each "the" is on the line that its place among the others gives it; two that nothing parts are told both lines."""
    assert lines_told(["the heat of the wall"], "the heat", "of the", "wall") == "1, 1, 2, 2, 3"
    assert lines_told(["heat of the wall"], "heat of the", "the wall") == "1, 1, 1 2, 2"


@pytest.mark.parametrize("rows", [["the insu-", "lation of"], ["the insu", "lation of"]], ids=["a hyphen", "none"])
def test_a_word_broken_over_two_rows_is_the_word_of_the_source(rows):
    """With a hyphen, or as a Korean word is broken without one, both parts are on the line of the whole, though another
    line holds words that begin as they do."""
    assert lines_told(rows, "the insulation", "of insulators") == "1, 1, 1, 2"


def test_what_a_row_does_not_break_is_not_taken_for_one_word():
    """Two words of one row that are one word elsewhere stay the two that the source writes."""
    assert lines_told(["heat loss is"], "heatloss", "heat", "loss is") == "2, 3, 3"


def test_a_part_of_a_word_is_looked_for_only_at_the_ends_of_a_row_or_where_no_whole_is():
    """In the middle of a row "heat" is no part of "heater", at its end it may be."""
    assert lines_told(["a heat b"], "a heater", "heat b") == "1, 2, 2"
    assert lines_told(["see heat"], "see heater") == "1, 1"


def test_a_row_goes_back_in_the_source_when_its_words_weigh_more_than_that_costs():
    """A box that was made before the text around it is printed after it: its row is laid on the lines it was made on."""
    lines = ["conductivity of old walls", "measured in winter"]
    assert lines_told(["measured in winter", "conductivity of old walls"], *lines) == "2, 2, 2, 1, 1, 1, 1"


def test_nothing_goes_back_within_a_row():
    """What TeX prints later in a row it read no earlier: one of the two words is not where the source writes it."""
    assert told(["winter old"], "old", "winter") == [("winter", "written 2"), ("old", "between 1")]


@pytest.mark.parametrize(
    ("rows", "lines", "said"),
    [
        (["see 12 for"], ["see \\ref{a}", "for"], "between 1"),
        (["see 12 for"], ["see", "\\ref{a}", "for 12"], "between 2"),
        (["see 12 for"], ["see 12", "\\ref{a} for"], "written 1"),
        (["see 12 for"], ["see", "for"], "between 1 2"),
        (["see smith for"], ["see \\cite{a}", "for"], "between 1"),
        (["see smith for"], ["see", "", "\\foo", "for smith"], "between 3 4"),
        (["see x12 for"], ["see", "$x_{12}$", "for"], "written 2"),
        (["see \u2217 for"], ["see $*$", "for"], "between 1 2"),
    ],
)
def test_what_no_word_of_the_source_tells_is_of_the_command_between_its_neighbours(rows, lines, said):
    """A number, a name or a sign that a command prints is of the lines between the words around it that hold a command,
    even where the source holds the same number after those; and it is said not to be sure. A name that the source holds
    there out of its turn is told that line too."""
    came = told(rows, *lines)
    assert (came[0][1], came[-1][1]) == ("written 1", f"written {len(lines)}")
    assert came[1][1] == said


def test_a_number_that_tex_counts_is_told_by_its_row_not_by_the_same_number_in_the_text():
    """The number of an item or a note may be written in the text too: that line is no more likely than the others that
    may print a number before the row's words, and the words lose nothing by it."""
    lines = ["\\begin{enumerate}", "\\item heat loss", "\\item 12 walls of brick"]
    came = told(["12 heat loss"], *lines, counts=True)
    assert came == [("12", "between 2"), ("heat", "written 2"), ("loss", "written 2")]
    came = told(["12 walls of brick"], *lines, counts=True)
    assert came[0] == ("12", "between 2 3") and came[1:] == [(word, "written 3") for word in ("walls", "of", "brick")]


def test_one_word_of_the_source_does_not_explain_a_number_printed_twice():
    """Of "12 12" one is the command's before the text."""
    assert [how for _, how in told(["12 12 walls"], "\\ref{a}", "12 walls")] == ["between 1", "written 2", "written 2"]


@pytest.mark.parametrize("text", ["7 lone word somewhere", "of nothing printed"])
def test_a_word_that_says_nothing_on_its_own_is_not_sure_where_nothing_beside_it_is(text):
    """A digit or a short word is somewhere in every text."""
    came = told([text], "we say of", "7", "and else")
    assert {how for _, how in came} == {"between 1 2 3"}


TITLE = (
    "\\title{Heat loss of old walls}",
    "\\author{Ada Lovelace \\and Grace Hopper}",
    "\\begin{document}",
    "\\maketitle",
)


@pytest.mark.parametrize(
    ("rows", "said"),
    [
        (["Heat loss of old walls"], "1 1 1 1 1"),
        (["Heat loss of old-", "walls"], "1 1 1 1 1"),
        (["Heat loss of old wal-", "ls"], "1 1 1 1 1 1"),
        (["Heat loss of", "old walls", "Ada Lovelace Grace Hopper"], "1 1 1 1 1 2 2 2 2"),
        (["1 Heat loss of old walls"], "4 1 1 1 1 1"),
        (["Heat loss of old walls 1"], "1 1 1 1 1 4"),
    ],
)
def test_a_text_that_tex_kept_is_told_the_line_it_is_written_on(rows, said):
    """A title is printed where \\maketitle is read, and none of its words are there: it is found word for word before
    that, on over the end of a row, and a mark beside it is of the command."""
    came = told(rows, *TITLE, "The heat of old walls", window=(4, 4))
    assert " ".join(how.split(" ", 1)[1] for _, how in came) == said


def test_a_kept_text_that_stands_in_two_places_is_told_both_and_not_as_sure():
    """Its lines are both told, for each of its words, with the command's; of two words that stand in two places no more
    is told than the command, as they say too little."""
    lines = ["\\keep{Heat loss of old walls}", "\\keep{Heat loss of old walls}", "", "\\printkept"]
    assert {how for _, how in told(["Heat loss of old walls"], *lines, window=(4, 4))} == {"between 1 2 4"}
    assert {how for _, how in told(["Heat loss"], *lines, window=(4, 4))} == {"between 4"}


def test_a_kept_text_within_a_paragraph_is_told_its_own_line_and_the_numbers_beside_it_the_command():
    """What the paragraph writes around it stays where it is written."""
    lines = ["\\keep{heat loss of old walls}", "", "see", "\\printkept", "for"]
    came = told(["see 3 heat loss of old walls 4 for"], *lines, window=(3, 5))
    assert [how for _, how in came] == ["written 3", "between 4", *["written 1"] * 5, "between 4", "written 5"]


def test_a_kept_text_takes_the_words_that_were_laid_where_the_paragraph_holds_some_of_them():
    """All of it is told from the one place that holds it whole."""
    lines = ["the walls", "\\printkept of old was", "", "conductivity of old walls"]
    came = told(["the conductivity of old walls was measured"], *lines, window=(1, 2))
    assert [how for _, how in came] == ["written 1", *["written 4"] * 4, "written 2", "between 2"]


def test_the_words_of_a_macro_are_told_the_line_that_calls_it():
    """They are printed where it is called, between the words written there."""
    lines = ["\\newcommand{\\w}{old walls}", "\\begin{document}", "heat loss of", "\\w{} was measured"]
    came = told(["heat loss of old walls was measured"], *lines, window=(3, 4))
    assert [how for _, how in came] == ["written 3"] * 3 + ["called 4"] * 2 + ["written 4"] * 2


def test_a_sign_is_told_no_line_of_a_listing_that_does_not_hold_it():
    """A listing is printed as it is written, so that a line without the sign did not print it."""
    lines = ["\\begin{verbatim}", "heat - loss", "of walls", "= 4 + 5", "\\end{verbatim}"]
    signs = {word: how for word, how in told(["heat", "+", "="], *lines, window=(2, 4))}
    assert (signs["+"], signs["="]) == ("between 4", "between 4")
