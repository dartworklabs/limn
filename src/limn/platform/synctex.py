"""What the SyncTeX file of a build records beside its boxes' places: the names of the inputs, shared by build snapshots
and forward lookups, the line TeX was reading as each page left it, the blank between the printed lines of each page, and
the lines that are recorded at their right edge. No box is placed from here: a coordinate is read only for the distance to
its neighbour's and to what stands in it (docs/handbook/domain.md §줄 핀의 상자)."""

import gzip
import os
import re
import stat
import zlib
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median

from limn.platform.text import SyncTeXInputName

# The bytes of a SyncTeX file, decompressed, that are scanned for its inputs; a longer one names none. A manuscript of
# a few hundred pages writes tens of MB, scanned in a fraction of a second.
SYNCTEX_MAX_BYTES = 256 * 1024 * 1024
# The bytes of a line still unfinished at the end of a block that the scan carries into the next block. SyncTeX's lines
# are short; with more than this the file is not SyncTeX's, and the scan stops and names nothing.
SYNCTEX_LINE_MAX_BYTES = 1024 * 1024
_SYNCTEX_INPUT = re.compile(rb"^Input:\d+:(.+)$", re.MULTILINE)
# What the pages are read from: an input's number and name, the file's unit and magnification, a page's start and end,
# and a box's start - "[" a vertical one, "(" a horizontal one, with the input and the line it was made at, its place (v is
# its baseline) and its size - and its end.
_SYNCTEX_PAGE_LINE = re.compile(
    rb"^(?:Input:(?P<tag>\d+):(?P<name>.+)|(?P<scale>Unit|Magnification):(?P<by>\d+)|\{(?P<page>\d+)|(?P<shut>\})\d*"
    rb"|(?P<open>[\[(])(?P<at>\d+,\d+)"
    rb"(?:(?:,\d+)?:(?P<h>-?\d+),(?P<v>-?\d+):(?P<wide>-?\d+),(?P<high>-?\d+),(?P<deep>-?\d+)|[:,].*)"
    rb"|(?P<end>[\])]))$",
    re.MULTILINE,
)
# The input and the line that a record of any kind names: a box, a glue, a kern, a rule or a formula's edge.
_SYNCTEX_AT = re.compile(rb"^[\[(a-z$](\d+,\d+)", re.MULTILINE)
# What stands in a box, one record to a line: a glue, a kern, a rule, a formula's edge or another box, with its place from
# the left; or the end of a box.
_SYNCTEX_INSIDE = re.compile(
    rb"(?:(?P<open>[\[(])|[a-z$])[^:\n]*:(?P<h>-?\d+),[^\n]*\n|(?P<end>[\])])[^\n]*\n|[^\n]*\n"
)
# The scaled points of one PDF point (1/72 inch), and what a file's magnification of 1000 stands for: no change of size.
_SP_PER_POINT = 65536 * 72.27 / 72
_MAGNIFICATION_ONE = 1000


