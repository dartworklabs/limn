"""One page of a SyncTeX file as the tree of boxes TeX put out, every node with the input and the line TeX was reading.

`synctex edit` answers a point with the line of the node nearest to it. This module answers with the nodes themselves, so
that a caller can tell which of them say where the text around them was read, and which do not (page_record's `late`):
docs/adr/0107-lines-by-reading-order.md.
"""

import os
import re
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from limn.platform.synctex import whole_lines
from limn.platform.synctex_pieces import piece_of_page

# "[" a vertical box, "(" a horizontal one, "v" and "h" the same with nothing recorded in them, "k" a kern, "g" a glue,
# "$" the start or the end of a formula, "r" a rule, "x" the place where a run of characters ended, "f" a form.
Kind = Literal["[", "(", "v", "h", "k", "g", "$", "r", "x", "f"]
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
_INPUT = re.compile(rb"^Input:(\d+):(.+)$", re.MULTILINE)
_SHEET_EDGE = re.compile(rb"^(?:\{(?P<open>\d+)|\}\d+)$", re.MULTILINE)
_POINTS_PER_SP = 72 / 72.27 / 65536
# The records of one page that are read; a page with more (a plot drawn point by point) has no tree.
PAGE_RECORDS_MAX = 400_000


@dataclass(slots=True, eq=False)
class Node:
    """A node of a page: its kind, the input (tag) and line TeX was reading when it made the node, and its place in points
    from the page's top left: `h` across, `v` down to the baseline, `w` wide, `up` above the baseline and `down` below. A
    kern's `h` is where it ends. `late`: its line is the one TeX was reading when it put the page out, so it may have
    been made then and says nothing of the text beside it. `at`: its place in the record's order."""

    kind: Kind
    tag: int
    line: int
    h: float
    v: float
    w: float
    up: float
    down: float
    at: int
    parent: "Node | None"
    late: bool = False
    kids: list["Node"] = field(default_factory=list)

    @property
    def is_box(self) -> bool:
        """Whether the node is a box, with or without anything recorded in it."""
        return self.kind in ("[", "(", "v", "h")


@dataclass(frozen=True)
class PageRecord:
    """A page's nodes in the record's order, the outermost box first, and the inputs' names by their tag."""

    nodes: tuple[Node, ...]
    names: dict[int, str]

    @property
    def shipped(self) -> tuple[int, int]:
        """The input and the line TeX was reading when it put the page out."""
        return self.nodes[0].tag, self.nodes[0].line


def _page_text(path: Path, page: int) -> tuple[bytes, bytes] | None:
    """What the SyncTeX file at path holds outside its pages down to page's end, where every input read until then is
    named, and page's own text; None when the file does not hold the page whole. Raises as whole_lines does."""
    outside: list[bytes] = []
    held: list[bytes] = []
    here = 0
    for block in whole_lines(path):
        at = 0
        for edge in _SHEET_EDGE.finditer(block):
            if edge["open"]:
                outside.append(block[at : edge.start()])
                here, at = int(edge["open"]), edge.end() + 1
                continue
            if here == page:
                held.append(block[at : edge.start()])
                return b"".join(outside), b"".join(held)
            here, at = 0, edge.end() + 1
        if here in (0, page):
            (held if here else outside).append(block[at:])
    return None


@dataclass(frozen=True, slots=True)
class _Measure:
    """How the record measures: the points of its unit, and where its origin is on the page."""

    unit: float
    left: float
    top: float


def _measure(head: bytes) -> _Measure:
    """The measure that the head of a SyncTeX file gives."""
    numbers = {b"Magnification": 1000, b"Unit": 1, b"X Offset": 0, b"Y Offset": 0}
    numbers.update((name, int(value)) for name, value in _HEAD.findall(head))
    unit = _POINTS_PER_SP * numbers[b"Unit"] * numbers[b"Magnification"] / 1000
    return _Measure(unit, numbers[b"X Offset"] * unit, numbers[b"Y Offset"] * unit)


def _nodes(text: bytes, measure: _Measure) -> Iterator[Node]:
    """The nodes of a page's text in its order, each hung under the box it is in."""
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
        node = Node(kind, int(m["tag"]), int(m["line"]), h, v, w, up, down, count, inside)
        count += 1
        if inside is not None:
            inside.kids.append(node)
        if kind in ("[", "("):
            inside = node
        yield node


def page_record(pdf: Path, page: int) -> PageRecord | None:
    """The record of page `page` (1-based) of the build whose PDF is pdf, read from the piece that holds the page where the
    build has pieces (piece_of_page), else from the whole file; None when there is no SyncTeX file, it is not one, or
    the page is not in it whole or holds more than PAGE_RECORDS_MAX records."""
    synctex = piece_of_page(pdf, page).with_suffix(".synctex.gz")
    try:
        read = _page_text(synctex, page)
    except (OSError, EOFError, ValueError, zlib.error):
        return None
    if read is None:
        return None
    outside, text = read
    if text.count(b"\n") > PAGE_RECORDS_MAX:
        return None
    names = {int(tag): os.fsdecode(name) for tag, name in _INPUT.findall(outside + b"\n" + text)}
    nodes = tuple(_nodes(text, _measure(outside)))
    if not nodes or not nodes[0].is_box:
        return None
    shipped = nodes[0].tag, nodes[0].line
    for node in nodes:
        node.late = (node.tag, node.line) == shipped
    return PageRecord(nodes, names)
