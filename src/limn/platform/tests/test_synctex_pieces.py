"""synctex_pieces: a long SyncTeX file in pieces, and a piece answers only what the whole file answers alike.

The files here are written by hand in the shape TeX writes; the pieces of real builds are held to the whole file in
src/limn/pins/location/tests/test_pieces_tex.py. The tests that ask the `synctex` command are marked `tex`.

Run: uv run pytest -q src/limn/platform/tests/test_synctex_pieces.py
"""

import gzip
import os
import random
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from limn.platform import synctex_pieces
from limn.platform.synctex_pieces import PIECES_NAME, piece_of_line, piece_of_page, write_pieces

MAIN, PART = "/copy/./main.tex", "/copy/./sec/part.tex"
HEAD = (
    f"SyncTeX Version:1\nInput:1:{MAIN}\nOutput:pdf\nMagnification:1000\nUnit:1\nX Offset:0\nY Offset:0\nContent:\n!9\n"
)
TAIL = "Postamble:\nCount:9\n!9\nPost scriptum:\n"
POINT = 65781  # SyncTeX's units in a point


@pytest.fixture(autouse=True)
def short_pieces(monkeypatch):
    """Split files of any length, into pieces of four pages of which the last opens the next."""
    monkeypatch.setattr(synctex_pieces, "PIECE_PAGES", 4)
    monkeypatch.setattr(synctex_pieces, "PIECE_SHARED", 1)
    monkeypatch.setattr(synctex_pieces, "_long_enough", lambda path: True)


def page(number, *lines, tag=1):
    """Page `number` with a printed line for each of `lines`: a box and in it a kern, a place and math of that line."""
    text = "".join(f"({tag},{n}:9,9:99,9,0\nk{tag},{n}:9,9:1\nx{tag},{n}:9,9\n${tag},{n}:9,9\n)\n" for n in lines)
    return f"{{{number}\n[{tag},{max(lines)}:0,0:999,999,0\n{text}]\n!99\n}}{number}\n"


def folder_with(tmp_path, text, name="main"):
    """A page folder that holds `text` as the SyncTeX file of main.pdf; answers that PDF's path."""
    (tmp_path / f"{name}.synctex.gz").write_bytes(gzip.compress(text.encode()))
    return tmp_path / f"{name}.pdf"


def split(tmp_path, text):
    """folder_with, split; fails the test when the file was left whole."""
    pdf = folder_with(tmp_path, text)
    assert write_pieces(pdf.with_suffix(".synctex.gz"), tmp_path)
    return pdf


def ten_pages():
    """Ten pages of three lines each, 10 to 12 on page 1 and 100 to 102 on page 10; part.tex is opened after page 2."""
    pages = [page(n, 10 * n, 10 * n + 1, 10 * n + 2) for n in range(1, 11)]
    return HEAD + "".join([*pages[:2], f"Input:2:{PART}\n", *pages[2:]]) + TAIL


def piece(first, last):
    """The path a question to the piece of those pages is asked with, below the page folder."""
    return Path(PIECES_NAME) / f"{first}-{last}.pdf"


def test_a_piece_is_the_file_without_the_other_pages(tmp_path):
    """Every piece reads as the whole with its other pages cut out: the head, the inputs opened later and the end stay
    where they were, and neighbours share a page."""
    text = ten_pages()
    split(tmp_path, text)
    files = {path.name for path in (tmp_path / PIECES_NAME).glob("*.gz")}
    assert files == {"1-4.synctex.gz", "4-7.synctex.gz", "7-10.synctex.gz"}
    for name in files:
        first, last = map(int, name.split(".")[0].split("-"))
        without = text
        for number in {*range(1, 11)} - {*range(first, last + 1)}:
            without = re.sub(rf"^\{{{number}\n.*?^\}}{number}\n", "", without, flags=re.M | re.S)
        assert gzip.decompress((tmp_path / PIECES_NAME / name).read_bytes()).decode() == without


def test_a_point_is_asked_of_a_piece_that_holds_its_page(tmp_path):
    """Any page the file has goes to one of its pieces, and a page it has not to the whole file."""
    pdf = split(tmp_path, ten_pages())
    assert piece_of_page(pdf, 4) == tmp_path / piece(1, 4)
    assert piece_of_page(pdf, 5) == tmp_path / piece(4, 7)
    assert piece_of_page(pdf, 11) == pdf


