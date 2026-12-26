"""unspaced_words: the letters of a script without spaces are told their lines wherever the page and the file part them.

The page parts them at the end of a row, between two fonts, or at each letter of a justified row; the file, at the end of a
line. Neither is where a word ends, so a word of the one is no word of the other.

Run: uv run pytest -q src/limn/platform/tests/test_unspaced_words.py
"""

from itertools import pairwise

import pytest
from hypothesis import given, settings, strategies as st

from limn.platform.read_windows import Window
from limn.platform.tex_order import reading_order
from limn.platform.tex_reader import folded
from limn.platform.unspaced_words import may_adjoin, pieces, reworded
from limn.platform.word_laying import Laying, PlacedWord, claimed

LETTERS = "熱流壁厚温度測定結果表面材料係数実験装置方法概要比較考察"  # each once


def told(rows: list[str], *lines: str, read: range | None = None) -> list[str]:
    """The lines that each word of a paragraph printed in these rows is told, all of them read at any of the lines, or at
    those numbered `read` alone."""
    order = reading_order({1: "/copy/main.tex"}, {"/copy/main.tex": lines}.get)
    window = Window(read.start - 1, read.stop - 2) if read else Window(0, len(lines) - 1)
    words = [
        PlacedWord(0, folded(text), 1, row, 12.0 * row, (row, float(at)), window, line=row)
        for row, texts in enumerate(rows, 1)
        for at, text in enumerate(texts.split())
    ]
    laying = Laying(order, words)
    return [" ".join(str(line) for _, line in came.at) for came in laying.lines(claimed(laying.texts))]


def test_a_row_given_letter_by_letter_is_on_the_line_of_its_clause():
    """A justified row of Japanese is a word for each letter; the clause that holds them all, and no other, is theirs."""
    lines = ("壁の熱について述べる。", "壁の厚さについて述べる。", "壁の色について述べる。")
    assert told(["壁 の 厚 さ に つ い", "て 述 べ る", "壁 の 色"], *lines) == ["2"] * 11 + ["3"] * 3


@pytest.mark.parametrize(
    ("rows", "said"),
    [
        (["測定した結果を表面の温", "度と比べた"], ["1 2", "2"]),
        (["測定した結果を", "表面の温度と比べた"], ["1", "2"]),
        (["測定した結", "果を表面の温度と比べた"], ["1", "1 2"]),
    ],
    ids=["after the line", "at its end", "before it"],
)
def test_a_word_over_the_end_of_a_line_of_the_file_is_on_both_lines(rows, said):
    """The file ends a line within a clause and the page does not: a printed word that holds letters of both is told
    both, one that holds letters of one is told that one."""
    assert told(rows, "測定した結果を", "表面の温度と比べた") == said


def test_latin_letters_and_digits_between_chinese_ones_are_of_the_same_clause():
    """The source writes them right beside each other, and the page sets a space of its own there."""
    lines = ("方法3の結果", "使用Python的方法4進行計算", "方法5の結果")
    assert told(["使用 Python 的 方法 4 進行計算"], *lines) == ["2"] * 6


def test_a_letter_beyond_a_command_is_not_taken_for_the_end_of_the_line_above():
    """What the command prints is not known, so it may be that letter."""
    assert told(["高 方法好"], "温度高", "\\cmd{} 方法好") == ["1 2", "2"]


@pytest.mark.parametrize(
    ("above", "here", "said"),
    [("厚", "さ", True), ("厚", "x", True), ("tex", "の", True), ("two", "words", False), ("漢", "을", False)],
)
def test_only_beside_a_letter_of_a_script_without_spaces_may_two_words_be_one(above, here, said):
    """Two Latin words have a space in the source too, and so has Hangul."""
    assert may_adjoin(above, here) is said


