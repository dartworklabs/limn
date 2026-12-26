"""The SyncTeX file of a long build in pieces of a few pages, so that one answer costs what a few pages cost.

Each run of the `synctex` command reads the whole file it is given, whatever it is asked. A build therefore leaves,
beside that file, copies of it that each lack the other pages (write_pieces), and a question is put to a copy when that
copy is certain to give the whole file's answer (piece_of_page, piece_of_line) - otherwise to the whole file. Every
answer is still the command's own (docs/adr/0100-synctex-pieces.md).
"""

import os
import re
import shutil
import zlib
from array import array
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from functools import lru_cache
from gzip import GzipFile
from itertools import pairwise
from pathlib import Path

from limn.platform.synctex import SYNCTEX_MAX_BYTES, whole_lines

# The folder of the pieces inside a build's page folder. A piece is named by its first and last page
# ("13-28.synctex.gz"); the index says what each holds and is written last, so a folder without one has no pieces.
PIECES_NAME = "synctex-pages"
INDEX_NAME = "index"
_INDEX_HEAD, _INDEX_END = b"Limn SyncTeX pieces 1", b"end"
# A piece holds PIECE_PAGES pages, and the last PIECE_SHARED of them open the next piece too: what stands on both sides
# of a page break, or a few pages apart, is then whole in one of the two.
PIECE_PAGES = 16
PIECE_SHARED = 4
# A SyncTeX file is split when it decompresses to this or more. One run on 1 MiB takes about 20 ms, of which starting the
# command is a few; a shorter file has little to gain. It bounds what every piece repeats (_Pieces) as well.
SPLIT_MIN_BYTES = 1024 * 1024
# For a line with no record of its own the command tries the lines up to 49 above and below it. A question whose nearest
# sure record is farther than this is left to the whole file, so that the exact limit need not be known.
NEAR_LINES = 40

_SHEET_EDGE = re.compile(rb"^(?:\{(?P<open>\d+)|\}(?P<shut>\d+))$", re.MULTILINE)
_INPUT = re.compile(rb"^Input:(\d+):(.+)$", re.MULTILINE)
# "<tag>,<line>" of every record that names a line, whatever its kind.
_RECORD = re.compile(rb"^\D(\d+,\d+)[:,]", re.MULTILINE)
# "<tag>,<line>" of records the command answers their line with wherever they stand. It passes others over by rules of
# its own - every box that holds something, a place (x) at the start of a box, a kern and a glue at the end of one - and
# those are not known here: a rule and math are sure, a kern or a glue is when a record other than a glue follows it in
# its box, and a place is right after a record of another kind. What this leaves out only widens the pages asked for.
_SURE_RECORDS = (
    re.compile(rb"^[$r](\d+,\d+)[:,]", re.MULTILINE),
    re.compile(rb"^[kg](\d+,\d+)[:,].*\n(?=[xk$rh]\d)", re.MULTILINE),
    re.compile(rb"^[kg$rh]\d.*\n(?=x(\d+,\d+)[:,])", re.MULTILINE),
)


class _NotSplit(ValueError):
    """The file is not one that write_pieces takes apart: it is short, or not laid out as it expects."""


def _parts(path: Path) -> Iterator[tuple[int, bytes]]:
    """The text of the SyncTeX file at path in its order, cut at the pages: (page, a whole page's text) and
    (0, text outside the pages). Joined, the parts are the file. Raises as whole_lines does, and _NotSplit for a page
    that opens inside another, closes as another or never closes."""
    page = 0
    held: list[bytes] = []
    for block in whole_lines(path):
        at = 0
        for edge in _SHEET_EDGE.finditer(block):
            if edge["open"]:
                if page:
                    raise _NotSplit("a page inside a page")
                yield 0, block[at : edge.start()]
                page, at = int(edge["open"]), edge.start()
            else:
                if not page or int(edge["shut"]) != page:
                    raise _NotSplit("a page that closes as another")
                end = edge.end() + 1
                yield page, b"".join([*held, block[at:end]])
                page, at = 0, end
                held = []
        if page:
            held.append(block[at:])
        else:
            yield 0, block[at:]
    if page:
        raise _NotSplit("a page that never closes")


