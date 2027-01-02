"""Whether the words of a drag are written in another file than the one SyncTeX names (other_files.other_file), and
which other place holds them about as well (tex_words.text_rival)."""

from dataclasses import replace

import pytest

from limn.pins.location.other_files import InOtherFile, Weighed, other_file
from limn.pins.location.range_choice import Traced
from limn.pins.location.tex_words import text_rival

VOLES = [("voles", 9.0), ("amber", 1.0)]
HALVES = [("amber", 1.0), ("voles", 1.0)]


@pytest.mark.parametrize(
    "weights, lines, place",
    [
        (VOLES, ["amber voles", "", "voles", "x", "voles amber"], 5),
        (VOLES, ["amber voles", "", "voles", "x", "voles"], 3),
        (VOLES, ["amber voles", "", "amber", "x"], None),
        (HALVES, ["amber voles", "", "x", "amber", "voles"], 4),
        (HALVES, ["amber voles", "", "amber", "x", "voles"], None),
        (HALVES, ["amber voles", "voles", "x"], None),
        (HALVES, ["amber voles", "voles amber"], 2),
        ([], ["amber voles", "", "voles amber"], None),
    ],
    ids=[
        "the best",
        "the first of two",
        "too few",
        "lines in a row",
        "lines apart",
        "below",
        "right below",
        "no words",
    ],
)
def test_a_rival_is_the_best_run_of_lines_outside_the_answer(weights, lines, place):
    """The answer is line 1 and holds every word. Lines in a row that hold a word are one place, the answer's own line
    lends a place nothing, and a place counts when it holds all but a small part of the words' weight."""
    assert text_rival(weights, lines, (1, 1), 1.0) == place


def test_the_answer_lends_no_word_to_the_line_above_it():
    """A line above the answer that holds half of the words is no rival, though the answer below it holds them all."""
    assert text_rival(HALVES, ["amber", "amber voles"], (2, 2), 1.0) is None


def traced(line, score, **changed):
    """An answer of the text path on one line, neither weak nor split."""
    answer = Traced("text", line, line, score, line, line, "paragraph", [], "raw", weak=False, split=None)
    return replace(answer, **changed)


HOME = ["\\maketitle", "", "Nothing of it.", "", "And no more."]
TITLE = Weighed(["\\title{Amber Voles}"], [("Amber", 1.0), ("Voles", 1.0)], traced(1, 1.0))


def asked(here, there, home=HOME, synctex=(1, 1)):
    """other_file for the drag "Amber Voles": the index of the file that wrote it, or the answer that stayed."""
    match other_file(here, home, synctex, there, "Amber Voles"):
        case InOtherFile(index, _answer):
            return index
        case answer:
            return answer


def test_the_words_are_taken_from_the_one_file_that_writes_them():
    """The best answer wins wherever its file stands in the list. SyncTeX's own lines may hold the words, and an answer
    whose words stand on the lines beside it is one too."""
    here = traced(1, None, via="synctex")
    other = Weighed(["Nothing."], TITLE.tw, None)
    poor = Weighed(["Voles"], TITLE.tw, traced(1, 0.5))
    beside = Weighed(["Amber", "\\and", "Voles"], TITLE.tw, traced(2, 1.0))
    assert asked(here, [TITLE]) == 0
    assert asked(here, [other, poor, TITLE]) == 2
    assert asked(here, [TITLE], home=["Amber Voles"]) == 0
    assert asked(here, [beside]) == 0


@pytest.mark.parametrize(
    "there, home",
    [
        ([], HOME),
        ([replace(TITLE, traced=traced(1, 0.2, weak=True))], HOME),
        ([replace(TITLE, traced=traced(1, None))], HOME),
        ([TITLE, Weighed(["Amber"], TITLE.tw, traced(1, 0.95))], HOME),
        ([TITLE, Weighed(["x", "Amber Voles"], TITLE.tw, None)], HOME),
        ([TITLE], ["\\maketitle", "", "Amber Voles"]),
    ],
    ids=["no file", "a weak answer", "nothing weighed", "two answers", "a file without an answer", "the same file"],
)
def test_words_in_two_places_or_none_move_nothing(there, home):
    """SyncTeX's answer stays as it is when no file has a sure answer, and when another place has the words too."""
    here = traced(1, None, via="synctex")
    assert asked(here, there, home) == here


def test_a_sentence_that_repeats_a_title_names_both_places():
    """The text answer on lines 3-5 stays, with SyncTeX's line named beside it. An answer that has a split, is weak, is
    SyncTeX's own, holds SyncTeX's line or holds clearly more of the words stays as it was."""
    here = traced(4, 0.95, lo=3, hi=5)
    home = [*HOME, ""]
    poor = Weighed(["Voles"], TITLE.tw, traced(1, 0.5))
    for line in (1, 2, 6):
        assert asked(here, [TITLE], home, (line, line)) == replace(here, split=(4, line))
    for line in (3, 5):
        assert asked(here, [TITLE], home, (line, line)) == here
    for changed in ({"split": (4, 9)}, {"weak": True}, {"via": "synctex"}):
        stays = replace(here, **changed)
        assert asked(stays, [TITLE], home) == stays
    assert asked(here, [poor], home) == here
