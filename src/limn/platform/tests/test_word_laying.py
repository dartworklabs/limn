"""word_laying: the words of a paragraph are laid on the manuscript's in every best way there is
(docs/adr/0107-lines-by-reading-order.md, theorem 2).

The search counts the best ways with a table; here every way is tried, so the two have to agree.

Run: uv run pytest -q src/limn/platform/tests/test_word_laying.py
"""

from collections.abc import Collection, Iterator
from dataclasses import dataclass, replace

import pytest
from hypothesis import given, settings, strategies as st

from limn.platform.read_windows import Window
from limn.platform.tex_order import reading_order
from limn.platform.tex_reader import folded
from limn.platform.word_laying import CHANGE_COST, JUMP_COST, Bounds, Laying, PlacedWord, Text, choices, claimed
from limn.platform.word_matches import NEXT_BONUS, RUN_WEIGHT_MAX, Pair

from helpers_cpu import within_cpu

SIZE = 6  # the words of the source


@dataclass(frozen=True)
class Page:
    """Printed runs, each with the atoms it may be, and what stands beside what: `doors` are the atoms that a run on an
    atom may go right on besides the one before it. `bounds`: as word_laying.choices takes them."""

    pairs: list[list[Pair]]
    doors: dict[int, list[int]]
    bounds: Bounds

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
    seconds = st.integers(1, 5)
    bounds = Bounds(
        jumps={at for at in draw(st.sets(seconds)) if at < len(pairs)},
        rows=draw(st.dictionaries(seconds.filter(lambda at: at < len(pairs)), st.sampled_from([0.0, CHANGE_COST])))
        if len(pairs) > 1
        else {},
        full=draw(st.sets(st.tuples(seconds, atoms), max_size=8)),
        homes=draw(st.dictionaries(atoms, st.integers(1, 2), max_size=4)),
        labels=draw(st.dictionaries(atoms, st.integers(1, 2), max_size=2)),
        counted=draw(st.sets(st.integers(0, 4), max_size=2)),
    )
    return Page(pairs, doors, bounds)


def ways(page: Page) -> Iterator[tuple[float, dict[int, int]]]:
    """Every way to lay runs of the page on atoms: what it weighs, and the atom of each run it lays."""
    told = [number for number, run in enumerate(page.pairs) if run]
    bounds = page.bounds

    def gains(last: int, above: int, number: int, atom: int) -> Iterator[float]:
        """What it weighs that a run is laid on atom after the run `last` on above, for each reason that it may be."""
        next_to = told.index(number) == told.index(last) + 1  # no run that may stand somewhere is between them
        if bounds.home(last, above) == bounds.home(number, atom):  # one text goes on
            if above < atom:
                yield 0.0
            if next_to and above in page.beside(number, atom):
                yield NEXT_BONUS
            if above == atom and next_to and (number, atom) not in bounds.full:
                yield 0.0
        if above < atom:  # another begins
            yield from (-cost for row, cost in bounds.rows.items() if last < row <= number)
        if any(last < jump <= number for jump in bounds.jumps):
            yield -JUMP_COST

    def after(way: dict[int, int], weight: float) -> Iterator[tuple[float, dict[int, int]]]:
        """way, and every way that goes on from it."""
        yield weight, way
        last = max(way, default=-1)
        for number in range(last + 1, len(page.pairs)):
            for atom, more in page.pairs[number]:
                found = [0.0] if last < 0 else [*gains(last, way[last], number, atom)]
                if found:
                    yield from after({**way, number: atom}, weight + more + max(found))

    yield from after({}, 0.0)


@settings(deadline=None, max_examples=600)
@given(pages())
def test_every_atom_of_every_best_way_is_answered_and_no_other(page: Page):
    """Theorem 2: a run is told each atom that some best way lays it on."""
    every = list(ways(page))
    most = max(weight for weight, _ in every)
    best = [way for weight, way in every if weight > most - 1e-6]
    chosen, weight = choices(page.pairs, SIZE, page.beside, page.bounds)
    assert weight == pytest.approx(most)
    assert [set(run) for run in chosen] == [
        {way[number] for way in best if number in way} for number in range(len(page.pairs))
    ]