@dataclass(slots=True)
class _Piece:
    """A piece being made: its first page and the last one it holds so far, how many it holds, how many parts of the
    text outside the pages stand in it (_Pieces.outside), and what is not on the disk yet."""

    first: int
    last: int
    pages: int = 0
    outside: int = 0
    waiting: list[bytes] = field(default_factory=list)


@dataclass(slots=True)
class _Pieces:
    """The pieces while the file is read once from start to end. A piece is the file without the other pages: the text
    outside the pages - its head and its end, and the inputs, listed where TeX first read them - is in every piece, in
    its place. The text of at most two pieces is held at a time."""

    folder: Path
    outside: list[bytes] = field(default_factory=list)
    outside_bytes: int = 0
    made: list[_Piece] = field(default_factory=list)
    pages: list[int] = field(default_factory=list)

    def _part(self, piece: _Piece) -> Path:
        """The file a piece is written to until its last page is known."""
        return self.folder / f"{piece.first}.part"

    def _store(self, piece: _Piece) -> None:
        """Add what waits to the piece's file, as one more gzip member: a gzip file is its members one after another."""
        with self._part(piece).open("ab") as raw, GzipFile(fileobj=raw, mode="wb", compresslevel=6, mtime=0) as packed:
            packed.writelines(piece.waiting)
        piece.waiting.clear()

    def add_outside(self, text: bytes) -> None:
        """Take text that stands outside the pages. Raises _NotSplit when it holds a box made apart from the pages - a
        form, which prints on every page that calls for it, so that no page can be told for its lines - or is so much
        that a piece would be no shorter than a file that is not split."""
        if _RECORD.search(text):
            raise _NotSplit("a box outside the pages")
        self.outside.append(text)
        self.outside_bytes += len(text)
        if self.outside_bytes >= SPLIT_MIN_BYTES:
            raise _NotSplit("too much outside the pages")

    def add_page(self, page: int, text: bytes) -> None:
        """Take the next page. Raises _NotSplit when it is not numbered after the one before it."""
        if page <= (self.pages[-1] if self.pages else 0):
            raise _NotSplit("pages out of order")
        if len(self.pages) % (PIECE_PAGES - PIECE_SHARED) == 0:
            self.made.append(_Piece(page, page))
        self.pages.append(page)
        for piece in self.made[-2:]:
            if piece.pages < PIECE_PAGES:
                piece.waiting += [*self.outside[piece.outside :], text]
                piece.last, piece.pages, piece.outside = page, piece.pages + 1, len(self.outside)
                if piece.pages == PIECE_PAGES:
                    self._store(piece)

    def finish(self) -> list[tuple[int, int]]:
        """Close every piece with the rest of the file and give it its name; the (first, last) pages of each, in order.
        A last piece whose pages the one before it holds is dropped. Raises _NotSplit when one piece holds all pages."""
        while len(self.made) > 1 and self.made[-1].last == self.made[-2].last:
            self._part(self.made.pop()).unlink(missing_ok=True)
        if len(self.made) < 2:
            raise _NotSplit("few pages")
        for piece in self.made:
            piece.waiting += self.outside[piece.outside :]
            self._store(piece)
            self._part(piece).rename(self.folder / f"{piece.first}-{piece.last}.synctex.gz")
        return [(piece.first, piece.last) for piece in self.made]


@dataclass(slots=True)
class _LinePages:
    """The first and the last page that hold a record of one line, and whether one that is sure to answer it is among
    them."""

    first: int
    last: int
    sure: bool


def _note_records(seen: dict[bytes, _LinePages], page: int, text: bytes) -> None:
    """Add to seen, by "<tag>,<line>", the records of the next page's text."""
    found: list[bytes] = _RECORD.findall(text)
    sure: set[bytes] = set()
    for kind in _SURE_RECORDS:
        surely: list[bytes] = kind.findall(text)
        sure.update(surely)
    for at in set(found):
        line = seen.get(at)
        if line is None:
            seen[at] = _LinePages(page, page, at in sure)
            continue
        line.last = page
        line.sure |= at in sure


def _numbers(values: Iterable[int]) -> bytes:
    """Numbers as one line of the index."""
    return b" ".join(b"%d" % value for value in values)


