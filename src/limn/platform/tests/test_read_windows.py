"""read_windows: between which two lines of the manuscript a word was read, by the nodes around it
(docs/adr/0107-lines-by-reading-order.md, theorem 1).

A page is written here as the record has it: a kind of node with the line it names, a box up to its ")" or "]", and "^"
where the word stands.

Run: uv run pytest -q src/limn/platform/tests/test_read_windows.py
"""

import pytest

from limn.platform.page_nodes import Kind, Node, PageRecord
from limn.platform.read_windows import Bounds, Window, in_order
from limn.platform.tex_order import reading_order

KINDS: dict[str, Kind] = {"[": "[", "(": "(", "h": "h", "k": "k", "z": "k", "g": "g", "$": "$", "r": "r", "x": "x"}
MANUSCRIPT = (
    "",
    "one two",
    "three four",
    "five",
    "",
    "\\begin{figure}",
    "six",
    "\\end{figure}",
    "seven",
    "eight",
    "",
    "\\end{document}",
)
SLIDE = ("\\begin{document}", "\\begin{frame}", "one", "two", "\\end{frame}", "", "\\end{document}")


def page(
    text: str, lines: tuple[str, ...] = MANUSCRIPT, **around: tuple[tuple[int, int], ...]
) -> tuple[Bounds, tuple[Node, int, int]]:
    """The bounds of a page of the manuscript of these lines, and the row, and the row's kids before and after, where
    text has a "^". A node "g2" is of the manuscript, "g+2" of a file of its own that no line of it reads, "g*3" of an input
    that is not its own; "z" is a kern of no width. around: the lines the pages before and after this one were put out at."""
    nodes: list[Node] = []
    open_boxes: list[Node] = []
    word: tuple[Node, int, int] | None = None
    for item in text.split():
        if item == "^":
            word = open_boxes[-1], len(open_boxes[-1].kids) - 1, len(open_boxes[-1].kids)
        elif item in ("]", ")"):
            open_boxes.pop()
        else:
            tag = {"*": 2, "+": 3}.get(item[1], 1)
            line = int(item[1:].strip("*+"))
            above = open_boxes[-1] if open_boxes else None
            late = not nodes or (tag, line) == (nodes[0].tag, nodes[0].line)
            wide = 5.0 if item[0] in "[(hk" else 0.0
            node = Node(KINDS[item[0]], tag, line, 0.0, 0.0, wide, 0.0, 0.0, len(nodes), above, late)
            nodes.append(node)
            if above is not None:
                above.kids.append(node)
            if item[0] in "[(":
                open_boxes.append(node)
    assert word is not None and not open_boxes
    names = {1: "/copy/main.tex", 2: "/copy/main.bbl", 3: "/copy/more.tex"}
    order = reading_order(names, {"/copy/main.tex": lines, "/copy/more.tex": ("some", "more", "text")}.get)
    return Bounds(PageRecord(tuple(nodes), names, **around), order), word


def lines_of(text: str, lines: tuple[str, ...] = MANUSCRIPT, **around: tuple[tuple[int, int], ...]) -> tuple[int, int]:
    """The first and the last line that the word can have been read at."""
    bounds, word = page(text, lines, **around)
    told = bounds.window(*word)
    assert told is not None
    return told[0].first + 1, told[0].last + 1


