"""copied_files: a file TeX wrote while it read the manuscript and read back is told as the manuscript's own lines
(docs/adr/0107-lines-by-reading-order.md D6).

Run: uv run pytest -q src/limn/platform/tests/test_copied_files.py
"""

import threading
import time
from collections.abc import Iterator, Sequence
from dataclasses import replace

from hypothesis import given, strategies as st

from limn.platform.copied_files import Line, ReadWord, SourceLines, copied
from limn.platform.tex_reader import folded

from helpers_cpu import cpu_budget

MANUSCRIPT = [
    "\\documentclass{article}",
    "\\begin{document}",
    "Heat moves through the wall.",
    "\\begin{example}",
    "\\draw (0,0) rectangle (2,1);",
    "\\node at (1,1) {wall};",
    "\\end{example}",
    "The wall loses heat.",
    "\\end{document}",
]


def words_of(lines: Sequence[str], *, last_ahead: bool = False) -> list[ReadWord]:
    """The words of a file's lines, each in the row of its line. last_ahead: the node behind the last word of a row was
    made as the next line was read, so that line is the likelier one for it."""
    words: list[ReadWord] = []
    for number, line in enumerate(lines, 1):
        for left, text in reversed([*enumerate(reversed(line.split()))]):
            guesses = (number + 1, number) if last_ahead and not left else (number,)
            words.append(ReadWord(len(words), folded(text), number, guesses))
    return words


def told(words: Sequence[ReadWord], lines: Sequence[str]) -> list[tuple[int, list[int], bool]]:
    """For each word that is told: its number, the lines of the manuscript, and whether that is sure."""
    return [(at, [line for _, line in found], sure) for at, found, sure in copied(words, SourceLines({1: lines}))]


def test_the_code_of_an_example_is_told_by_the_lines_it_was_written_on() -> None:
    """Every word of the copy, its lone signs too, is of the manuscript's line that far below the copy's beginning."""
    copy = MANUSCRIPT[4:6]
    words = words_of(copy)
    assert told(words, MANUSCRIPT) == [(word.index, [word.row + 4], True) for word in words]


def test_the_last_word_of_a_row_is_told_with_its_row_where_the_node_behind_it_names_the_next_line() -> None:
    """A line that holds all words of the row is that of each, whatever a word's likelier guess is."""
    words = words_of(MANUSCRIPT[4:6], last_ahead=True)
    assert [found[1] for found in told(words, MANUSCRIPT)] == [[word.row + 4] for word in words]


def test_the_row_tells_a_word_that_the_next_line_holds_too() -> None:
    """The likelier guess of the row's last word is the next line, which has that word; the row's others are not there."""
    manuscript = ["heat wall", "cold wall", "warm wall"]
    words = words_of(manuscript, last_ahead=True)[:4]
    assert [found[1] for found in told(words, manuscript)] == [[1], [1], [2], [2]]


def test_a_row_of_several_lines_is_not_told_the_one_line_that_happens_to_hold_all_its_words() -> None:
    """A paragraph of the copy prints two lines in a row; the third holds both words too, and no node names it."""
    manuscript = ["unique header sentence here", "", "alpha", "beta", "alpha beta"]
    words = words_of(manuscript[:1])
    words += [ReadWord(4 + at, text, 3, (3 + at,)) for at, text in enumerate(("alpha", "beta"))]
    assert {3, 4} <= {line for _, lines, _ in told(words, manuscript)[4:] for line in lines}


def test_a_sign_is_told_with_the_word_beside_it_in_its_row() -> None:
    """A bracket stands on many lines; it is on that of the word in its row, if it may be. One in a row of its own is not
    told the line of the row beside it, but all it may be on."""
    manuscript = ["heat of the wall", "{", "cold wall }", "loss"]
    words = [
        ReadWord(0, "heat", 1, (1,)),
        ReadWord(1, "of", 1, (1,)),
        ReadWord(2, "{", 2, (3, 2)),
        ReadWord(3, "cold", 3, (3,)),
        ReadWord(4, "wall", 3, (3,)),
        ReadWord(5, "}", 3, (4, 3)),
    ]
    assert [found[1] for found in told(words, manuscript)] == [[1], [1], [2, 3], [3], [3], [3]]


def test_two_places_a_line_apart_that_tell_a_word_one_line_leave_it_sure() -> None:
    """Every word may be of the line its nodes name or of the next one, so the copy may begin at either of two places. By
    both, each word is of the line that holds it."""
    words = [replace(word, lines=(word.row, word.row + 1)) for word in words_of(MANUSCRIPT[4:6])]
    assert told(words, MANUSCRIPT) == [(word.index, [word.row + 4], True) for word in words]


def test_a_few_words_of_long_lines_are_no_copy() -> None:
    """The lines a file is copied from are printed nearly whole; a line that merely has the words in it is not."""
    assert told(words_of(["heat wall"]), ["heat of the outer wall of a very large building"]) == []
    assert told(words_of(["heat wall"]), ["heat of the wall"]) == [(0, [1], True), (1, [1], True)]