@pytest.mark.parametrize(
    ("line", "asked"),
    [
        (21, piece(1, 4)),  # a line of page 2 with records of its own
        (25, piece(1, 4)),  # none of its own: 22 and 28 to 30 may answer, pages 2 and 3
        (45, piece(4, 7)),  # pages 4 and 5
        (102, piece(7, 10)),  # the last line of the file
        (103, None),  # past it: where the command stops looking differs between the whole and a piece
        (500, None),  # nothing near
    ],
)
def test_a_line_is_asked_of_a_piece_that_holds_all_it_depends_on(tmp_path, line, asked):
    """A line goes to the piece that holds the pages of every line that may answer it, by either spelling of the file."""
    pdf = split(tmp_path, ten_pages())
    for name in (MAIN, "/copy/main.tex"):
        assert piece_of_line(pdf, name, line) == (tmp_path / asked if asked else pdf)


def test_a_line_printed_on_pages_far_apart_is_asked_of_the_whole_file(tmp_path):
    """A macro's line prints on pages 1 and 9: no piece has both, and one alone would answer half."""
    pages = "".join(page(n, *((10 * n, 200) if n in (1, 9) else (10 * n,))) for n in range(1, 11))
    pdf = split(tmp_path, HEAD + pages + page(11, 300) + TAIL)
    assert piece_of_line(pdf, MAIN, 200) == pdf
    assert piece_of_line(pdf, MAIN, 20) == tmp_path / piece(1, 4)


def test_a_file_read_twice_is_asked_of_a_piece_only_where_both_readings_are(tmp_path):
    """Two inputs of one name: which of them the command answers from is not known, so both have to be in the piece."""
    again = f"Input:2:{MAIN}\n"
    first, second = [page(n, 10 * n) for n in range(1, 4)], [page(n, 10 * n) for n in range(5, 9)]
    text = HEAD + "".join([*first, again, page(4, 30, 31, tag=2), *second]) + TAIL
    pdf = split(tmp_path, text)
    assert piece_of_line(pdf, MAIN, 30) == tmp_path / piece(1, 4)
    assert piece_of_line(pdf, MAIN, 80) == pdf


def test_an_input_or_a_name_the_file_does_not_list_is_asked_of_the_whole_file(tmp_path):
    """No page is known for part.tex, which prints nothing, or for a name that only ends as an input's does."""
    pdf = split(tmp_path, ten_pages())
    for name in (PART, "main.tex", "/elsewhere/main.tex"):
        assert piece_of_line(pdf, name, 10) == pdf


def test_a_record_of_an_input_the_file_does_not_list_leaves_the_others_as_they_are(tmp_path):
    """LuaTeX 1.17 and 1.18 write any number as the input of a kern between two letters: the file is split all the same,
    and no line of an input it lists is asked elsewhere for it."""
    pdf = split(tmp_path, ten_pages().replace("x1,51:", "k10042,14899:9,9:-1\nx1,51:"))
    assert piece_of_line(pdf, MAIN, 51) == piece_of_page(pdf, 5) == tmp_path / piece(4, 7)
    assert piece_of_line(pdf, MAIN, 14899) == pdf


@pytest.mark.parametrize(
    "text",
    [
        HEAD + "".join(page(n, n) for n in range(1, 5)) + TAIL,  # one piece would hold every page
        ten_pages().replace(TAIL, "<7\n(1,5:0,0:9,9,0\nx1,5:0,0\n)\n>\n" + TAIL),  # a form, on whatever page calls it
        ten_pages().replace(
            "!99\n}5\n", "{6\n!99\n}5\n!99\n}5\n"
        ),  # a page inside a page, as LuaTeX writes a box saved there
        ten_pages().replace("{5\n", "{3\n").replace("}5\n", "}3\n"),  # pages out of order
        ten_pages().replace("!99\n}5\n", f"Input:7:{PART}\n!99\n}}5\n"),  # an input inside a page
        ten_pages().partition("}10\n")[0],  # the last page has no end
    ],
)
def test_a_file_laid_out_otherwise_is_left_whole(tmp_path, text):
    """Nothing is split, nothing of the attempt is left, and every question goes to the whole file."""
    pdf = folder_with(tmp_path, text)
    assert not write_pieces(pdf.with_suffix(".synctex.gz"), tmp_path)
    assert sorted(path.name for path in tmp_path.iterdir()) == ["main.synctex.gz"]
    assert piece_of_page(pdf, 2) == piece_of_line(pdf, MAIN, 20) == pdf