@settings(max_examples=150, deadline=None)
@given(
    st.sets(st.integers(2, len(LETTERS) - 2), max_size=4),
    st.sets(st.integers(1, len(LETTERS) - 1), max_size=12),
    st.sets(st.integers(1, len(LETTERS) - 1), max_size=3),
)
def test_every_word_is_told_the_lines_of_its_letters_wherever_both_are_parted(lines, words, rows):
    """However the file parts a text of letters that all differ in lines, and the page in words and rows, a word is told
    exactly the lines that hold its letters."""
    ends = [0, *sorted(end for end in lines if not {end - 1} & lines), len(LETTERS)]
    source = [LETTERS[first:last] for first, last in pairwise(ends)]
    cuts = sorted({0, len(LETTERS)} | words | rows)
    printed = "".join(("\n" if first in rows else " ") + LETTERS[first:last] for first, last in pairwise(cuts))
    expected = [
        " ".join(str(number) for number, (begin, end) in enumerate(pairwise(ends), 1) if begin < last and first < end)
        for first, last in pairwise(cuts)
    ]
    assert told(printed.strip().split("\n"), *source) == expected


@settings(max_examples=200, deadline=None)
@given(st.text("ab熱流壁", min_size=2, max_size=8), st.lists(st.text("ab熱流壁", min_size=1, max_size=5), max_size=5))
def test_a_piece_is_letters_that_both_hold(text, lines):
    """Each piece is a stretch of the text that its word of the source holds, all of it where it says so."""
    atoms = reading_order({1: "/copy/main.tex"}, {"/copy/main.tex": lines}.get).atoms if lines else None
    if atoms is None:
        return
    for piece in pieces(text, atoms, range(len(atoms.texts))):
        part = text[piece.start : piece.stop]
        assert part and part in atoms.texts[piece.atom]
        assert piece.whole == (part == atoms.texts[piece.atom])


KEPT = (
    "\\begin{abstract}",
    "冬の外壁の温度をLaTeXで記録し、",
    "表面の熱流を比較した。",
    "\\end{abstract}",
    "\\maketitle",
)


@pytest.mark.parametrize(
    ("rows", "said"),
    [
        (["冬の外壁の 温度を", "LaTeX で記録し、表面の 熱流を比", "較した。"], ["2", "2", "2", "2 3", "3", "3"]),
        (["夏の屋根の 湿度を", "計算した。"], ["5"] * 3),
        (["今日は表面の熱流を比較した方法を新しく考えてみることにした。"], ["5"]),
    ],
    ids=["the abstract", "a text of no line", "a longer clause"],
)
def test_a_text_that_a_command_prints_is_told_the_lines_that_hold_its_letters(rows, said):
    """A class keeps the abstract and prints it at \\maketitle, in other pieces than the file has. A clause that only holds
    some words of it is not of it."""
    assert told(rows, *KEPT, read=range(5, 6)) == said


@pytest.mark.parametrize(
    ("runs", "said"),
    [
        (["壁の", "熱流", "と", "温度"], [("壁の熱流", (0, 1)), ("と", (2,)), ("温度", (3,))]),
        (["温度測定結果"], [("温度測定", (0,)), ("結果", (0,))]),
        (["高温度"], [("高温度", (0,))]),
        (["heat", "loss", "壁の熱流"], [("heat", (0,)), ("loss", (1,)), ("壁の熱流", (2,))]),
    ],
    ids=["parted by the page", "one of the page", "an end too short to say anything", "beside words with spaces"],
)
def test_printed_runs_become_the_words_of_the_source(runs, said):
    """Each with the runs it has letters of."""
    source = ("壁の熱流", "温度", "温度測定")
    atoms = reading_order({1: "/copy/main.tex"}, {"/copy/main.tex": source}.get).atoms
    assert reworded(runs, atoms, range(len(atoms.texts))) == said


@settings(max_examples=200, deadline=None)
@given(
    st.lists(st.text("ab熱流壁", min_size=1, max_size=4), max_size=6),
    st.lists(st.text("ab熱流壁", min_size=1, max_size=5), min_size=1, max_size=5),
    st.integers(1, 4),
)
def test_words_of_the_source_have_every_letter_of_the_runs_once_and_name_the_runs_they_are_of(runs, lines, least):
    """Nothing is lost, doubled or moved, whatever the source holds."""
    atoms = reading_order({1: "/copy/main.tex"}, {"/copy/main.tex": lines}.get).atoms
    of = [number for number, run in enumerate(runs) for _ in run]
    at = 0
    for word, numbers in reworded(runs, atoms, range(len(atoms.texts)), least=least):
        assert word == "".join(runs)[at : at + len(word)]
        assert list(numbers) == sorted(set(of[at : at + len(word)]))
        at += len(word)
    assert at == len(of)