def told(
    rows: list[str],
    *lines: str,
    window: tuple[int, int] | None = None,
    opens: Collection[int] = (),
    apart: bool = False,
    **of_first: int | bool,
) -> list[tuple[str, str]]:
    """Each word of a text printed in these rows with how it is known and the lines of the manuscript it is told. window:
    the first and the last line that the text was read at, None for all of them; opens: the rows, from 1, that begin with
    a box, whose first word, when it is a number, counts a note; apart: whether a node parts each word from the last;
    of_first: what else holds for the first row's first
    word."""
    names = {1: "/copy/main.tex"}
    order = reading_order(names, {"/copy/main.tex": lines}.get)
    first, last = window or (1, len(lines))
    words = [
        PlacedWord(
            0,
            folded(text),
            unit=1,
            row=row,
            baseline=12.0 * row,
            order=(row, float(at)),
            window=Window(first - 1, last - 1),
            line=row,
            opens=row in opens,
            counts=row in opens and not at and text.isdigit(),
            behind=(row, at) if apart else None,
        )
        for row, texts in enumerate(rows, 1)
        for at, text in enumerate(texts.split())
    ]
    words[0] = replace(words[0], **of_first)
    laying = Laying(order, words)
    came = laying.lines(claimed(laying.texts))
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


def test_a_particle_that_is_printed_apart_from_its_word_is_on_the_line_of_that_word():
    """The page parts a Korean particle from a word in another font, which the source writes it right behind. Where the
    particle stands for itself too, the order tells which one it is."""
    assert lines_told(["글자 bold 는 다음 글"], "글자 bold는", "다음 글") == "1, 1, 1, 2, 2"
    assert lines_told(["글자 bold 는 다음 굵은 는"], "글자 bold는", "다음 굵은 는") == "1, 1, 1, 2, 2, 2"
    assert lines_told(["글자 x 는 다음 글"], "글자 x는", "다음 글") == "1, 1, 1, 2, 2"
    assert lines_told(["글자 bold 는 다음"], "글자 bold", "는 다음", "bold는") == "1, 1, 2, 2"


def test_a_syllable_left_alone_by_the_end_of_a_page_is_on_the_line_of_its_word():
    """A Korean word is broken between any two syllables, and the page or the column may end there: what is left at the top
    of the next, or at the foot of this one, is told by the word beside it."""
    lines = ("\\section{개요}", "위한 외부 파일 기법", "나눈 것이 다른 내부 규칙")
    assert lines_told(["부 파일 기법"], *lines) == "2, 2, 2"
    assert lines_told(["위한 외"], *lines) == "2, 2"
    assert lines_told(["이 다른 내부"], "이 글", *lines) == "4, 4, 4"
    assert lines_told(["이 다른 내부"], *lines, "이 다른 내부") == "4, 4, 4"


@pytest.mark.parametrize(
    ("row", "above", "below"),
    [
        ("이 결과는 크다", "온도 높이", "\\cmd{} 결과는 크다"),
        ("高 方法好", "温度高", "\\cmd{} 方法好"),
        ("い 方法は良い", "温度が高い", "\\cmd{} 方法は良い"),
    ],
)
def test_a_letter_a_command_may_print_is_not_taken_for_the_end_of_the_word_above(row, above, below):
    """A command that stands before the text prints the letter as well as a page that ends within a word leaves it, so the
    letter is told both lines."""
    lone, *rest = told([row], above, below)
    assert lone[1] == "between 1 2"
    assert {how for _, how in rest} == {"written 2"}


@pytest.mark.parametrize(
    ("row", "above", "below"),
    [
        ("the model s", "the \\pkg{} s", "models work"),
        ("the model s", "the \\pkg{} \\si{\\second}", "models work"),
        ("is 10 m", "is \\qty{10}{\\meter}", "10m pipe"),
    ],
)
def test_a_latin_letter_is_not_made_one_word_with_the_one_before_it(row, above, below):
    """ "model s" is not models, nor "10 m" 10m: a line has the letter, or a command printed it."""
    assert told([row], above, below)[-1][1] != "written 2"


def test_a_word_of_two_letters_that_are_printed_apart_is_that_word():
    """As a logo and a listing set it: k o.TeX, i f."""
    assert lines_told(["the i f here"], "the", "if here") == "1, 2, 2, 2"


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


def test_one_word_of_the_source_does_not_explain_two_printed_ones():
    """Of "section section", one that a title writes and one that \\autoref prints: neither is a part of the other."""
    lines = ["\\paragraph{About this section}", "\\autoref{a} explains the model"]
    came = told(["About this section section 1 explains the model"], *lines)
    assert came[2:5] == [("section", "written 1"), ("section", "between 2"), ("1", "between 2")]


