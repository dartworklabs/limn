"""What the SyncTeX file of a build records beside its boxes' places: the names of the inputs, shared by build snapshots
and forward lookups, and the line TeX was reading as each page left it. No coordinate is read here
(docs/handbook/domain.md §줄 핀의 상자)."""

import gzip
import os
import re
import stat
import zlib
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from limn.platform.text import SyncTeXInputName

# The bytes of a SyncTeX file, decompressed, that are scanned for its inputs; a longer one names none. A manuscript of
# a few hundred pages writes tens of MB, scanned in a fraction of a second.
SYNCTEX_MAX_BYTES = 256 * 1024 * 1024
# The bytes of a line still unfinished at the end of a block that the scan carries into the next block. SyncTeX's lines
# are short; with more than this the file is not SyncTeX's, and the scan stops and names nothing.
SYNCTEX_LINE_MAX_BYTES = 1024 * 1024
_SYNCTEX_INPUT = re.compile(rb"^Input:\d+:(.+)$", re.MULTILINE)
# What the pages' own lines are read from: an input's number and name, a page's start and end, and a box's start - "[" a
# vertical one, "(" a horizontal one, with the input and the line it was made at - and its end.
_SYNCTEX_PAGE_LINE = re.compile(
    rb"^(?:Input:(?P<tag>\d+):(?P<name>.+)|\{(?P<page>\d+)|(?P<shut>\})\d*|(?P<open>[\[(])(?P<at>\d+,\d+)[:,].*|(?P<end>[\])]))$",
    re.MULTILINE,
)


def _whole_lines(path: Path) -> Iterator[bytes]:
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

    None when the file cannot be read as a whole SyncTeX file (_whole_lines): the caller then knows of no input."""
    names: dict[bytes, None] = {}
    try:
        for block in _whole_lines(path):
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


@dataclass(slots=True)
class _SheetBox:
    """A box of the page being read: vertical or horizontal, whether it was made as the page left (`late`), the boxes
    right inside it, and whether a vertical box and one made before the page left are inside it at any depth."""

    vertical: bool
    late: bool
    inside: list["_SheetBox"] = field(default_factory=list)
    holds_vertical: bool = False
    holds_earlier: bool = False

    def close_into(self, around: "_SheetBox") -> None:
        """Tell the box around this one what this one, now read whole, is and holds."""
        around.holds_vertical |= self.vertical or self.holds_vertical
        around.holds_earlier |= not self.late or self.holds_earlier

    @property
    def frames(self) -> bool:
        """Whether the page is put together with it - the sheet, the body, a column - rather than set in it: it was made
        as the page left, and is a vertical box or holds one."""
        return self.late and (self.vertical or self.holds_vertical)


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


def pages_shipped(path: Path) -> tuple[PageShipped, ...]:
    """For each page the SyncTeX file at path (gzip) records, the line TeX was reading as the page left it, in page order
    as printed. The page's outermost box carries that line, and so does everything the output routine makes or completes
    then: the head, the foot, the struts of a table on the page, in LuaTeX the kerns inside its lines.

    A page is left out when it has no box or no end, or when the input's name stands for more than one input of the file
    (a file read twice), whose lines tell no order. Empty when the file cannot be read as a whole SyncTeX file
    (_whole_lines). Only one page's boxes are held at a time."""
    names: dict[bytes, bytes] = {}
    left: list[tuple[int, bytes, bool]] = []
    page = 0
    stamp = b""
    sheet: _SheetBox | None = None
    open_boxes: list[_SheetBox] = []
    try:
        for block in _whole_lines(path):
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
                    open_boxes.append(box)
                elif found["end"]:
                    if open_boxes:
                        box = open_boxes.pop()
                        if open_boxes:
                            box.close_into(open_boxes[-1])
                elif found["tag"]:
                    names[found["tag"]] = found["name"]
                else:
                    if found["shut"] and sheet is not None:
                        left.append((page, stamp, _holds_line(sheet)))
                    page = int(found["page"]) if found["page"] else 0
                    sheet = None
                    open_boxes = []
    except (OSError, EOFError, ValueError, zlib.error):
        return ()
    read = Counter(names.values())
    pages: list[PageShipped] = []
    for number, at, holds_line in left:
        tag, line = at.split(b",")
        name = names.get(tag)
        if name is not None and read[name] == 1:
            pages.append(PageShipped(number, SyncTeXInputName(os.fsdecode(name)), int(line), holds_line))
    return tuple(pages)
