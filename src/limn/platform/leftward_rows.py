"""The record of a page whose text is read from right to left (right_to_left), put as that of any other page: what a row
holds in the order TeX made it, and each box where it is on the page.

The search for a word's line rests on both (docs/adr/0107-lines-by-reading-order.md). XeTeX and pdfTeX turn such a row
round before they write it down, so the record holds it from the left, the last word first. LuaTeX writes it as it was
made, from the right. All of them record such a box at its right edge.
"""

from bisect import bisect_left, bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import replace

from limn.platform.page_nodes import Node, OnPage, PageRecord
from limn.platform.right_to_left import PrintedRow, has_leftward, mixes_directions

_NEAR = 0.05  # points two places may differ by that are one
_BAND = 10.0  # points, how high a stretch of the page is whose words are kept together
_SHORT = 60.0  # points, more than a word: a row left empty for so much at one of its edges begins at the other one
_EVEN = 3.0  # times as much as at the other one: what stands in the middle shows nothing
_LEAN = 1.0  # points by which what a box holds stands left of its recorded edge, at least, where that is its right one


def _boxes_at_left(nodes: Sequence[Node]) -> set[int]:
    """Put the boxes that are recorded at their right edge at their left one, and answer their numbers. Such a box holds
    something left of the edge and nothing right of it; an empty one tells nothing and goes with the box around it."""
    turned: set[int] = set()
    for node in reversed(nodes):  # what a box holds comes after it
        if node.kids and node.w > _LEAN:
            begins = min(kid.h for kid in node.kids if not (kid.is_box and not kid.kids)) if _told(node) else node.h
            ends = max((kid.h + (kid.w if kid.is_box and kid.kids else 0.0) for kid in node.kids), default=node.h)
            if begins < node.h - _LEAN and ends <= node.h + _LEAN:
                turned.add(node.at)
                for kid in node.kids:
                    if kid.is_box and not kid.kids and kid.h + kid.w > node.h + _LEAN:
                        kid.h -= kid.w
                node.h -= node.w
    return turned


def _told(node: Node) -> bool:
    """Whether node holds more than empty boxes."""
    return any(not kid.is_box or kid.kids for kid in node.kids)


def _descends(row: Node) -> bool:
    """Whether what row holds is recorded from the right."""
    places = [kid.h for kid in row.kids]
    steps = [after - before for before, after in zip(places, places[1:], strict=False) if abs(after - before) > _NEAR]
    return 2 * sum(step < 0 for step in steps) > len(steps)


def _made_in_order(row: Node) -> list[Node]:
    """What a row holds that XeTeX turned round, in the order it was made: what begins the direction stands at the left, at
    most behind the space the row begins with, and what the row ends with at the right all the same. The spaces of words
    XeTeX writes as one are all recorded where those begin: the last of them alone, which was made after all these words
    but the last, says what holds for each."""
    kids = list(row.kids)
    first = next((number for number, kid in enumerate(kids) if kid.kind not in ("k", "g")), len(kids))
    begin = [kids.pop(first)] if first < len(kids) and kids[first].kind == "$" else []
    end = [kids.pop()] if kids and not kids[-1].is_box and abs(kids[-1].h - row.h - row.w) < _NEAR else []
    kept: list[Node] = []
    for kid in kids:
        if kid.kind == "k" and kept and kept[-1].kind == "k" and abs(kept[-1].h - kid.h) < _NEAR:
            continue
        kept.append(kid)
    for kid in begin:
        kid.h = row.h + row.w
    for kid in end:
        kid.h = row.h
    return [*begin, *reversed(kept), *end]