def whole_lines(path: Path) -> Iterator[bytes]:
    """The SyncTeX file at path (gzip), decompressed, in blocks that end at the end of a line, the last one aside.

    Raises OSError when the path is not a plain file (a link is not followed) or cannot be read, EOFError or zlib.error
    when it is not whole gzip, and ValueError when it leaves more than SYNCTEX_LINE_MAX_BYTES of an unfinished line at the
    end of a block (the file is read in 1 MiB blocks) or decompresses to more than SYNCTEX_MAX_BYTES."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError("not a plain file")
        with os.fdopen(descriptor, "rb", closefd=False) as packed, gzip.GzipFile(fileobj=packed) as stream:
            seen = 0
            rest = b""
            while chunk := stream.read(1024 * 1024):
                seen += len(chunk)
                data = rest + chunk
                cut = data.rfind(b"\n") + 1
                rest = data[cut:]
                if seen > SYNCTEX_MAX_BYTES or len(rest) > SYNCTEX_LINE_MAX_BYTES:
                    raise ValueError("not a SyncTeX file")
                yield data[:cut]
            yield rest
    finally:
        os.close(descriptor)


def synctex_inputs(path: Path) -> tuple[SyncTeXInputName, ...] | None:
    """The files the SyncTeX file at path (gzip) lists as its inputs - every "Input:<tag>:<name>" line, which TeX
    writes for each file it reads as input whatever the suffix - as the names stand there, each once, in the order
    listed. These are all the files a SyncTeX answer of that build can name.

    None when the file cannot be read as a whole SyncTeX file (whole_lines): the caller then knows of no input."""
    names: dict[bytes, None] = {}
    try:
        for block in whole_lines(path):
            for found in _SYNCTEX_INPUT.finditer(block):
                names.setdefault(found.group(1), None)
    except (OSError, EOFError, ValueError, zlib.error):
        return None
    return tuple(SyncTeXInputName(os.fsdecode(name)) for name in names)


@dataclass(frozen=True)
class PageShipped:
    """What TeX was reading when page `page` (1-based) left it: line `line` of the input `name`. `holds_line` is whether
    text of that very line is on the page, which had then been set before the page left."""

    page: int
    name: SyncTeXInputName
    line: int
    holds_line: bool


@dataclass(frozen=True)
class PagesRecord:
    """What the SyncTeX file of a build says of its pages: the line each left at (`shipped`, in page order as printed), and
    by page number the blank between its printed lines in PDF points, the middle one of the page (`line_gaps`; 0 where
    the lines overlap, and no entry for a page without two lines one under the other), and the horizontal boxes that are
    recorded at their right edge, each as (its lower edge, its right edge, its width) in PDF points from the page's top
    left (`from_right`; no entry for a page without one). LuaTeX writes the line of a paragraph of Hebrew or Arabic so.
    `lines` are, by the name of an input, those of its lines that any record names, in order: `synctex view` answers for
    any other with what the nearest of these prints.
    `opened`: every input in the order TeX opened them, each time it did, with the number of the page that had left last
    before that (0 for none)."""

    shipped: tuple[PageShipped, ...] = ()
    line_gaps: Mapping[int, float] = field(default_factory=dict[int, float])
    from_right: Mapping[int, tuple[tuple[float, float, float], ...]] = field(
        default_factory=dict[int, tuple[tuple[float, float, float], ...]]
    )
    lines: Mapping[SyncTeXInputName, tuple[int, ...]] = field(default_factory=dict[SyncTeXInputName, tuple[int, ...]])
    opened: tuple[tuple[SyncTeXInputName, int], ...] = ()

    @property
    def is_deck(self) -> bool:
        """Whether the build set a deck of slides: it read the class beamer."""
        return any(name.rsplit("/", 1)[-1] == "beamer.cls" for name, _ in self.opened)


@dataclass(slots=True)
class _SheetBox:
    """A box of the page being read: vertical or horizontal, whether it was made as the page left (`late`), the boxes
    right inside it, whether a vertical box and one made before the page left are inside it at any depth, and the lowest
    edge of the printed line read last right inside it (scaled points; None before one and after a vertical box)."""

    vertical: bool
    late: bool
    inside: list["_SheetBox"] = field(default_factory=list)
    holds_vertical: bool = False
    holds_earlier: bool = False
    line_ends: int | None = None

    def close_into(self, around: "_SheetBox") -> None:
        """Tell the box around this one what this one, now read whole, is and holds."""
        around.holds_vertical |= self.vertical or self.holds_vertical
        around.holds_earlier |= not self.late or self.holds_earlier

    @property
    def frames(self) -> bool:
        """Whether the page is put together with it - the sheet, the body, a column - rather than set in it: it was made
        as the page left, and is a vertical box or holds one."""
        return self.late and (self.vertical or self.holds_vertical)


# How many times over the records of a block are read to tell the sides of its boxes. A page of text takes one at most; of
# boxes nested thousands deep, each would be read with all those inside it.
_SIDE_READS_MAX = 8


@dataclass(slots=True)
class _Reads:
    """How many records of a block may still be read to tell the sides of its boxes (_SIDE_READS_MAX)."""

    left: int


@dataclass(slots=True)
class _BoxSide:
    """The side a horizontal box is laid from, told from what stands in it: `at` is where the box is recorded and `place`
    its lower edge, that place and its width (scaled points)."""

    at: int
    place: tuple[int, int, int]
    deep: int = 0
    before: bool = False

    def read(self, block: bytes, start: int, reads: _Reads) -> bool | None:
        """Read the records of block from start on, the first of them the next one inside the box. True when all of the
        box stands left of where it is recorded, and some of it does; False when some of it stands right of there, as in
        every box laid from the left - a list's label stands left of its line, but its words do not - and when no more
        records may be read; None when the block ends first."""
        for found in _SYNCTEX_INSIDE.finditer(block, start):
            if not reads.left:
                return False
            reads.left -= 1
            if found["end"]:
                if not self.deep:
                    return self.before
                self.deep -= 1
            elif found["h"]:
                place = int(found["h"])
                if place > self.at:
                    return False
                self.before |= place < self.at
                self.deep += found["open"] is not None
        return None


def _holds_line(sheet: _SheetBox) -> bool:
    """Whether the page `sheet` holds text of the line at which it left.

    TeX makes the boxes of a page's text as each paragraph ends, and the page's own - the sheet, the head and the foot,
    the body and its columns - as the page leaves. Text of the line being read then can be on the page only in a box
    made at that line, and every other box made at it is the page's own. The body is told from the head and the foot by
    what else the page holds: it is the innermost frame around every box made earlier, and not one of two columns that
    stand side by side, since the other may be all of that line's making. A page that holds no box made earlier is all
    of that line's making too."""
    body = sheet
    while True:
        earlier = [box for box in body.inside if not box.late or box.holds_earlier]
        if not earlier:
            return True
        columns = not body.vertical and sum(box.frames for box in body.inside) > 1
        if columns or len(earlier) > 1 or not earlier[0].frames:
            break
        body = earlier[0]
    waiting = list(body.inside)
    while waiting:
        box = waiting.pop()
        if box.frames:
            waiting.extend(box.inside)
        elif box.late:
            return True
    return False


