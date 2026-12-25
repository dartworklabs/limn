"""traced_pages: what a page of a build is answered with, and how long that answer is kept
(docs/adr/0107-lines-by-reading-order.md).

Run: uv run pytest -q src/limn/platform/tests/test_traced_pages.py
"""

import gzip
from collections.abc import Sequence
from pathlib import Path

from limn.platform.traced_pages import TracedPage, TracedPages
from tests.support.helpers_model_tex import Word

SP = 65781.76  # SyncTeX's units in a point of the page
HEAT = Word(10.0, 12.0, 30.0, 22.0, "heat", frozenset({3}))


def write_record(folder: Path, line: int) -> None:
    """The SyncTeX file of a build of one page, whose one row was made as TeX read line."""
    height, at = int(8 * SP), f"{int(10 * SP)},{int(20 * SP)}"
    page = f"[1,99:0,0:39468956,52625274,0\n(1,{line}:{at}:{int(100 * SP)},{height},0\ng1,{line}:{at}\n)\n]\n"
    head = "SyncTeX Version:1\nInput:1:/copy/main.tex\nMagnification:1000\nUnit:1\nX Offset:0\nY Offset:0\nContent:\n"
    (folder / "main.synctex.gz").write_bytes(gzip.compress(f"{head}{{1\n{page}}}1\nPostamble:\n".encode()))


def answered(pages: TracedPages, folder: Path, source: Sequence[str]) -> TracedPage | None:
    """What pages says of the first page of the build in folder, on which the word heat stands, for a manuscript of these
    lines."""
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
