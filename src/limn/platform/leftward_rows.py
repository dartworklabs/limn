"""The record of a page whose text is read from right to left (right_to_left), put as that of any other page: what a row
holds in the order TeX made it, and each box where it is on the page.

The search for a word's line rests on both (docs/adr/0107-lines-by-reading-order.md). XeTeX and pdfTeX turn such a row
round before they write it down, so the record holds it from the left, the last word first. LuaTeX writes it as it was
made, from the right. All of them record such a box at its right edge.
"""

from collections.abc import Iterable, Sequence
from dataclasses import replace

from limn.platform.page_nodes import Node, OnPage, PageRecord
from limn.platform.right_to_left import PrintedRow

_NEAR = 0.05  # points two places may differ by that are one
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


def _leftward(record: PageRecord, words: Sequence[OnPage], rows: Iterable[PrintedRow], turned: set[int]) -> set[int]:
    """The numbers of the record's rows most of whose words stand in a printed row that is read from the right. A row that
    has all its words in boxes, a table's, tells it by these: they are recorded at their right edges."""
    ways = {at: row.leftward for row in rows for at in row.words}
    middles = [(word.left + word.right) / 2 for word in words]
    found: set[int] = set()
    for row in record.nodes:
        if row.kind != "(" or not row.kids:
            continue
        over = [
            at
            for at, word in enumerate(words)
            if word.top < row.v <= word.bottom + 0.5 and row.h <= middles[at] <= row.h + row.w
        ]
        held = [kid for kid in row.kids if kid.is_box and kid.kids and kid.w > _LEAN]
        own = [at for at in over if not any(box.h <= middles[at] <= box.h + box.w for box in held)]
        votes = [ways[at] for at in own or over]
        if 2 * sum(votes) > len(votes) and (own or any(kid.at in turned for kid in held)):
            found.add(row.at)
    return found


def read_leftwards(record: PageRecord, words: Sequence[OnPage], rows: Sequence[PrintedRow]) -> PageRecord:
    """The record of a page with words, whose printed rows are `rows`, with what each row holds in the order TeX made it.
    A record without a row read from the right is answered as it is."""
    if not any(row.leftward for row in rows):
        return record
    copies: list[Node] = []
    for node in record.nodes:
        parent = None if node.parent is None else copies[node.parent.at]
        copies.append(copy := replace(node, parent=parent, kids=[]))
        if parent is not None:
            parent.kids.append(copy)
    turned = _boxes_at_left(copies)
    here = replace(record, nodes=tuple(copies))
    for at in _leftward(here, words, rows, turned):
        row = copies[at]
        row.leftward = True
        if _descends(row):
            for kid in row.kids:
                kid.h -= kid.w if kid.kind == "k" else 0.0
        else:
            row.kids = _made_in_order(row)
    return replace(record, nodes=tuple(_numbered(copies[0])))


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