KEPT = "Smith and Jones studied the thermal balance of walls on January 5, 2031"


@pytest.mark.parametrize("lines", [(KEPT, "", "@"), ("@", "", KEPT)], ids=["before", "after"])
@pytest.mark.parametrize(
    ("command", "printed"),
    [("\\citet{a}", "Smith and Jones"), ("\\nameref{a}", "the thermal balance"), ("\\today", "January 5, 2031")],
)
def test_what_a_reference_prints_is_not_told_the_line_of_the_same_words_elsewhere(lines, command, printed):
    """A name, a title or a date that the text writes too, on another page, before the reference or after it."""
    line = 1 + lines.index("@")
    came = told(
        [f"we see {printed} here"],
        *(text.replace("@", f"we see {command} here") for text in lines),
        window=(line, line),
    )
    assert came == [
        (folded(word), f"{'written' if word in ('we', 'see', 'here') else 'between'} {line}")
        for word in f"we see {printed} here".split()
    ]


@pytest.mark.parametrize(
    ("caption", "command", "printed"),
    [
        ("Model 2026", "\\ref{a}", "2026"),
        ("Model of this section", "\\autoref{a}", "section 1"),
        ("In 2026", "\\footnote{b}", "2026"),
        ("2026", "\\foo", "2026"),
    ],
)
def test_a_number_or_a_name_that_a_caption_holds_too_may_be_of_the_reference_beside_its_neighbour(
    caption, command, printed
):
    """The caption is printed elsewhere, so it tells no more of the word than the command where the word stands."""
    came = told([f"{printed} is the year"], f"\\caption{{{caption}}}", f"{command} is the year")
    assert came[0][1] == "between 1 2" and came[-3:] == [(word, "written 2") for word in ("is", "the", "year")]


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
    kept = "heat loss of old walls measured during every winter"
    lines = ["\\keep{%s}" % kept, "", "see", "\\printkept", "for"]
    came = told([f"see 3 {kept} 4 for"], *lines, window=(3, 5))
    assert [how for _, how in came] == ["written 3", "between 4", *["written 1"] * 9, "between 4", "written 5"]


def test_few_words_that_an_unknown_command_may_print_are_told_its_line_too():
    """They may be its own as well as those of the kept text that they agree with."""
    lines = ["\\keep{heat loss of old walls}", "", "see", "\\printkept", "for"]
    came = told(["see 3 heat loss of old walls 4 for"], *lines, window=(3, 5))
    assert [how for _, how in came] == ["written 3", "between 4", *["between 1 4"] * 5, "between 4", "written 5"]


def test_a_kept_text_takes_the_words_that_were_laid_where_the_paragraph_holds_some_of_them():
    """All of it is told from the one place that holds it whole."""
    lines = ["the walls", "\\printkept of old was", "", "conductivity of old walls during every winter"]
    came = told(["the conductivity of old walls during every winter was measured"], *lines, window=(1, 2))
    assert [how for _, how in came] == ["written 1", *["written 4"] * 7, "between 2", "between 2"]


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


def test_two_notes_of_one_text_are_each_on_the_line_of_its_own():
    """The notes at the foot of a page are one stretch of text there; each begins with its number in a box."""
    came = told(
        ["1 the heat of", "2 the heat of"], "a\\footnote{the heat of}", "b\\footnote{the heat of}", opens={1, 2}
    )
    assert came == [
        ("1", "between 1"),
        *((word, "written 1") for word in ("the", "heat", "of")),
        ("2", "between 2"),
        *((word, "written 2") for word in ("the", "heat", "of")),
    ]


def test_the_words_of_a_reference_beside_one_word_of_the_text_are_told_its_line_too():
    """Lines that hold all of them in a row are as likely no more than the title it refers to."""
    lines = ["\\nameref{a}", "of", "", "heat", "heat", "of"]
    came = told(["heat heat of"], *lines, window=(1, 2))
    assert [how for _, how in came] == ["between 1 4", "between 1 5", "between 1 2 6"]


def test_a_text_that_stands_in_a_note_and_in_the_paragraph_is_told_both_where_nothing_tells_them_apart():
    """The words of a paragraph's last row may be another text's; what is above them stays where it is."""
    came = told(["we say", "the heat"], "we say\\footnote{the heat}", "the heat")
    assert came[:2] == [("we", "written 1"), ("say", "written 1")]
    assert [set(how.split()[1:]) >= {"2"} for _, how in came[2:]] == [True, True]


