"""limn.platform.text - the one rule by which Limn numbers the lines of a text (docs/adr/0095-lines-end-at-lf.md), and
the text of a TeX file that is not UTF-8.

Run: uv run pytest -q src/limn/platform/tests/test_text.py
"""

import io

import pytest
from hypothesis import given, strategies as st

from limn.platform.text import manuscript_text, split_lines, split_lines_with_ends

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


@pytest.mark.parametrize(
    ("text", "encoding"),
    [
        ("Wärmeverlust 한글", "utf-8"),
        ("\\usepackage[latin1]{inputenc}\nWärme — geht", "cp1252"),
        ("\\usepackage[latin2]{inputenc}\nciepło ścian", "iso8859-2"),
        ("\\usepackage[koi8-r]{inputenc}\nтепло", "koi8-r"),
        ("\\inputencoding{cp1251}\nтепло", "cp1251"),
        ("no declaration: 열이 벽을 지난다", "cp949"),
        ("no declaration: Wärme, größer", "cp1252"),
        ("\\section{壁の熱}\n熱は壁を通り抜ける。", "euc_jp"),
        ("\\section{壁の熱}\n熱は壁を通り抜ける。", "cp932"),
        ("\\section{壁の熱}\n熱は壁を通り抜ける。", "iso2022_jp"),
        ("\\title{論文のタイトル}", "cp932"),
        ("\\begin{CJK*}{GBK}{song}\n热量通过墙体，这是我们的结果。", "gb18030"),
        ("\\begin{CJK*}{Bg5}{ming}\n熱量通過牆體，這是我們的結果。", "big5"),
        ("부록 초점조절장치 코드", "cp949"),
    ],
)
def test_a_tex_file_of_before_utf_8_is_read_as_the_encoding_it_is_in(text, encoding):
    """The encoding a file declares, else that of the language its letters tell, Korean where that makes Hangul or nothing
    tells another, else Western European."""
    assert manuscript_text(text.encode(encoding)) == text


@given(st.text("的是不了在有中熱墙壁\n a1", min_size=1, max_size=60))
def test_no_encoding_of_two_bytes_moves_the_number_of_a_line(text):
    """The second byte of a letter may be an ASCII one, and none is taken for the end of a line."""
    for encoding in ("gb18030", "euc_jp", "cp932"):
        read = manuscript_text(text.encode(encoding, errors="ignore"))
        assert read is not None and read.count("\n") == text.count("\n")


def test_a_stray_byte_makes_no_other_encoding_of_a_utf_8_file():
    """One byte pasted from elsewhere is one letter that is not known; the others stay."""
    text = manuscript_text("열이 벽을 ".encode() + b"\xe4" + " 지난다\n둘째 줄".encode())
    assert text == "열이 벽을 \ufffd 지난다\n둘째 줄"


@pytest.mark.parametrize(
    "raw",
    ["\\section{한글}".encode("utf-16"), b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff", b"\xff\xd8\xff\xe0\x00\x10JFIF"],
)
def test_what_tex_cannot_read_as_text_is_no_text(raw):
    """UTF-16 and pictures have no lines a pin could name."""
    assert manuscript_text(raw) is None


def test_the_mark_dos_ended_a_file_with_does_not_make_it_a_picture():
    """An old editor's last byte is no control character of the text."""
    assert manuscript_text(b"gr\xf6\xdfer\r\n\x1a") == "größer\r\n\x1a"


@given(st.binary(max_size=80))
def test_the_lines_of_any_bytes_are_those_tex_counts(raw):
    """Whatever the encoding is taken for, the bytes that end a line do, and no others."""
    text = manuscript_text(raw)
    if text is not None:
        assert len(split_lines(text)) == len(split_lines(raw.decode("latin-1")))