@pytest.mark.parametrize(
    ("row", "said"),
    [
        ("(5 g2 ^ g3 g4 g5 )", (2, 3)),  # after what was made at line 2, before what was made at 3
        ("(5 ^ g2 g3 g5 )", (2, 2)),  # the first word: no earlier than the paragraph
        ("(5 g2 g3 ^ g5 )", (3, 5)),  # the last: no later than the line that closed the paragraph
        ("(5 g2 x9 r9 ^ x9 r9 g4 g5 )", (2, 4)),  # the end of a run and a rule name a line by chance
        ("(5 g2 g9 ^ g3 g5 )", (2, 3)),  # what does not fit between its neighbours was made at another time
        ("(5 g2 g5 ) (5 ^ g3 g5 )", (2, 3)),  # the first row's end was made last of all
        ("(5 g2 g5 ) (5 ^ g5 )", (2, 5)),  # and says nothing of the row below it either
        ("(5 ^ ) (5 g3 g5 )", (2, 3)),  # what the row below holds was made later
        ("(5 g2 (4 g4 ) ^ g3 g5 )", (2, 3)),  # a box that is younger than what follows it was put there later
        ("(5 g2 g+1 ^ g+1 g3 g5 )", (2, 3)),  # a file that no line reads is before or after nothing here
        ("(5 g2 z3 ^ g3 g5 )", (2, 3)),  # XeTeX puts a kern of no width before the word that it follows
        ("(5 g2 k3 ^ g4 g5 )", (3, 4)),  # any other kern stands where it was made
        ("(5 g3 (2 ^ ) g4 g5 )", (2, 2)),  # a box that was closed at line 2, before the text around it
        ("(5 g2 (3 ^ ) g4 g5 )", (2, 3)),  # one that was closed here
        ("(5 g2 (4 g3 ^ ) g4 g5 )", (3, 4)),
        ("(5 g2 (12 ^ ) g3 g5 )", (2, 3)),  # a box that says nothing of itself is bound by the text around it
        ("[8 (8 g7 ^ g7 g8 ) ]", (7, 7)),  # the text of a float
        ("[8 (8 ^ ) ]", (6, 8)),  # a float whose text says nothing holds all of its environment
    ],
)
def test_a_word_was_read_between_what_was_made_before_and_after_it(row, said):
    """Of a word in a column of a page that was put out at the end of the manuscript."""
    assert lines_of(f"[12 [12 {row} (11 g9 g10 g11 ) ] ]") == said


def test_the_last_paragraph_of_a_page_is_read_no_later_than_the_page_was_put_out():
    """Its rows may name the line the page was put out at, as any head and foot do, but text stands in them or beside."""
    assert lines_of("[11 [11 (5 g2 g4 g5 ) (11 g9 ^ g10 g11 ) ] ]") == (9, 10)
    assert lines_of("[11 [11 (5 g2 g4 g5 ) (11 g9 g10 ^ g11 ) ] ]") == (10, 11)
    assert lines_of("[11 [11 (10 g9 g10 ) (11 ^ ) ] ]") == (10, 11)
    assert lines_of("[5 [5 (5 g2 g3 (4 ^ ) g4 g5 ) ] ]") == (3, 4)


def test_a_row_that_stands_in_no_column_is_a_text_of_its_own():
    """A box that the page itself holds, or a row of a table, is bound by its own nodes."""
    assert lines_of("[12 (12 (5 g2 ^ g3 ) (5 g4 ) ) ]") == (2, 3)


def test_a_head_or_a_foot_was_read_nowhere():
    """Nothing in it or beside it names a line but the one the page was put out at."""
    bounds, word = page("[12 (12 g12 ^ ) [12 (5 g2 g4 g5 ) ] ]")
    assert bounds.window(*word) is None


def test_the_rows_of_a_display_that_the_page_was_put_out_at_the_end_of_are_one_text():
    """TeX read the display whole before it made any of it, so that its rows, with the boxes of a fraction in them, name
    nothing but the line the page was put out at. The row of text above them in the column tells that they are no foot."""
    told: list[tuple[Window, int]] = []
    for rows in ("(8 g8 ^ (8 (8 g8 ) ) ) (8 g8 )", "(8 g8 (8 (8 g8 ^ ) ) ) (8 g8 )", "(8 g8 (8 (8 g8 ) ) ) (8 g8 ^ )"):
        bounds, word = page(f"[8 [8 (5 g2 g4 g5 ) {rows} ] ]")
        said = bounds.window(*word)
        assert said is not None
        told.append(said)
    assert (told[0][0].first + 1, told[0][0].last + 1) == (6, 8)
    assert told[1:] == told[:1] * 2


def test_the_words_of_the_rows_of_one_paragraph_are_one_text():
    """The rows that one line break made name one line and stand one after another; a row of another line is another's."""
    units: list[int] = []
    for rows in ("(5 ^ g2 ) (5 g3 g5 ) (11 g9 )", "(5 g2 ) (5 ^ g3 g5 ) (11 g9 )", "(5 g2 ) (5 g3 g5 ) (11 ^ g9 )"):
        bounds, word = page(f"[12 [12 {rows} ] ]")
        told = bounds.window(*word)
        assert told is not None
        units.append(told[1])
    assert units == [2, 2, 7]