def test_a_number_that_fills_a_page_is_told_by_the_words_around_it():
    """To weigh each of a thousand noughts on each of a thousand would take minutes. What a row holds beside them tells its
    line still; where a page holds nothing else, a nought may be of any."""
    noughts = ["0 " * 25] * 40
    rows = [f"row{chr(97 + at // 26)}{chr(97 + at % 26)} {row}0.{at + 100}" for at, row in enumerate(noughts)]
    line = [str(number) for number, row in enumerate(rows, 1) for _ in row.split()]
    assert [how.split()[1:] for _, how in told(rows, *rows)] == [[at] for at in line]
    assert {how for _, how in told(noughts, *noughts)} == {f"between {' '.join(map(str, range(1, 41)))}"}


@pytest.mark.parametrize(
    ("numbered", "stands", "kept"),
    [(False, [[12], [13]], True), (False, [[9], [13]], False), (False, [[], []], False), (True, [[12], [13]], False)],
    ids=["behind it", "where the first stands", "nowhere", "with a number of its own"],
)
def test_a_text_below_the_one_with_the_number_of_a_note_keeps_the_note_only_as_its_next_paragraph(
    numbered, stands, kept
):
    """The note 5 is the text with its number, whose last word is on atom 9 or 10. What stands below may go on with it, if
    all of its words are behind that and no number begins it."""
    first = Text({5: [[8], [9, 10], []]}, {5}, others=set(), laid=[[8], [9, 10], []], rest=[[]] * 3, moved=[set()] * 3)
    below = Text({0: [[1], [2]], 5: stands}, {5} if numbered else set(), set(), [[1], [2]], [[], []], [set(), set()])
    claimed([first, below])
    assert (5 in below.lists) is kept
    assert claimed([below, first]) == {5: 1}  # above it none is
    assert 5 not in below.lists


def test_the_second_paragraph_of_a_note_is_told_its_line_though_the_first_holds_the_number():
    """The note is printed once, and still two texts are of it: the one with the number does not take it from the one
    below, whose words another paragraph of the manuscript holds too."""
    lines = ["so\\footnote{the model and flow", "", "wall heat delta.}", "", "wall heat delta"]
    came = told(["1 the model and flow", "wall heat delta."], *lines, opens={1, 2})
    assert [how for _, how in came[1:5]] == ["written 1"] * 4
    assert all("3" in how.split()[1:] for _, how in came[5:]), came


def _many_notes(number: int) -> list[str]:
    """A manuscript of as many notes, each behind thirty words of its own, and a reference."""
    words = [" ".join(f"w{at}x{also}" for also in range(30)) for at in range(number)]
    return ["\\ref{a}", *(f"p{at} {text}\\footnote{{note{at}}}" for at, text in enumerate(words))]


def _numbered(*homes: int) -> Text:
    """A text of one word that is printed with a number, which may be that of each of these lists of the page."""
    return Text({home: [[home]] for home in homes}, set(homes), others=set(), laid=[[*homes]], rest=[[]], moved=[set()])


def test_a_note_whose_number_only_one_text_may_hold_is_taken_from_the_others():
    """Of three texts, one that can be the first note only, one that may be that or the second, one that may be the second or
    the third: each is one of its own."""
    texts = [_numbered(1), _numbered(1, 2), _numbered(2, 3)]
    assert claimed(texts) == {1: 1, 2: 1, 3: 1}
    assert [text.told() for text in texts] == [[[1]], [[2]], [[3]]]


def test_a_line_told_for_the_list_of_a_text_beside_it_falls_with_that_list():
    """A text that stands on atom 3 when the text beside it is of the paragraph, and on 7, of a note, when that is of the
    note: both are told until the note is another text's. What stands nowhere stays so."""
    text = Text(
        {0: [[1], []], 5: [[2], []]},
        {5},
        others=set(),
        laid=[[1, 2], []],
        rest=[[], []],
        moved=[{(0, 3), (5, 7)}, {(0, 4)}],
    )
    assert text.told() == [[1, 2, 3, 7], []]
    assert claimed([text, _numbered(5)]) == {5: 1}
    assert text.told() == [[1, 3], []]


SECONDS_MAX = 3.5  # of the processor's time (within_cpu), for a page that takes less than one