def _index(
    pieces: list[tuple[int, int]], pages: list[int], names: dict[int, bytes], seen: dict[bytes, _LinePages]
) -> bytes:
    """The index as it is stored, in lines: its format, the first and the last page of the pieces, every page, and for
    each input, in the file's order, five - its name, its lines with a record in ascending order, the first page of
    each, the last page of each, and those of the lines that are sure - and a last line that says it is whole.

    A record of an input the file does not name is left out: no question names that input. LuaTeX 1.17 and 1.18 write
    many, as they never set the input and the line of a kern between two letters."""
    lines: dict[int, list[tuple[int, _LinePages]]] = {tag: [] for tag in names}
    for at, held in seen.items():
        tag, line = map(int, at.split(b","))
        if tag in lines:
            lines[tag].append((line, held))
    stored = [_INDEX_HEAD, _numbers(page for piece in pieces for page in piece), _numbers(pages)]
    for tag, name in names.items():
        rows = sorted(lines[tag], key=lambda row: row[0])
        stored += [
            name,
            _numbers(line for line, _ in rows),
            _numbers(held.first for _, held in rows),
            _numbers(held.last for _, held in rows),
            _numbers(line for line, held in rows if held.sure),
        ]
    return b"\n".join([*stored, _INDEX_END])


def _long_enough(path: Path) -> bool:
    """Whether the gzip file at path says it decompresses to SPLIT_MIN_BYTES or more: its last four bytes hold the
    length. Raises OSError when it cannot be read."""
    with path.open("rb") as packed:
        packed.seek(-4, os.SEEK_END)
        return SPLIT_MIN_BYTES <= int.from_bytes(packed.read(4), "little") <= SYNCTEX_MAX_BYTES


def write_pieces(synctex: Path, folder: Path) -> bool:
    """Split the SyncTeX file synctex (gzip) into pieces under folder, a page folder that is not published yet, and say
    whether there are any now.

    There are none for a file shorter than SPLIT_MIN_BYTES, one whose pages one piece holds, one that is not laid out as
    expected, and when it cannot be read or a piece cannot be written; what was begun is then removed. Questions of
    such a build go to the whole file, so this never fails a build. The file is read once and
    a few pages of it are held at a time."""
    into = folder / PIECES_NAME
    try:
        if not _long_enough(synctex):
            return False
        into.mkdir()
        pieces = _Pieces(into)
        names: dict[int, bytes] = {}
        seen: dict[bytes, _LinePages] = {}
        for page, text in _parts(synctex):
            listed = {int(found[1]): found[2] for found in _INPUT.finditer(text)}
            if page and listed:
                raise _NotSplit("an input listed inside a page")
            names |= listed
            if page:
                _note_records(seen, page, text)
                pieces.add_page(page, text)
            else:
                pieces.add_outside(text)
        (into / INDEX_NAME).write_bytes(_index(pieces.finish(), pieces.pages, names, seen))
    except (OSError, EOFError, ValueError, zlib.error):
        shutil.rmtree(into, ignore_errors=True)
        return False
    return True


# ---------------------------------------------------------------- Which piece answers as the whole file does


@dataclass(frozen=True)
class _InputLines:
    """The lines of one input that have a record, ascending, the first and the last page of each, and those of them the
    command is sure to answer."""

    lines: "array[int]"
    first: "array[int]"
    last: "array[int]"
    sure: "array[int]"

    def pages_near(self, line: int) -> tuple[int, int] | None:
        """The first and the last page the command's answer for `line` depends on, or None when they cannot be told.

        The command tries the lines about `line`, a step farther each time, and answers with the records of the first
        that has one it answers with. That is no farther than the nearest sure line, so the pages of every line at most
        that far away hold the answer, and whatever makes the command pass a nearer line over or prefer one of two.
        It gives up when a step leads past the last line the input has a record of: the next sure line at or after the
        farthest step is held too, and stands for that end."""
        at = bisect_left(self.sure, line)
        near = min((abs(found - line) for found in self.sure[max(0, at - 1) : at + 1]), default=NEAR_LINES + 1)
        beyond = bisect_left(self.sure, line + near)
        if near > NEAR_LINES or beyond == len(self.sure):
            return None
        lo, hi = bisect_left(self.lines, line - near), bisect_right(self.lines, line + near)
        end = bisect_left(self.lines, self.sure[beyond])
        return min(self.first[end], *self.first[lo:hi]), max(self.last[end], *self.last[lo:hi])


