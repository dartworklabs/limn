"""One page of a SyncTeX file as the tree of boxes TeX put out, every node with the input and the line TeX was reading.

`synctex edit` answers a point with the line of the node nearest to it. This module answers with the nodes themselves, so
that a caller can tell which of them say where the text around them was read, and which do not (page_record's `late`):
docs/adr/0107-lines-by-reading-order.md.
"""

import os
import re
import zlib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from itertools import pairwise
from math import isfinite
from pathlib import Path

from limn.platform.page_nodes import Kind, Node, PageRecord
from limn.platform.synctex import whole_lines
from limn.platform.synctex_pieces import INPUT, piece_of_page

_KINDS: dict[bytes, Kind] = {
    b"[": "[",
    b"(": "(",
    b"v": "v",
    b"h": "h",
    b"k": "k",
    b"g": "g",
    b"$": "$",
    b"r": "r",
    b"x": "x",
    b"f": "f",
}
_RECORD = re.compile(
    rb"^(?:(?P<kind>[\[(vhkg$rxf])(?P<tag>\d+),(?P<line>\d+)(?:,\d+)?:(?P<h>-?\d+),(?P<v>-?\d+)"
    rb"(?::(?P<w>-?\d+)(?:,(?P<up>-?\d+),(?P<down>-?\d+))?)?|[\])])$",
    re.MULTILINE,
)
_HEAD = re.compile(rb"^(Magnification|Unit|X Offset|Y Offset):(-?\d+)$", re.MULTILINE)
_SHEET_EDGE = re.compile(rb"^(?:\{(?P<open>\d+)|\}\d+)$", re.MULTILINE)
_OUTER_BOX = re.compile(rb"^[\[(](\d+),(\d+)", re.MULTILINE)
# A kern of input 0 or of line 0: its input and line were never set. LuaTeX 1.17 and 1.18 set those of no kern between two
# letters, and write there whatever stood in memory.
_UNSET_KERN = re.compile(rb"^k(?:0,|\d+,0:)", re.MULTILINE)
_KERN_TELLS = 1.0  # points a kern is wide at least that tells which of its ends is recorded, and
_KERN_NEAR = 0.05  # how near that is to the box before it
_POINTS_PER_SP = 72 / 72.27 / 65536
# The records of one page that are read; a page with more (a plot drawn point by point) has no tree.
PAGE_RECORDS_MAX = 400_000


@dataclass(slots=True)
class _Read:
    """What is taken from a SyncTeX file for one page: its text before the first page, where it says how it measures, the
    name of every input by its number, those opened after the page too, the page's own text, None when the file does not
    hold it whole, whether a kern of the file is unset, and the input and the line that the first box of each page names,
    by the page's number."""

    head: bytes = b""
    names: dict[int, str] = field(default_factory=dict)
    page: bytes | None = None
    unset: bool = False
    shipped: dict[int, tuple[int, int]] = field(default_factory=dict)


def _read(path: Path, page: int) -> _Read:
    """What the SyncTeX file at path holds for page. Raises as whole_lines does."""
    read = _Read()
    held: list[bytes] = []
    here: int | None = None  # the page being read, 0 between two, None before the first
    waits = 0  # the page whose first box is still to come
    for block in whole_lines(path):
        read.unset = read.unset or _UNSET_KERN.search(block) is not None
        read.names.update((int(given[1]), os.fsdecode(given[2])) for given in INPUT.finditer(block))
        at = 0
        for edge in _SHEET_EDGE.finditer(block):
            if here is None:
                read.head += block[at : edge.start()]
            waits = _note_box(read, waits, block, at, edge.start())
            if edge["open"]:
                here = waits = int(edge["open"])
            else:
                if here == page and read.page is None:
                    read.page = b"".join((*held, block[at : edge.start()]))
                here = waits = 0
            at = edge.end() + 1
        waits = _note_box(read, waits, block, at, len(block))
        if here is None:
            read.head += block[at:]
        elif here == page and read.page is None:
            held.append(block[at:])
    return read