@pytest.mark.parametrize(
    ("rows", "lines"),
    [
        (["aa bb"], ["aa " * 10_000, "cc " * 10, "bb " * 10_000]),
        ([f"note{at}" for at in range(250)], _many_notes(250)),
        ([" ".join(f"zzz{at}qqq" for at in range(1_000))], [f"word{at}alpha" for at in range(5_900)]),
    ],
    ids=["two words that stand on every line", "a page of notes", "words that no line holds"],
)
def test_a_page_is_laid_without_a_search_through_all_the_manuscript_for_each_word(rows, lines):
    """What a word may be is looked up, and each text is asked for in the lists that may hold it."""
    with within_cpu(SECONDS_MAX):
        assert len(told(rows, *lines, opens=range(1, len(rows) + 1))) == sum(len(row.split()) for row in rows)


LABELS = ["Figure 3", "Figure 3.1", "Figure D1", "Figure SI2", "Figure 3a", "Extended Data Figure 3"]


@pytest.mark.parametrize("label", LABELS)
def test_words_that_tex_set_apart_below_a_picture_are_the_captions(label):
    """In a picture TeX sets no words, so one line prints them all: the caption's, with its name, its number and the signs
    in it."""
    lines = ["loss", "\\begin{figure}", "\\includegraphics{plan}", "\\caption{a robust gap}", "\\end{figure}"]
    came = told([f"{label} - a robust gap"], *lines, window=(3, 4), apart=True)
    assert [how.split()[1:] for _, how in came] == [["4"]] * len(came)


@pytest.mark.parametrize("apart", [False, True])
def test_a_picture_may_hold_words_that_nothing_sets_apart(apart):
    """The record tells of no word in it. Two that nodes part are the paragraph's below it."""
    came = told(["wall heat"], "\\includegraphics{plan}", "", "wall heat", window=(1, 3), apart=apart)
    assert [how for _, how in came] == ["written 3"] * 2 if apart else ["between 1 3"] * 2


def test_what_one_list_that_a_text_may_be_of_leaves_open_is_open():
    """The label command may print the number, and no more is known of the name before it; the picture may print all."""
    lines = ["\\begin{figure}", "\\includegraphics{plan}", "\\caption{of heat}", "\\end{figure}"]
    came = told(["Figure SI-3 of heat"], *lines)
    assert [how for _, how in came] == ["between 2 3"] * 4


def test_a_picture_explains_no_row_of_words_better_than_a_caption_that_holds_few_of_them():
    """What a caption's name holds and the source does not is no reason to take all of it for the picture's."""
    lines = ["\\begin{figure}", "\\includegraphics{plan}", "\\caption{of of of of}", "\\end{figure}"]
    came = told(["Extended Data Fig. D2020 of of of of"], *lines, apart=True)
    assert all("3" in how.split() for _, how in came), came


@pytest.mark.parametrize(("row", "line"), [("of the", "4"), ("the of", "1")])
def test_the_command_that_may_print_the_word_beside_one_may_print_that_one_too(row, line):
    """The caption, which is on another page, holds one of the two words that the reference below or above it prints."""
    caption = ["\\begin{figure}", "\\caption{the}", "\\end{figure}"]
    lines = [*caption, "\\nameref{a}"] if line == "4" else ["\\nameref{a}", *caption]
    assert all(line in how.split() for _, how in told([row], *lines, apart=True))


def test_the_end_of_a_kept_text_broken_over_two_rows_is_told_its_line_too():
    """Both parts of the word are the one the source writes there, though neither says enough on its own."""
    came = told(["brick walls measured ev-", "ery"], "brick walls measured every", "", window=(2, 2))
    assert [how for _, how in came] == ["written 1"] * 5


def test_a_text_printed_twice_and_written_once_is_told_its_line_both_times():
    """A command may print what it is given more than once: neither print is less sure than the other."""
    came = told(["old walls", "old wa-", "lls"], "old walls", "")
    assert [how for _, how in came] == ["written 1"] * 5


def test_a_word_printed_again_beside_the_text_that_holds_it_is_not_sure():
    """The source writes the word once, in the text of the row below, so the one above is of a command's."""
    came = told(["th-", "ermal", "loss thermal"], "loss thermal", window=(1, 1))
    assert [how for _, how in came] == ["between 1"] * 2 + ["written 1"] * 2


def test_a_word_between_rows_read_in_the_other_order_is_told_every_line_it_may_be_on():
    """The row above was read after the row below, so no line lies between them: the word is not left without one."""
    came = told(["walls of", "balance", "heat balance"], "heat balance", "", "walls of")
    assert came[2] == ("balance", "between 1")