def test_a_file_that_may_be_a_copy_of_many_places_is_not_told() -> None:
    """Up to four places are all told; of more, none is."""
    words = words_of(["heat wall"])
    assert told(words, ["heat wall"] * 4)[0] == (0, [1, 2, 3, 4], False)
    assert told(words, ["heat wall"] * 5) == []


def test_code_that_is_printed_letter_by_letter_is_told_too() -> None:
    """A listing may set every letter on its own; the letters of a line in one are compared then."""
    letters = [
        ReadWord(at, letter, row, (row,))
        for at, (row, letter) in enumerate(
            (row, letter) for row, line in enumerate(MANUSCRIPT[4:6], 1) for letter in line if letter.isalnum()
        )
    ]
    assert {(tuple(lines), sure) for _, lines, sure in told(letters, MANUSCRIPT)} == {((5,), True), ((6,), True)}


def test_a_copy_of_two_places_that_are_alike_is_told_both() -> None:
    """Where the same example stands twice, no line is sure."""
    twice = [*MANUSCRIPT[:7], *MANUSCRIPT[3:]]
    words = words_of(MANUSCRIPT[4:6])
    assert told(words, twice) == [(word.index, [word.row + 4, word.row + 8], False) for word in words]


def test_a_file_another_program_wrote_is_no_copy() -> None:
    """A bibliography has words of the manuscript, but not its lines."""
    entry = ["Ada Lovelace.", "Heat loss of a wall.", "Journal of Walls, 1843."]
    assert told(words_of(entry), MANUSCRIPT) == []


def test_a_number_alone_tells_no_place() -> None:
    """An item's number stands on many lines; a copy is told by words."""
    assert told([ReadWord(0, "1", 1, (1,))], ["1", "2", "1"]) == []


@given(
    lines=st.lists(
        st.sampled_from(["heat of a wall", "loss", "wall heat", "node at one", ""]), min_size=2, max_size=12
    ),
    begin=st.integers(0, 8),
    count=st.integers(1, 6),
    guesses=st.lists(st.sampled_from([(0,), (0, 1), (1, 0), (0, -1), (-1, 0)]), min_size=1, max_size=4),
)
def test_the_line_a_copied_word_is_written_on_is_among_those_told(
    lines: list[str], begin: int, count: int, guesses: list[tuple[int, ...]]
) -> None:
    """However often the lines of a manuscript repeat, and whichever of two lines the nodes beside a word name first, the
    true place of the copy is one of those told, and it is the only one where the answer is called sure."""
    copy = lines[begin : begin + count]
    words = [
        replace(word, lines=tuple(word.row + off for off in guesses[word.index % len(guesses)]))
        for word in words_of(copy)
    ]
    for at, found, sure in told(words, lines):
        assert begin + words[at].row in found
        assert not sure or found == [begin + words[at].row]


class Interrupted(list[str]):
    """Lines of which the first reading stops after one line until it is let go on; any other goes through."""

    def __init__(self, lines: Sequence[str]) -> None:
        """These lines, not read yet."""
        super().__init__(lines)
        self.reached = threading.Event()
        self.goes_on = threading.Event()

    def __iter__(self) -> Iterator[str]:
        """The lines, one by one."""
        stops = not self.reached.is_set()
        for number, line in enumerate(super().__iter__()):
            if stops and number == 1:
                self.reached.set()
                assert self.goes_on.wait(10)
            yield line


def test_a_second_request_is_told_all_lines_while_the_first_still_reads_them() -> None:
    """Two people pick on one page at once. What the second is answered with is what it would be alone, not what the first
    had read by then: it reads the lines itself, or waits for the first (cached_property has a lock before 3.12)."""
    lines = Interrupted(["heat wall", "cold wall", "warm wall"])
    source = SourceLines({1: lines})
    answers: list[tuple[list[Line], list[Line]]] = []
    first = threading.Thread(target=lambda: source.holding("wall"))
    second = threading.Thread(target=lambda: answers.append(([*source.holding("wall")], [*source.letters()])))
    first.start()
    assert lines.reached.wait(10)
    second.start()
    second.join(0.5)  # as long as an answer without the first may take; one that waits for it comes after
    lines.goes_on.set()
    first.join()
    second.join()
    assert answers == [([(1, 1), (1, 2), (1, 3)],) * 2]


def test_a_file_read_twice_is_looked_through_once() -> None:
    """Its lines are there by both of its numbers, but a copy of them is a copy of one place."""
    manuscript = ["heat of the wall"]
    source = SourceLines({1: manuscript, 3: manuscript}, again=frozenset({3}))
    assert [found for _, found, _ in copied(words_of(manuscript), source)] == [((1, 1),)] * 4


def test_words_whose_lines_lie_far_apart_are_told_quickly() -> None:
    """A damaged record may name any line, and the lines in between are not gone through one by one."""
    manuscript = ["heat of the wall", "cold air", "warm floor"]
    words = [ReadWord(at, text, 1, (1,)) for at, text in enumerate(["heat", "of", "the", "wall"])]
    words += [ReadWord(4, "cold", 1, (50_000_000, 2)), ReadWord(5, "air", 1, (2,))]
    begun = time.process_time()
    assert [found[1] for found in told(words, manuscript)] == [[1]] * 4 + [[2]] * 2
    assert time.process_time() - begun < cpu_budget(0.6)
