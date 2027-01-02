"""traced_pages: what a page of a build is answered with, and how long that answer is kept
(docs/adr/0107-lines-by-reading-order.md).

Run: uv run pytest -q src/limn/platform/tests/test_traced_pages.py
"""

import gzip
from collections.abc import Sequence
from pathlib import Path

import pytest

from limn.platform.traced_pages import TracedPage, TracedPages

from helpers_model_tex import Word

SP = 65781.76  # SyncTeX's units in a point of the page
HEAT = Word(10.0, 12.0, 30.0, 22.0, "heat", frozenset({3}))


def write_record(folder: Path, line: int) -> None:
    """The SyncTeX file of a build of one page, whose one row was made as TeX read line. It takes the place of the one
    before, as a build's does: one written over it within a tick of the disk's clock would look like the same file."""
    height, at = int(8 * SP), f"{int(10 * SP)},{int(20 * SP)}"
    page = f"[1,99:0,0:39468956,52625274,0\n(1,{line}:{at}:{int(100 * SP)},{height},0\ng1,{line}:{at}\n)\n]\n"
    head = "SyncTeX Version:1\nInput:1:/copy/main.tex\nMagnification:1000\nUnit:1\nX Offset:0\nY Offset:0\nContent:\n"
    written = folder / "new.synctex.gz"
    written.write_bytes(gzip.compress(f"{head}{{1\n{page}}}1\nPostamble:\n".encode()))
    written.replace(folder / "main.synctex.gz")


def answered(pages: TracedPages, folder: Path, source: Sequence[str]) -> TracedPage | None:
    """What pages says of the first page of the build in folder, on which the word heat stands, for a manuscript of these
    lines."""
    if not (folder / "main.pdf").exists():
        (folder / "main.pdf").touch()
    return pages.read(folder / "main.pdf", 1, lambda: [HEAT], lambda _: source)


def test_a_word_is_told_its_line(tmp_path):
    """The one word of the page came from the line that holds it."""
    write_record(tmp_path, 3)
    got = answered(TracedPages(), tmp_path, ["\\begin{document}", "", "heat", "", "\\end{document}"])
    assert got is not None and got.came[0] is not None
    assert got.came[0].at == ((1, 3),)


def test_a_manuscript_that_is_not_read_to_its_end_tells_no_word(tmp_path):
    """Its page is asked for by SyncTeX's points: the words that were not read may be the ones that are printed."""
    write_record(tmp_path, 3)
    more = "\\newcommand{\\more}[1]{#1" + " heat" * 300 + "}\\begin{document}"
    source = [more, "", "heat", "", "\\more{x} " * 3_000 + "\\end{document}"]
    assert answered(TracedPages(), tmp_path, source) is None


def test_a_record_written_anew_beside_the_same_pdf_is_read_anew(tmp_path):
    """A build may leave the PDF's bytes as they were and write another record: what the old one told is not kept."""
    pages, source = TracedPages(), ["\\begin{document}", "heat", "", "heat", "\\end{document}"]
    write_record(tmp_path, 2)
    first = answered(pages, tmp_path, source)
    write_record(tmp_path, 4)
    second = answered(pages, tmp_path, source)
    assert first is not None and first.came[0] is not None and first.came[0].at == ((1, 2),)
    assert second is not None and second.came[0] is not None and second.came[0].at == ((1, 4),)


def test_a_page_of_a_build_that_is_replaced_while_it_is_read_is_not_kept(tmp_path):
    """The record is the old build's, and the lines may be the new one's."""
    pages, source = TracedPages(), ["\\begin{document}", "heat", "", "heat", "\\end{document}"]
    pdf = tmp_path / "main.pdf"
    pdf.touch()
    write_record(tmp_path, 2)

    def read(_: str) -> Sequence[str]:
        """The manuscript's lines, after another build came in between."""
        (tmp_path / "new.pdf").write_bytes(b"new")
        (tmp_path / "new.pdf").replace(pdf)
        write_record(tmp_path, 4)
        return source

    assert pages.read(pdf, 1, lambda: [HEAT], read) is None
    after = answered(pages, tmp_path, source)
    assert after is not None and after.came[0] is not None and after.came[0].at == ((1, 4),)


@pytest.mark.parametrize(("slides", "words", "kept"), [(300, 1, True), (40, 500, False)])
def test_more_slides_than_pages_of_a_manuscript_are_kept(tmp_path, slides, words, kept):
    """The pins of a deck ask for each of its slides at once, and a slide has few words: three hundred are kept, where
    forty full pages are not."""
    pages, source, asked = TracedPages(), ["\\begin{document}", "heat", "\\end{document}"], []

    def ask(number: int) -> None:
        """Ask for the page of build `number`, and note it when its words are read."""
        folder = tmp_path / str(number)
        if not folder.exists():
            folder.mkdir()
            write_record(folder, 2)
            (folder / "main.pdf").touch()
        pages.read(folder / "main.pdf", 1, lambda: asked.append(number) or [HEAT] * words, lambda _: source)

    for number in (*range(slides), 0):
        ask(number)
    assert (asked.count(0) == 1) is kept