def _gap_above(around: _SheetBox, box: re.Match[bytes]) -> int | None:
    """The blank (scaled points, negative for an overlap) between the box that starts at `box`, right inside `around`,
    and the printed line above it there; None when it is no line under another. The box is noted as the line above the
    next one.

    The lines of a paragraph, a heading and a displayed formula are horizontal boxes in the vertical box of their column.
    One of no size (a line number's, a mark's) stands beside a line and is passed over. Two that meet exactly are the rows
    of a table, whose struts leave no blank to measure."""
    if not around.vertical:
        return None
    if box["open"] == b"[" or box["v"] is None:
        around.line_ends = None
        return None
    base, high, deep = int(box["v"]), int(box["high"]), int(box["deep"])
    if int(box["wide"]) <= 0 or high + deep <= 0:
        return None
    above, around.line_ends = around.line_ends, base + deep
    return None if above is None or above == base - high else base - high - above


def _middle_gap(gaps: Sequence[int], unit: int, magnification: int) -> float:
    """The middle of gaps (scaled points of a file with this unit and magnification; not empty) in PDF points, 0 when the
    lines overlap there."""
    return max(0.0, median(gaps) * unit * magnification / _MAGNIFICATION_ONE / _SP_PER_POINT)


def _pages_shipped(left: Iterable[tuple[int, bytes, int, bool]], names: Mapping[bytes, bytes]) -> Iterator[PageShipped]:
    """The pages of left, each as (its number, the number of the input it left at, the line, whether it holds text of that
    line), by the name of the input (names, by its number); none of an input that has no name or was read twice."""
    read = Counter(names.values())
    for number, tag, line, holds_line in left:
        name = names.get(tag)
        if name is not None and read[name] == 1:
            yield PageShipped(number, SyncTeXInputName(os.fsdecode(name)), line, holds_line)


def _lines_by_input(named: Iterable[bytes], names: Mapping[bytes, bytes]) -> dict[SyncTeXInputName, tuple[int, ...]]:
    """The lines, in order, that records name (named, each `input,line`) by the name of their input (names, by its
    number); what names an input the file does not tell is left out."""
    lines: dict[SyncTeXInputName, set[int]] = {}
    for tag, _, line in (at.partition(b",") for at in named):
        if (name := names.get(tag)) is not None:
            lines.setdefault(SyncTeXInputName(os.fsdecode(name)), set()).add(int(line))
    return {name: tuple(sorted(held)) for name, held in lines.items()}