@dataclass(frozen=True)
class _PieceIndex:
    """What the pieces of one build hold (_index), read back. `inputs` is by the inputs' names without their dots and
    doubled slashes: a file read twice has two entries under one."""

    pieces: tuple[tuple[int, int], ...]
    pages: frozenset[int]
    inputs: dict[str, tuple[_InputLines, ...]]

    def holding(self, first: int, last: int) -> tuple[int, int] | None:
        """The first piece that holds the pages first to last, or None."""
        return next((piece for piece in self.pieces if piece[0] <= first and last <= piece[1]), None)

    def for_line(self, name: str, line: int) -> tuple[int, int] | None:
        """The piece that answers a line of the input the command knows by `name` as the whole file does, or None.

        Which of two inputs of one name the command takes is not known here, so a piece has to answer for both."""
        near = [read.pages_near(line) for read in self.inputs.get(os.path.normpath(name), ())]
        told = [pages for pages in near if pages is not None]
        if not told or len(told) < len(near):
            return None
        return self.holding(min(first for first, _ in told), max(last for _, last in told))


def _read_numbers(line: bytes) -> "array[int]":
    """The numbers of one line of the index. Raises ValueError when it holds anything else, OverflowError for a number
    no page and no line has."""
    return array("q", map(int, line.split()))


def _ascending(values: "array[int]") -> bool:
    """Whether each of values is greater than the one before it."""
    return all(before < after for before, after in pairwise(values))


@lru_cache(maxsize=16)
def _read_index(path: Path, _version: tuple[int, int, int]) -> _PieceIndex | None:
    """The index at path, read once per version of it, or None when it is not one this version of Limn writes."""
    try:
        head, pieces, pages, *rest, end = path.read_bytes().split(b"\n")
        if head != _INDEX_HEAD or end != _INDEX_END or len(rest) % 5:
            return None
        inputs: dict[str, tuple[_InputLines, ...]] = {}
        for at in range(0, len(rest), 5):
            lines, first, last, sure = map(_read_numbers, rest[at + 1 : at + 5])
            if not len(lines) == len(first) == len(last) or not (_ascending(lines) and _ascending(sure)):
                return None
            name = os.path.normpath(os.fsdecode(rest[at]))
            inputs[name] = (*inputs.get(name, ()), _InputLines(lines, first, last, sure))
        ends = _read_numbers(pieces)
        return _PieceIndex(tuple(zip(ends[::2], ends[1::2], strict=True)), frozenset(_read_numbers(pages)), inputs)
    except (OSError, ValueError, OverflowError):
        return None


def _index_of(pdf: Path) -> _PieceIndex | None:
    """The index of the pieces beside pdf, or None when its build has none."""
    path = pdf.parent / PIECES_NAME / INDEX_NAME
    try:
        st = path.stat()
    except OSError:
        return None
    return _read_index(path, (st.st_ino, st.st_size, st.st_mtime_ns))


def _asked_as(pdf: Path, piece: tuple[int, int] | None) -> Path:
    """The path that makes the command read `piece` of pdf's build - it takes the SyncTeX file from the name of a PDF,
    which need not exist - or pdf itself when there is no such piece."""
    if piece is None:
        return pdf
    stem = pdf.parent / PIECES_NAME / f"{piece[0]}-{piece[1]}"
    return stem.with_suffix(".pdf") if stem.with_suffix(".synctex.gz").is_file() else pdf


def piece_of_page(pdf: Path, page: int) -> Path:
    """The path to ask `synctex edit` about a point of page `page` (1-based) of pdf with: that of a piece that holds the
    page, or pdf, for the whole file, when none does."""
    index = _index_of(pdf)
    return pdf if index is None or page not in index.pages else _asked_as(pdf, index.holding(page, page))


def piece_of_line(pdf: Path, name: str, line: int) -> Path:
    """The path to ask `synctex view` about line `line` of the input `name` of pdf with: that of a piece that holds every
    record the answer depends on (_InputLines.pages_near), or pdf, for the whole file, when none does."""
    index = _index_of(pdf)
    return pdf if index is None else _asked_as(pdf, index.for_line(name, line))
