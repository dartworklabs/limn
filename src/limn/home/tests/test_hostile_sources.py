"""Whoever pushes to a repository writes the sources a home reads for titles. None of them may hold the home up: Python
runs nothing else while a pattern looks."""

import time

import pytest

from limn.home.manuscript_parse import is_main, reads, title_in

SIZE = 512 << 10  # of one file that is read
PIECES = [
    "\\title",
    "\\title[",
    "\\title{",
    "\\title   ",
    "\\thanks[",
    "\\thanks{",
    "\\input",
    "\\input[",
    "\\input{",
    "\\input{}{",
    "\\input{a}  ",
    "\\includegraphics[   ",
    " ",
    "%",
    "\\\\%",
    "{",
    "}{",
    "#set document",
    "#show : ",
    "#show: a.",
    "title:",
    'title: "',
    'title: "\\\\',
    "title: [",
    'image("',
    "include ",
]


@pytest.mark.parametrize("name", ["main.tex", "other.typ"])
@pytest.mark.parametrize("piece", PIECES)
def test_no_source_takes_long_to_read(name: str, piece: str) -> None:
    """One piece over and over, alone and after the start of a title. A pattern that looks again from every place would
    take minutes."""
    for text in (piece * (SIZE // len(piece)), "\\title{" + piece * (SIZE // len(piece)), piece + " " * SIZE):
        began = time.process_time()
        is_main(name, text)
        title_in(name, text)
        reads(name, text)
        assert time.process_time() - began < 2