def _note_box(read: _Read, waits: int, text: bytes, start: int, end: int) -> int:
    """Note the first box that text holds between start and end as that of the page `waits`, unless that is 0; the page
    whose first box is still to come then."""
    box = _OUTER_BOX.search(text, start, end) if waits else None
    if box is None:
        return waits
    read.shipped.setdefault(waits, (int(box[1]), int(box[2])))
    return 0


@dataclass(frozen=True, slots=True)
class _Measure:
    """How the record measures: the points of its unit, and where its origin is on the page."""

    unit: float
    left: float
    top: float


def _measure(head: bytes) -> _Measure:
    """The measure that the head of a SyncTeX file gives. \\mag makes the letters and boxes larger, and jsarticle and
    jsbook set every size but 10pt by it; the origin stays an inch from the edges of the sheet, so the offsets are not
    magnified."""
    numbers = {b"Magnification": 1000, b"Unit": 1, b"X Offset": 0, b"Y Offset": 0}
    numbers.update((given[1], int(given[2])) for given in _HEAD.finditer(head))
    unit = _POINTS_PER_SP * numbers[b"Unit"]
    return _Measure(unit * numbers[b"Magnification"] / 1000, numbers[b"X Offset"] * unit, numbers[b"Y Offset"] * unit)


def _nodes(text: bytes, measure: _Measure) -> Iterator[Node]:
    """The nodes of a page's text in its order, each hung under the box it is in. Raises ValueError or OverflowError for a
    number that no page has."""
    inside: Node | None = None
    count = 0
    for m in _RECORD.finditer(text):
        mark = m["kind"]
        if mark is None:
            inside = inside.parent if inside is not None else None
            continue
        kind = _KINDS[mark]
        h, v = int(m["h"]) * measure.unit + measure.left, int(m["v"]) * measure.unit + measure.top
        w, up, down = (int(value) * measure.unit if value else 0.0 for value in (m["w"], m["up"], m["down"]))
        if not isfinite(h + v + w + up + down):
            raise ValueError(f"node {count} stands nowhere")
        node = Node(kind, int(m["tag"]), int(m["line"]), h, v, w, up, down, count, inside)
        count += 1
        if inside is not None:
            inside.kids.append(node)
        if kind in ("[", "("):
            inside = node
        yield node


def _kerns_begin(nodes: Iterable[Node]) -> bool:
    """Whether the kerns of a page are recorded where they begin, as LuaTeX does, not where they end, as pdfTeX and XeTeX
    do: a kern right after a box tells, by the end of that box."""
    votes = 0
    for row in nodes:
        for before, kern in pairwise(row.kids if row.kind == "(" else ()):
            if kern.kind == "k" and before.is_box and abs(kern.w) > _KERN_TELLS:
                end = before.h + before.w
                votes += (abs(kern.h - end) < _KERN_NEAR) - (abs(kern.h - kern.w - end) < _KERN_NEAR)
    return votes > 0


def page_record(pdf: Path, page: int) -> PageRecord | None:
    """The record of page `page` (1-based) of the build whose PDF is pdf, read from the piece that holds the page where the
    build has pieces (piece_of_page), else from the whole file; None when there is no SyncTeX file, it is not one or is
    damaged, or the page is not in it whole or holds more than PAGE_RECORDS_MAX records."""
    synctex = piece_of_page(pdf, page).with_suffix(".synctex.gz")
    try:
        read = _read(synctex, page)
        if read.page is None or read.page.count(b"\n") > PAGE_RECORDS_MAX:
            return None
        nodes = tuple(_nodes(read.page, _measure(read.head)))
    except (OSError, EOFError, ValueError, OverflowError, zlib.error):
        return None
    if not nodes or not nodes[0].is_box:
        return None
    shipped = nodes[0].tag, nodes[0].line
    if _kerns_begin(nodes):
        for node in nodes:
            if node.kind == "k" and node.parent is not None and node.parent.kind == "(":
                node.h += node.w
    for node in nodes:
        node.late = (node.tag, node.line) == shipped or (read.unset and node.kind == "k")
    pages = list(read.shipped)
    here = pages.index(page) if page in read.shipped else 0
    before = tuple(read.shipped[number] for number in reversed(pages[:here]))
    after = tuple(read.shipped[number] for number in pages[here + 1 :])
    return PageRecord(nodes, read.names, before, after)
