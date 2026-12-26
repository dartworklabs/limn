"""kept_texts: the words of a page's head and of the bars of a slide are told by what TeX kept for them
(docs/adr/0107-lines-by-reading-order.md D5).

Run: uv run pytest -q src/limn/platform/tests/test_kept_texts.py
"""

from limn.platform.kept_texts import beside_slide, lines_of_head
from limn.platform.read_windows import Window
from limn.platform.tex_order import ReadingOrder, reading_order
from limn.platform.tex_reader import folded
from limn.platform.word_laying import PlacedWord

PAPER = [
    "\\newcommand{\\running}{Walls of old houses}",
    "\\title{Heat loss through walls}",
    "\\begin{document}",
    "\\section{Measured houses}",
    "The gains of each room",
    "are small.",
    "\\section{Measured houses}",
    "\\running",
    "\\end{document}",
]


def order_of(lines: list[str]) -> ReadingOrder:
    """The reading order of a manuscript of these lines."""
    return reading_order({1: "/copy/main.tex"}, {"/copy/main.tex": lines}.get)


def words(text: str, last: int, index: int = 0) -> list[PlacedWord]:
    """The words of a row on a page that was put out at the place last."""
    return [
        PlacedWord(index + at, folded(word), 1, 1, 0.0, (0, float(at)), Window(0, last))
        for at, word in enumerate(text.split())
    ]


def head(text: str, *, by: int = 9) -> list[tuple[list[int], str]]:
    """For each word of a page's head: its lines, and how they are known. by: the line the page left at."""
    return [([line for _, line in each.at], each.how) for each in lines_of_head(order_of(PAPER), words(text, by - 1))]


def test_the_words_of_a_head_are_of_the_title_and_the_heading_they_name():
    """Its number is of no line, and a heading that stands twice is told both times."""
    assert head("4 Heat loss through walls") == [([], "page"), *[([2], "written")] * 4]
    assert head("Measured houses") == [([4, 7], "between")] * 2


def test_a_heading_that_comes_after_the_page_does_not_name_its_head():
    """Of two headings alike the first alone was read by then."""
    assert head("Measured houses", by=6) == [([4], "written")] * 2


def test_a_head_that_no_title_names_is_told_by_the_text_that_holds_it():
    """Where a macro's text is its words, by the call."""
    assert head("The gains of each room") == [([5], "written")] * 5
    assert [how for _, how in head("Walls of old houses")] == ["called"] * 4


def test_a_head_of_one_clause_is_told_by_the_text_that_holds_it():
    """A Japanese or Chinese title of several words is one run of letters, in a text that goes on behind it."""
    lines = ["\\begin{document}", "外壁の温度測定、壁の厚さ", "\\end{document}"]
    assert [each.at for each in lines_of_head(order_of(lines), words("外壁の温度測定 3", 2))] == [((1, 2),), ()]


def test_a_head_that_stands_on_many_lines_is_told_none():
    """Words that every other line has are no head's source."""
    lines = ["\\begin{document}", *["heat loss again", "and"] * 5]
    assert {each.how for each in lines_of_head(order_of(lines), words("heat loss again", 10))} == {"page"}
    fewer = lines_of_head(order_of(lines[:9]), words("heat loss again", 8))
    assert {tuple(line for _, line in each.at) for each in fewer} == {(2, 4, 6, 8)}


def test_what_a_command_in_a_heading_takes_for_itself_is_none_of_its_words():
    """A heading of one word is told by that word whole, whatever colours it or names it."""
    for heading in ("\\color[RGB]{0,0,0}冬季分析", "\\textcolor{blue}{冬季分析}", "冬季分析\\label{sec:winter}"):
        lines = ["\\begin{document}", "\\section{%s}" % heading, "Text.", "\\end{document}"]
        assert [each.at for each in lines_of_head(order_of(lines), words("冬季分析", 3))] == [((1, 2),)], heading


SLIDES = [
    "\\title{Heat loss through walls}",
    "\\begin{document}",
    "\\section{Measured houses}",
    "\\begin{frame}{Results}",
    "Measured houses",
    "lose heat fast",
    "\\end{frame}",
    "\\end{document}",
]


def bar(*blocks: str) -> dict[str, tuple[list[int], str]]:
    """The words of a slide's blocks that are told as a bar's: their lines, and how they are known."""
    placed = [words(text, 7, 10 * number) for number, text in enumerate(blocks)]
    told = beside_slide(order_of(SLIDES), placed, Window(3, 6))
    return {
        f"{number}:{word.text}": ([line for _, line in told[word.index].at], told[word.index].how)
        for number, block in enumerate(placed)
        for word in block
        if word.index in told
    }


def test_the_title_in_a_bar_is_of_the_line_that_gives_it_and_the_slides_own_text_is_left():
    """A number in the bar goes with the words beside it."""
    assert bar("Heat loss through walls 3", "lose heat fast") == {
        **{f"0:{word}": ([1], "written") for word in ("heat", "loss", "through", "walls")},
        "0:3": ([1], "between"),
    }


def test_a_block_that_the_slide_says_too_is_a_bars_only_where_it_is_printed_twice():
    """One of the two is the slide's, and it is not known which: both are told both lines."""
    assert bar("Measured houses", "lose heat fast") == {}
    both = ([3, 5], "between")
    assert bar("Measured houses", "Measured houses") == {
        f"{number}:{word}": both for number in (0, 1) for word in ("measured", "houses")
    }


def test_a_block_that_shares_a_few_words_with_the_title_is_no_bars():
    """At least half of its letters are the kept text's."""
    assert bar("heat loss is what every single measured building of our long study shows") == {}


NAMED_ALIKE = [
    "\\begin{document}",
    "\\section{Outlook}",
    "\\begin{frame}{Outlook}",
    "More rooms are measured.",
    "\\end{frame}",
    "\\section{Loss files}",
    "\\begin{frame}",
    "\\frametitle{Loss files of houses}",
    "More rooms are measured.",
    "\\end{frame}",
    "\\end{document}",
]


def titled(text: str, last: int) -> list[list[int]]:
    """The lines told for each word of a slide's head, on a slide of NAMED_ALIKE that ended on the line last."""
    return [[line for _, line in each.at] for each in lines_of_head(order_of(NAMED_ALIKE), words(text, last - 1))]


def test_a_slides_title_is_not_the_section_named_alike():
    """More of the title stands in the slide's own code than in the section's name; where the two are one word, the title
    may be either's."""
    assert titled("Loss files of houses", 10) == [[8]] * 4
    assert titled("Outlook", 5) == [[2, 3]]
    assert titled("Loss files", 5) == [[]] * 2  # read by then neither here nor as a heading
    assert titled("Loss files", 10) == [[6, 8]] * 2


def test_a_title_of_one_word_that_a_section_has_too_is_a_bars_only_where_it_is_printed_twice():
    """One word is held by the slide when a line prints it alone: its title."""
    window = Window(2, 4)
    once = [words("Outlook", 5), words("More rooms are measured.", 5, 10)]
    assert beside_slide(order_of(NAMED_ALIKE), once, window) == {}
    twice = [*once, words("Outlook", 5, 20)]
    told = beside_slide(order_of(NAMED_ALIKE), twice, window)
    assert {index: [line for _, line in lines.at] for index, lines in told.items()} == {0: [2, 3], 20: [2, 3]}
