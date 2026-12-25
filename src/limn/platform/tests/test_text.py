"""limn.platform.text - the one rule by which Limn numbers the lines of a text (docs/adr/0095-lines-end-at-lf.md).

Run: uv run pytest -q src/limn/platform/tests/test_text.py
"""

import io

from hypothesis import given, strategies as st

from limn.platform.text import split_lines, split_lines_with_ends

# Every character str.splitlines() ends a line at, letters and a blank.
ANY_TEXT = st.text(alphabet=st.sampled_from("\r\n\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029ab 가"), max_size=60)


def test_a_line_ends_at_lf_crlf_and_a_lone_cr_alone():
    """Every other character some program ends a line at stays in its line; an end after the last line starts none."""
    text = "one\r\ntwo\rthree\n\nfour\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029still four\n"
    assert split_lines(text) == ["one", "two", "three", "", "four\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029still four"]
    assert (split_lines(""), split_lines("\n"), split_lines("a")) == ([], [""], ["a"])


@given(ANY_TEXT)
def test_the_lines_are_those_python_reads_from_a_file(text):
    """The lines a file object in text mode yields, which is how a script, and TeX by the same three ends, reads it."""
    read = io.TextIOWrapper(io.BytesIO(text.encode("utf-8")), encoding="utf-8")
    assert split_lines(text) == [line.removesuffix("\n") for line in read]


@given(ANY_TEXT)
def test_the_lines_with_their_ends_are_the_text(text):
    """Joined they give the text back, and without their ends they are split_lines."""
    pieces = split_lines_with_ends(text)
    assert "".join(pieces) == text
    assert [piece.rstrip("\r\n") for piece in pieces] == split_lines(text)