def test_a_short_file_a_damaged_one_and_a_full_disk_leave_the_build_whole(tmp_path, monkeypatch):
    """A file below the length worth splitting, one cut short, none at all, and a piece that cannot be written."""
    pdf = folder_with(tmp_path, ten_pages())
    synctex = pdf.with_suffix(".synctex.gz")
    good = synctex.read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(synctex_pieces.GzipFile, "writelines", lambda *_: (_ for _ in ()).throw(OSError("disk full")))
        assert not write_pieces(synctex, tmp_path)
    synctex.write_bytes(good[:-20])
    assert not write_pieces(synctex, tmp_path)
    synctex.unlink()
    assert not write_pieces(synctex, tmp_path)
    monkeypatch.undo()
    synctex.write_bytes(good)
    assert not write_pieces(synctex, tmp_path)
    assert [path.name for path in tmp_path.iterdir()] == ["main.synctex.gz"]


def test_pieces_that_are_gone_or_not_readable_are_not_asked(tmp_path):
    """A piece taken away, an index of another format and a damaged one: the whole file answers."""
    pdf = split(tmp_path, ten_pages())
    index = tmp_path / PIECES_NAME / synctex_pieces.INDEX_NAME
    good = index.read_bytes()
    (tmp_path / PIECES_NAME / "1-4.synctex.gz").unlink()
    assert piece_of_line(pdf, MAIN, 20) == pdf
    assert piece_of_line(pdf, MAIN, 60) == tmp_path / piece(4, 7)
    damages = (b"", b"Limn SyncTeX pieces 9" + good[21:], good[: len(good) // 2], good.replace(b" ", b" x"))
    for tick, damaged in enumerate(damages, 1):
        index.write_bytes(damaged)
        os.utime(index, (tick, tick))  # two writes in one tick of the clock would read as one version
        assert piece_of_line(pdf, MAIN, 60) == piece_of_page(pdf, 5) == pdf


# ---------------------------------------------------------------- Against the command itself


def records(rng, depth, lines, in_line=False):
    """Boxes and records in any order and nesting, each of an (input, line) of `lines`, some boxes without a size."""
    out = []
    for _ in range(rng.randint(0, 6)):
        (tag, line), h, v = rng.choice(lines), rng.randint(0, 300) * POINT, rng.randint(9, 700) * POINT
        if depth and rng.random() < 0.35:
            shape, (wide, high) = (
                rng.choice(("()", "()", "[]")),
                rng.choice(((50, 9), (200, 9), (0, 0), (0, 9), (50, 0))),
            )
            inner = records(rng, depth - 1, lines, shape == "()")
            out.append(f"{shape[0]}{tag},{line}:{h},{v}:{wide * POINT},{high * POINT},0\n{inner}{shape[1]}\n")
        elif in_line and rng.random() < 0.05:
            out.append(f"f7:{h},{v}\n")  # a form is called for; the engines leave its boxes out of the file
        else:
            kind = rng.choice("xxkkggg$rhv")
            if kind == "k" and rng.random() < 0.2:
                tag, line = rng.choice(((0, 0), (99, line), (10042, 14899)))  # as LuaTeX 1.17 writes some
            size = {"k": f":{POINT}", "r": f":{POINT},{POINT},0", "h": ":0,0,0", "v": f":{POINT},0,0"}.get(kind, "")
            out.append(f"{kind}{tag},{line}:{h},{v}{size}\n")
    return "".join(out)


def any_file(rng):
    """A SyncTeX file of 5 to 24 pages whose lines rise with the pages, with strays, and its pages, inputs and last line."""
    count, step = rng.randint(5, 24), rng.choice((3, 8, 20, 60))
    names = [MAIN, PART, "/copy/./part.tex", *([MAIN] if rng.random() < 0.3 else [])]
    late = rng.randint(1, count)
    out = [HEAD.replace("Output:", f"Input:2:{PART}\nOutput:")]

    def near(number):
        """A line about where page `number` stands in its file, or now and then any line."""
        return rng.randint(1, count * step) if rng.random() < 0.03 else max(1, int(number * step + rng.gauss(0, step)))

    for number in range(1, count + 1):
        if number == late:
            out += [f"Input:{tag}:{name}\n" for tag, name in enumerate(names, 1) if tag > 2]
        tags = [1, 1, 2, *(range(3, len(names) + 1) if number >= late else ())]
        lines = [(rng.choice(tags), near(number)) for _ in range(12)]
        body = "".join(records(rng, 3, lines) for _ in range(3))
        out.append(f"{{{number}\n[1,{near(number)}:0,0:{600 * POINT},{800 * POINT},0\n{body}]\n!9\n}}{number}\n")
    return "".join([*out, TAIL]), count, names, count * step


def told(*asked):
    """What `synctex` prints when asked so, without the line that repeats the path it was asked with."""
    done = subprocess.run(["synctex", *asked], capture_output=True, text=True, check=False, timeout=60)
    return [line for line in done.stdout.splitlines() if not line.startswith("Output:")]


def needs_synctex():
    """Skip without the command, or fail where the run says TeX has to be there (helpers.needs_tex)."""
    if shutil.which("synctex") is None:
        assert os.environ.get("LIMN_TEST_REQUIRE_TEX") != "1", "synctex required but not installed"
        pytest.skip("synctex not available")


@pytest.mark.tex
@pytest.mark.parametrize(
    ("third", "sixth", "line"),
    [
        # the kern and the glue that end line 31's box do not answer it: line 32, on page 6, does
        ("(1,31:9,99:99,9,0\nk1,30:9,99:1\nk1,31:9,99:1\ng1,31:9,99\n)\n", "(1,32:9,99:99,9,0\nx1,32:9,99\n)\n", 31),
        # line 31 is five lines above 36, and the command gives up at 41 before it gets there if 40 is the last line
        ("(1,30:9,99:99,9,0\nk1,31:9,99:1\nh1,40:9,99:0,0,0\n)\n", "(1,60:9,99:99,9,0\nx1,60:9,99\n)\n", 36),
    ],
)
def test_a_line_whose_answer_a_piece_would_change_is_asked_of_the_whole_file(tmp_path, third, sixth, line):
    """Two ways a piece answers otherwise than the whole, both met on real builds: the nearest line with a record is one
    the command passes over, and the piece ends before the command has looked far enough."""
    needs_synctex()
    wide = 999 * POINT
    sheets = {3: third, 6: sixth, 8: "(1,80:9,99:99,9,0\nx1,80:9,99\n)\n"}
    pages = "".join(f"{{{n}\n[1,9:0,0:{wide},{wide},0\n{sheets.get(n, '')}]\n!9\n}}{n}\n" for n in range(1, 11))
    pdf = split(tmp_path, HEAD + pages + TAIL)
    asked = f"{line}:0:{MAIN}"
    of_whole = told("view", "-i", asked, "-o", str(pdf))
    assert told("view", "-i", asked, "-o", str(tmp_path / piece(1, 4))) != of_whole
    assert piece_of_line(pdf, MAIN, line) == pdf


@pytest.mark.tex
@given(seed=st.integers(0, 2**32))
@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_a_piece_answers_as_the_whole_file_does(tmp_path_factory, seed):
    """Whatever stands in the file and whatever is asked - a line with records, without, between two, past the end, of a
    file read twice; any point of any page - the command's answer from the piece chosen is its answer from the whole."""
    needs_synctex()
    rng = random.Random(seed)
    text, count, names, last = any_file(rng)
    pdf = split(tmp_path_factory.mktemp("any"), text)
    for _ in range(12):
        name, line = rng.choice(names), rng.randint(1, last + 60)
        asked = "%d:0:%s" % (line, rng.choice((name, name.replace("/./", "/"))))
        at = piece_of_line(pdf, asked.split(":")[2], line)
        if at != pdf:
            assert told("view", "-i", asked, "-o", str(at)) == told("view", "-i", asked, "-o", str(pdf)), (
                asked,
                at.name,
            )
    for _ in range(4):
        number, x, y = rng.randint(1, count), rng.uniform(-9, 609), rng.uniform(-9, 809)
        whole, part = (
            told("edit", "-o", "%d:%.2f:%.2f:%s" % (number, x, y, at)) for at in (pdf, piece_of_page(pdf, number))
        )
        assert part == whole, (number, x, y)