def read_pages(path: Path) -> PagesRecord:
    """What the SyncTeX file at path (gzip) records of the pages: for each, the line TeX was reading as the page left it,
    the blank between its lines and the boxes laid from the right; and the lines that any record names (PagesRecord). The
    page's outermost box carries the line it left at, and so does everything the output routine makes or completes then:
    the head, the foot, the struts of a table on the page, in LuaTeX the kerns inside its lines.

    A page's line is left out when it has no box or no end, or when the input's name stands for more than one input of the
    file (a file read twice), whose lines tell no order. A record of nothing when the file cannot be read as a whole
    SyncTeX file (whole_lines). Only one page's boxes are held at a time."""
    names: dict[bytes, bytes] = {}
    opened: list[tuple[SyncTeXInputName, int]] = []
    scale = {b"Unit": 1, b"Magnification": _MAGNIFICATION_ONE}
    blanks: dict[int, float] = {}
    gaps: list[int] = []
    left: list[tuple[int, bytes, int, bool]] = []
    rights: dict[int, list[tuple[int, int, int]]] = {}
    named: set[bytes] = set()
    cut: list[tuple[int, _BoxSide]] = []  # boxes whose side the block before did not tell
    page = 0
    stamp = b""
    sheet: _SheetBox | None = None
    open_boxes: list[_SheetBox] = []
    try:
        for block in whole_lines(path):
            named.update(_SYNCTEX_AT.findall(block))
            sides = [(number, side, 0) for number, side in cut]
            cut = []
            for found in _SYNCTEX_PAGE_LINE.finditer(block):
                if found["open"]:
                    if not page or (sheet is not None and not open_boxes):
                        continue  # outside a page, or after its outermost box: the page is the first one's
                    if sheet is None:
                        stamp = found["at"]
                    box = _SheetBox(found["open"] == b"[", found["at"] == stamp)
                    if sheet is None:
                        sheet = box
                    else:
                        open_boxes[-1].inside.append(box)
                        gap = _gap_above(open_boxes[-1], found)
                        if gap is not None:
                            gaps.append(gap)
                    open_boxes.append(box)
                    if not box.vertical and found["h"] and int(found["wide"]) > 0:
                        at = int(found["h"])
                        side = _BoxSide(at, (int(found["v"]) + int(found["deep"]), at, int(found["wide"])))
                        sides.append((page, side, found.end() + 1))
                elif found["end"]:
                    if open_boxes:
                        box = open_boxes.pop()
                        if open_boxes:
                            box.close_into(open_boxes[-1])
                elif found["tag"]:
                    names[found["tag"]] = found["name"]
                    opened.append((SyncTeXInputName(os.fsdecode(found["name"])), left[-1][0] if left else 0))
                elif found["scale"]:
                    scale[found["scale"]] = int(found["by"])
                else:
                    if found["shut"] and sheet is not None:
                        tag, line = stamp.split(b",")
                        left.append((page, tag, int(line), _holds_line(sheet)))
                        if gaps:
                            blanks[page] = _middle_gap(gaps, scale[b"Unit"], scale[b"Magnification"])
                    page = int(found["page"]) if found["page"] else 0
                    sheet = None
                    open_boxes = []
                    gaps = []
            reads = _Reads(_SIDE_READS_MAX * block.count(b"\n"))
            for number, side, start in sides:
                laid = side.read(block, start, reads)
                if laid is None:
                    cut.append((number, side))
                elif laid:
                    rights.setdefault(number, []).append(side.place)
    except (OSError, EOFError, ValueError, OverflowError, zlib.error):  # OverflowError: a number no page has
        return PagesRecord()
    to_points = scale[b"Unit"] * scale[b"Magnification"] / _MAGNIFICATION_ONE / _SP_PER_POINT
    from_right = {
        number: tuple((low * to_points, at * to_points, wide * to_points) for low, at, wide in places)
        for number, places in rights.items()
    }
    shipped = tuple(_pages_shipped(left, names))
    return PagesRecord(shipped, blanks, from_right, _lines_by_input(named, names), tuple(opened))