def test_the_page_was_put_out_between_the_pages_around_it_where_another_file_was_read():
    """A bibliography's page names a line of a file that is not the manuscript's: what stands on this page and on the one
    before was read by then, and the page after was put out later."""
    text = "[*7 [*7 (5 g2 ^ g*7 ) ] ]"
    before, after = ((1, 4), (1, 2)), ((1, 11), (1, 12))
    shipped = [page(text, **around)[0].shipped for around in ({}, {"before": before}, {"after": after})]
    assert [(each.first + 1, each.last + 1) for each in shipped if each is not None] == [(5, 12), (5, 12), (5, 11)]
    assert page("[*7 [*7 (*3 g*2 ^ g*7 ) ] ]")[0].shipped is None


def test_what_stands_on_a_page_that_no_node_places_is_told_nothing():
    """All its nodes name lines of a file that is not the manuscript's; the page after it still says by when it was put
    out."""
    text = "[*7 [*7 (*3 g*2 ^ g*7 ) ] ]"
    bounds, word = page(text)
    assert (bounds.shipped, bounds.window(*word), bounds.of_page(), bounds.ends_document()) == (None, None, None, False)
    later = page(text, after=((2, 9), (1, 4)))[0].shipped
    assert later is not None and (later.first + 1, later.last + 1) == (1, 4)
    assert page("[*7 [*7 (5 g2 ^ g4 ) ] ]", after=((1, 3),))[0].shipped == page("[*7 [*7 (5 g2 ^ g4 ) ] ]")[0].shipped


def test_a_node_of_another_file_names_that_file_and_its_line():
    """Unless the line that reads the file closes what the node is of, or no input has its number."""
    bounds, _ = page("[12 [12 (5 g2 ^ g*3 g*0 x*3 g5 ) ] ]")
    assert [bounds.foreign(node) for node in bounds.record.nodes[3:]] == [None, (2, 3), (2, 0), None, None]
    bounds.record.names[2] = "/copy/main.vrb"
    assert bounds.foreign(bounds.record.nodes[4]) is None
    del bounds.record.names[2]
    assert bounds.foreign(bounds.record.nodes[4]) is None
    # On a page put out as that file was read, a node of that line tells it only where every node does.
    assert [
        page(f"[*7 [*7 ({line} g*7 ^ ) ] ]")[0].foreign(Node("g", 2, 7, 0, 0, 0, 0, 0, 3, None, True))
        for line in ("*7", "5")
    ] == [
        (2, 7),
        None,
    ]


def test_a_slide_was_read_whole_by_the_line_that_closes_it():
    """All its nodes name that line; its words are anywhere in the environment that ends there."""
    bounds, _ = page("[5 [5 (5 g5 ^ g5 ) ] ]", SLIDE)
    whole = bounds.of_page()
    assert whole is not None and (whole.first + 1, whole.last + 1) == (2, 5)
    assert bounds.whole and not bounds.ends_document()
    assert page("[4 [4 (4 g4 ^ g4 ) ] ]", SLIDE)[0].of_page() is None  # nothing closes there


def test_a_page_put_out_whole_as_another_file_was_read_holds_what_may_have_been_read_by_then():
    """From the page before it to the page after it; one with a node that tells its line is no such page."""
    around = {"before": ((1, 4),), "after": ((1, 11),)}
    whole = page("[*7 [*7 (*7 g*7 ^ g*7 ) ] ]", **around)[0].of_page()
    assert whole is not None and (whole.first + 1, whole.last + 1) == (4, 11)
    assert page("[*7 [*7 (5 g*7 ^ g*7 ) ] ]", **around)[0].of_page() is None


def test_a_page_all_of_whose_nodes_name_the_end_of_the_document_holds_what_was_kept_for_it():
    """That line closes the document, of which TeX read no more than the end before it printed the page."""
    bounds, _ = page("[7 [7 (7 g7 ^ g7 ) ] ]", SLIDE)
    assert bounds.ends_document()
    assert not page("[7 [7 (5 g5 ^ g7 ) ] ]", SLIDE)[0].ends_document()


@pytest.mark.parametrize(
    ("values", "kept"),
    [
        ([], []),
        ([1, 1, 2, 2], [True, True, True, True]),
        ([1, 9, 2, 3], [True, False, True, True]),
        ([5, 1, 2, 3], [False, True, True, True]),
        ([1, 2, 3, 0], [True, True, True, False]),
    ],
)
def test_what_falls_out_of_the_longest_run_that_never_falls_was_moved(values, kept):
    """A saved box or a footnote's text names a line that its neighbours do not stand around."""
    assert in_order(values) == kept