def _words_over(rows: Sequence[Node], words: Sequence[OnPage]) -> dict[int, list[int]]:
    """The numbers of the words that stand on each row of the record, by the row's number."""
    bands = sorted({int(row.v // _BAND) for row in rows})
    held: dict[int, list[int]] = {band: [] for band in bands}
    for at, word in enumerate(words):
        first = bisect_left(bands, int(word.top // _BAND))
        for band in bands[first : bisect_right(bands, int((word.bottom + 0.5) // _BAND))]:
            held[band].append(at)
    middles = [(word.left + word.right) / 2 for word in words]
    return {
        row.at: [
            at
            for at in held[int(row.v // _BAND)]
            if words[at].top < row.v <= words[at].bottom + 0.5 and row.h <= middles[at] <= row.h + row.w
        ]
        for row in rows
    }


def _not_in(boxes: Sequence[Node], over: Sequence[int], words: Sequence[OnPage]) -> list[int]:
    """Those of the words `over` that stand in none of the boxes."""
    ends: list[tuple[float, float]] = []
    for box in sorted(boxes, key=lambda box: box.h):
        if ends and box.h <= ends[-1][1]:
            ends[-1] = ends[-1][0], max(ends[-1][1], box.h + box.w)
        else:
            ends.append((box.h, box.h + box.w))
    out: list[int] = []
    for at in over:
        middle = (words[at].left + words[at].right) / 2
        found = bisect_right(ends, (middle, float("inf"))) - 1
        if found < 0 or middle > ends[found][1]:
            out.append(at)
    return out


def _by_record(line: Node, at_right: bool, own: Sequence[OnPage]) -> bool | None:
    """Whether a line of a text with words of both directions is read from the right, None where nothing in the record
    says. LuaTeX records such a line at its right edge (at_right). XeTeX and pdfTeX begin it, and lines of the other
    direction too where the document asks for it, with a mark of the direction. Where that is so, the edge a short line
    stands at is the one it begins at."""
    if at_right:
        return True
    first = next((kid.kind for kid in line.kids if kid.kind not in ("k", "g")), None)
    if first != "$":
        return False
    end = line.h + line.w
    spaces = [
        kid.h for kid in line.kids if line.h + _NEAR < kid.h < end - _NEAR
    ]  # beside words that name no letters too
    before = min([word.left for word in own] + spaces) - line.h
    after = end - max([word.right for word in own] + spaces)
    if max(before, after) < _SHORT or max(before, after) < _EVEN * min(before, after):
        return None
    return before > after


def _leftward(
    record: PageRecord, words: Sequence[OnPage], rows: Sequence[PrintedRow], turned: set[int]
) -> tuple[set[int], list[PrintedRow]]:
    """The numbers of the record's rows most of whose words stand in a printed row that is read from the right, and the
    printed rows, each read as the record says of its line (_by_record). A row that has all its words in boxes, a table's,
    tells it by these: they are recorded at their right edges."""
    ways = {at: row.leftward for row in rows for at in row.words}
    lines = [row for row in record.nodes if row.kind == "(" and row.kids]
    over = _words_over(lines, words)
    held = {row.at: [kid for kid in row.kids if kid.is_box and kid.kids and kid.w > _LEAN] for row in lines}
    own = {row.at: _not_in(held[row.at], over[row.at], words) for row in lines}
    for row in lines:
        here = own[row.at]
        if row.parent is None or row.parent.kind != "[" or not mixes_directions(words[at].text for at in here):
            continue
        said = _by_record(row, row.at in turned, [words[at] for at in here])
        if said is not None:
            ways.update(dict.fromkeys(here, said))
    found: set[int] = set()
    for row in lines:
        votes = [ways[at] for at in own[row.at] or over[row.at]]
        if 2 * sum(votes) > len(votes) and (own[row.at] or any(kid.at in turned for kid in held[row.at])):
            found.add(row.at)
    return found, _read_so(rows, words, ways)


def _read_so(rows: Sequence[PrintedRow], words: Sequence[OnPage], ways: Mapping[int, bool]) -> list[PrintedRow]:
    """The printed rows, each read as most of its words are said to be; one without a word read to the left from the
    left."""
    return [
        replace(
            row,
            leftward=2 * sum(ways[at] for at in row.words) > len(row.words)
            and any(has_leftward(words[at].text) for at in row.words),
        )
        for row in rows
    ]


def read_leftwards(
    record: PageRecord, words: Sequence[OnPage], rows: Sequence[PrintedRow]
) -> tuple[PageRecord, Sequence[PrintedRow]]:
    """The record of a page with words, whose printed rows are `rows`, with what each row holds in the order TeX made it,
    and the printed rows as the record says they are read. A record without a row read from the right is answered as it
    is."""
    if not any(row.leftward or mixes_directions(words[at].text for at in row.words) for row in rows):
        return record, rows
    copies: list[Node] = []
    for node in record.nodes:
        parent = None if node.parent is None else copies[node.parent.at]
        copies.append(copy := replace(node, parent=parent, kids=[]))
        if parent is not None:
            parent.kids.append(copy)
    turned = _boxes_at_left(copies)
    leftward, rows = _leftward(replace(record, nodes=tuple(copies)), words, rows, turned)
    if not leftward:
        return record, rows
    for at in leftward:
        row = copies[at]
        row.leftward = True
        if _descends(row):
            for kid in row.kids:
                kid.h -= kid.w if kid.kind == "k" else 0.0
        else:
            row.kids = _made_in_order(row)
    return replace(record, nodes=tuple(_numbered(copies[0]))), rows


def _numbered(top: Node) -> list[Node]:
    """The nodes of a page in the order they stand in now, each with its number."""
    out: list[Node] = []
    left = [top]
    while left:
        node = left.pop()
        node.at = len(out)
        out.append(node)
        left += reversed(node.kids)
    return out
