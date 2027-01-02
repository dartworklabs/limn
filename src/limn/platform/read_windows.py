"""Between which two places of the reading order each word of a page was read (tex_order), by the nodes SyncTeX has around
it.

TeX reads a manuscript once from its start to its end, and makes the nodes of a horizontal list in their order. So a word
was read no later than the line of any node made after it, and no earlier than what was still being read when a node
before it was made. The proof, and what it takes for granted, are in docs/adr/0107-lines-by-reading-order.md.
"""

from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from itertools import accumulate

from limn.platform.page_nodes import Node, PageRecord
from limn.platform.tex_order import ReadingOrder

TELLING = frozenset("kg$[(hv")  # the kinds of nodes that name the line TeX was reading as it made them (Bounds)
# The endings of the files that TeX writes what an environment holds to and reads again where that ends: a slide with code
# (beamer), a listing (tcolorbox), coloured code (minted), an argument with verbatim text (cprotect).
READ_RIGHT_BACK = (".vrb", ".listing", ".pygtex", ".minted", ".cpt")


@dataclass(frozen=True, slots=True)
class Window:
    """The first and the last place a word can have been read at, both in one stretch of the reading order."""

    first: int
    last: int


def in_order(values: Sequence[int]) -> list[bool]:
    """Which of values belong to a longest run of them, in their order, that never falls. What does not was made earlier
    than its neighbours and moved to where it stands: a saved box that is opened, a footnote's text."""
    ends: list[int] = []
    who: list[int] = []
    before: list[int] = []
    for index, value in enumerate(values):
        at = bisect_right(ends, value)
        before.append(who[at - 1] if at else -1)
        if at == len(ends):
            ends.append(value)
            who.append(index)
        else:
            ends[at] = value
            who[at] = index
    kept = [False] * len(values)
    index = who[-1] if who else -1
    while index >= 0:
        kept[index] = True
        index = before[index]
    return kept


@dataclass(frozen=True, slots=True)
class _Told:
    """What the nodes of one list tell of the words between them, in order: where those stand in the record that were made
    where they stand (`made`), and the last place that may be read by each; where those and the boxes stand (`at`), and the
    first place that what stands after each can have been read at. A box may have been made long before it was put there:
    it says nothing of what stands before it."""

    made: tuple[int, ...]
    last: tuple[int, ...]
    at: tuple[int, ...]
    first: tuple[int, ...]

    def after(self, at: int) -> int | None:
        """The last place that what stands before the node `at`, the next one, can have been read at."""
        index = bisect_left(self.made, at)
        return self.last[index] if index < len(self.last) else None

    def before(self, at: int) -> int | None:
        """The first place that what stands after the node `at`, the one before, can have been read at."""
        index = bisect_right(self.at, at)
        return self.first[index - 1] if index else None