PICTURE = (
    "\\node (a) at (0,0) {Read input};",
    "\\node (b) at (4,0) {Clean rows};",
    "\\draw (a) -- node[above] {raw} (b);",
)


def test_the_labels_of_a_picture_are_told_the_lines_that_hold_them_and_not_those_between_their_neighbours():
    """What stands beside a label on the page does not tell when TeX read it. The unit of words of which only the box
    around them is known is below 0."""
    came = dict(told(["read raw clean", "input rows"], *PICTURE, unit=-1))
    assert came == {
        "read": "written 1",
        "raw": "written 3",
        "clean": "written 2",
        "input": "written 1",
        "rows": "written 2",
    }


def test_a_text_that_was_moved_as_one_is_told_by_its_order():
    """A coloured box holds a paragraph, whose words stand in the order that TeX read them in: a word it repeats is told
    by those beside it."""
    came = told(["wall paper heat", "wall water"], "wall paper", "heat", "wall water", unit=-1)
    assert [how for _, how in came] == ["written 1", "written 1", "written 2", "written 3", "written 3"]


def test_a_word_printed_out_of_its_turn_does_not_make_a_picture_of_the_text_in_a_box():
    """A box may print a word at its head that the source holds at its end. The numbers in the paragraph below are still
    told by the words beside them."""
    lines = ("walls hold 6 long rows", "made with plain brick beside", "paper and 6 wide doors answer")
    came = told(["answer", *lines[:2], "paper and 6 wide doors"], *lines, unit=-1)
    assert [how for word, how in came if word == "6"] == ["written 1", "written 3"]


def test_labels_that_say_nothing_on_their_own_may_be_of_every_line_of_the_picture():
    """Nothing tells whether the letters of a circuit stand in the order of the source."""
    circuit = ("\\draw (0,0) to[l=$V_0$] (0,3)", "to[l=$R_1$] (3,3)", "to[l=$C_2$] (3,0)", "-- (0,0);")
    came = told(["R 1", "V 0 C 2"], *circuit, unit=-1)
    assert [how for _, how in came] == ["between 1 2 3 4"] * 6


def test_a_clause_beside_a_letter_that_is_left_out_for_its_many_places_is_told_its_line():
    """A page of a's on a manuscript of a's has too many pairs to weigh, so that letter is laid nowhere. The word that
    holds it beside a clause, which the source writes in two, is laid by the clause all the same."""
    came = told(["a " * 500, "a-東京大学研究所"], *["a"] * 500, "東京大学 研究所", window=(1, 500))
    assert came[-1] == ("a-東京大学研究所", "written 500 501")


def test_a_clause_is_not_told_a_note_that_other_words_of_the_page_are():
    """What an unknown command prints holds the letters of a note. The note stands on the page once, and its own words are
    there, so these are not told its line."""
    lines = ["本文です\\footnote{東京大学研究}。", "\\externalmacro"]
    order = reading_order({1: "/copy/main.tex"}, {"/copy/main.tex": lines}.get)
    window = Window(order.first(1, 2), order.last(1, 2))
    words = [
        PlacedWord(at, text, unit=1, row=1, baseline=12.0, order=(1, float(at)), window=window, line=1)
        for at, text in enumerate(("東京大学", "研究"))
    ]
    (note,) = {home for home in order.atoms.homes if home}
    for claims, line in (({}, 1), ({note: 1}, 2)):
        came = Laying(order, words).lines(claims)
        assert [at.at for at in came] == [((1, line),)] * 2


def test_a_note_that_other_words_of_the_page_are_does_not_hide_a_clause_with_its_letters():
    """A heading of two lines has the letters of a note whose words stand elsewhere on the page. A clause of these letters
    is told the heading's lines, however the page parts it, as if there were no note."""
    lines = ["\\section{東京大学", "研究機関}", "本文です\\footnote{東京大学研究機関}。", "\\externalmacro"]
    order = reading_order({1: "/copy/main.tex"}, {"/copy/main.tex": lines}.get)
    (note,) = {home for home in order.atoms.homes if home}
    window = Window(order.first(1, 4), order.last(1, 4))
    for printed in (["東京大学研究機関"], ["東京", "大学研究機関"], ["東京大学", "研究機関"]):
        words = [
            PlacedWord(at, text, unit=1, row=1, baseline=12.0, order=(1, float(at)), window=window, line=1)
            for at, text in enumerate(printed)
        ]
        told_lines = {line for came in Laying(order, words).lines({note: 1}) for _, line in came.at}
        assert told_lines == {1, 2}, printed