@dataclass(slots=True)
class Bounds:
    """The windows of a page's words. Which nodes tell a line is by how TeX makes them: a kern, a glue, a formula's ends
    and a box name the line it was reading then. A rule and the end of a run of characters name a line of their own only
    by chance - SyncTeX stamps them with the last line it wrote - and a node with the line the page was put out at may
    have been made then."""

    record: PageRecord
    order: ReadingOrder
    shipped: Window | None = field(init=False)
    whole: bool = field(init=False)
    _lists: dict[int, _Told] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Work out what holds for the page."""
        self.whole = all(node.late for node in self.record.nodes if node.kind in TELLING)
        self.shipped = self._shipped()

    def _shipped(self) -> Window | None:
        """The first and the last place of the manuscript that TeX can have read by the time it put the page out: the place
        of the line it was reading, or where that is another file's, a bibliography's, one that is not before the page
        before this one and what stands on this one, and not after the page after it. None when none of these tells."""
        order, record = self.order, self.record
        if (here := order.last(*record.shipped)) is not None:
            return Window(here, here)
        read = [place[1] for node in record.nodes if (place := self._place(node)) is not None]
        read += [last for page in record.before if (last := order.last(*page)) is not None][:1]
        later = next((last for page in record.after if (last := order.last(*page)) is not None), None)
        if not read:
            return None if later is None else Window(0, later)
        first = max(read)
        if later is None or later < first or order.stretch[later] != order.stretch[first]:
            later = bisect_right(order.stretch, order.stretch[first]) - 1
        return Window(first, later)

    def _place(self, node: Node) -> tuple[int, int] | None:
        """The first and the last place of the line a node names, None when it tells nothing or names no input here."""
        if node.late or node.kind not in TELLING:
            return None
        first, last = self.order.first(node.tag, node.line), self.order.last(node.tag, node.line)
        return None if first is None or last is None else (first, last)

    def foreign(self, node: Node) -> tuple[int, int] | None:
        """The input and the line that a node which tells the line it was made at names, when the input is not the
        manuscript's own; None for any other, for one that holds what the line that reads it closes (READ_RIGHT_BACK),
        and for a number that is no input's, which LuaTeX leaves in a node it never stamped."""
        if node.late and not self.whole or node.kind not in TELLING:
            return None
        if self.order.first(node.tag, node.line) is not None:
            return None
        name = self.record.names.get(node.tag)
        return None if name is None or name.endswith(READ_RIGHT_BACK) else (node.tag, node.line)

    def _told(self, nodes: Iterable[Node], ends: frozenset[tuple[int, int]]) -> _Told:
        """What nodes, a list in its order, tell. A node made as the list was closed (its line is one of ends) stands
        after all of the list's words in time, wherever it stands in the list: it does not say what was read before
        them."""
        found = [(node, place) for node in nodes if (place := self._place(node)) is not None]
        counts: dict[int, int] = {}
        for _, (first, _last) in found:
            counts[self.order.stretch[first]] = counts.get(self.order.stretch[first], 0) + 1
        stretch = max(counts, key=lambda key: counts[key], default=-1)
        found = [(node, place) for node, place in found if self.order.stretch[place[0]] == stretch]
        made = [each for each in found if not each[0].is_box]
        kept = [each for each, keep in zip(made, in_order([place[0] for _, place in made]), strict=True) if keep]
        at, upto = [node.at for node, _ in kept], [place[1] for _, place in kept]
        since: list[tuple[int, int]] = []
        for node, place in found:
            index = bisect_left(at, node.at)
            if index < len(at) and (upto[index] < place[0] if node.is_box else at[index] != node.at):
                continue  # what was moved here, and a box that the list around it is not older than
            if node.is_box or index < len(at):
                early = (node.tag, node.line) in ends or _is_early(node)
                since.append((node.at, 0 if early else self.order.opened[place[0]]))
        firsts = accumulate((place for _, place in since), max)
        return _Told(tuple(at), tuple(upto), tuple(number for number, _ in since), tuple(firsts))

    def paragraph(self, row: Node) -> list[Node]:
        """The rows of the paragraph row is one of: the boxes beside it in the same column that one line break made, and
        so name one line. A row in no column is alone."""
        above = row.parent
        if above is None or above.kind != "[":
            return [row]
        rows = [kid for kid in above.kids if kid.is_box]
        here = next(index for index, kid in enumerate(rows) if kid is row)
        first = last = here
        while first and _same_break(rows[first - 1], row):
            first -= 1
        while last + 1 < len(rows) and _same_break(rows[last + 1], row):
            last += 1
        return rows[first : last + 1]

    def _list(self, rows: Sequence[Node]) -> _Told:
        """What the nodes of a paragraph's rows tell of its words (kept by the first row)."""
        told = self._lists.get(rows[0].at)
        if told is None:
            nodes = (kid for row in rows for kid in row.kids)
            told = self._told(nodes, frozenset((row.tag, row.line) for row in rows))
            self._lists[rows[0].at] = told
        return told

    def window(self, row: Node, before: int, after: int) -> tuple[Window, int] | None:
        """The window of a word of row that stands between the row's kids `before` and `after` (their numbers; -1 and the
        number of kids for its ends), and the unit it is a word of; None when nothing in the row or around it tells: the
        page's head and foot."""
        lasts: list[int] = []
        firsts: list[int] = []
        text = False  # whether a row around the word names, between its words, a line TeX read before this page was put out
        box, unit = row, row
        since = row.kids[before].at if before >= 0 else row.at
        until = row.kids[after].at if after < len(row.kids) else row.at + size_of(row)
        while True:
            own = self._place(box)
            if box.kind == "(":
                rows = self.paragraph(box)
                told = self._list(rows)
                lasts += within(told.after(until))
                firsts += within(told.before(since))
                text = text or any(self._place(kid) for each in rows for kid in each.kids if not kid.is_box)
                unit = rows[0]
            if own is not None:
                lasts.append(own[1])
                if box.kind == "[" and self.order.opened[own[1]] < own[0]:
                    firsts.append(
                        self.order.opened[own[1]]
                    )  # a float, a minipage: it began where what closes there did
            above = box.parent
            if above is None or (above.late and not self._is_last_row(above)):
                break
            since, until = box.at - 1, box.at + size_of(box)
            box = above
        if lasts or text:
            return self._window(row, box, lasts, firsts, unit.at)
        top = self._in_column(box)
        return None if top is None else self._window(row, top, lasts, firsts, self.paragraph(top)[0].at)

    def _in_column(self, box: Node) -> Node | None:
        """box, or the box around it that stands in a column beside rows of text (_beside); None for one in no such column,
        a head or a foot. TeX sets a display it reads whole at its last line: where the page is put out there, each box of
        its rows names the line the page was put out at, and only the rows above them in the column tell that they are
        no foot."""
        while not self._beside(box):
            if box.parent is None:
                return None
            box = box.parent
        return box

    def _is_last_row(self, box: Node) -> bool:
        """Whether box, whose own line is the one the page was put out at, is a row of a paragraph that ended there."""
        return box.kind == "(" and any(self._place(kid) for kid in box.kids if not kid.is_box)

    def _beside(self, top: Node) -> list[tuple[Node, int]]:
        """The rows of text in the column that holds top, the last box around a word that TeX did not make to put the page out,
        and the first place of the line each names. A head and a foot have none beside them."""
        kids = () if top.parent is None or top.parent.kind != "[" else top.parent.kids
        return [(kid, place[0]) for kid in kids if kid.kind == "(" and (place := self._place(kid)) is not None]

    def of_page(self) -> Window | None:
        """The window of every word of a page that TeX read whole before it printed any of it, a slide: what closes on the
        line the page was put out at, or for one put out as another file was read what may have been read by then. None when
        nothing closes there."""
        if self.shipped is None:
            return None
        first, last = self.shipped.first, self.shipped.last
        if first < last:
            return self.shipped if self.whole else None
        return None if self.order.opened[last] == last else Window(self.order.opened[last], last)

    def ends_document(self) -> bool:
        """Whether every node of the page names the line the document ends on, which closes the document: TeX does not read
        that whole, and prints there what a package kept for the end, or another file holds, such as the bibliography."""
        if self.shipped is None or not self.whole:
            return False
        return self.order.opened[self.shipped.last] == self.order.begins != self.shipped.last

    def _window(
        self, row: Node, top: Node, lasts: Sequence[int], firsts: Sequence[int], unit: int
    ) -> tuple[Window, int] | None:
        """The window that the bounds found from row up to top, the last box TeX did not make to put the page out, give."""
        shipped = None if self.shipped is None else self.shipped.last
        stretch = self.order.stretch
        if not lasts:
            if shipped is None:
                return None
            above = [
                place for kid, place in self._beside(top) if kid.at < row.at
            ]  # the paragraph ended as the page was put out
            firsts = [*firsts, *(self.order.opened[place] for place in above[-1:])]
            lasts = [shipped]
        near = stretch[lasts[0]]
        last = min(place for place in (*lasts, *within(shipped)) if stretch[place] == near)
        first = max((place for place in firsts if stretch[place] == near and place <= last), default=0)
        first = min(first, self.order.opened[last])  # what closes there may print now what it was given earlier
        return Window(min(last, max(first, self.order.starts[last])), last), unit


def _is_early(node: Node) -> bool:
    """Whether node may stand in the record before a word that it was made after: XeTeX puts a kern of no width where the
    word before it began."""
    return node.kind == "k" and not node.w


def within(place: int | None) -> tuple[int, ...]:
    """place as a sequence: none, or the one."""
    return () if place is None else (place,)


def _same_break(one: Node, other: Node) -> bool:
    """Whether two boxes of a column were made as one paragraph was broken into rows: both rows, of one line."""
    return one.kind == "(" and (one.tag, one.line) == (other.tag, other.line)


def size_of(box: Node) -> int:
    """How many places of the record's order box and what it holds take."""
    last = box
    while last.kids:
        last = last.kids[-1]
    return last.at - box.at + 1
