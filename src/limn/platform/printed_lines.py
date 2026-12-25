"""The source line each word of a page came from, by the order TeX read, made and printed it in.

SyncTeX names no line for a character. It names one for the kerns, glues, formulas and boxes around it: the line TeX was
reading when it made each. TeX reads a manuscript once from its start to its end, and makes the nodes of a horizontal
list in their order. So a word was read no later than the line of any node made after it, and no earlier than what was
still being read when a node before it was made (_Bounds): between two places of the reading order (tex_order). Within
those, the words of a paragraph stand in the source in the order they are printed in, and the best way to lay them on it
in that order tells their lines (_laid). The proof, and what it takes for granted, are in
docs/adr/0107-lines-by-reading-order.md.

Nothing is guessed: a word whose place cannot be told is answered with every line it may be on, and one of the page's
head or foot, which TeX sets while it reads something else, with none.
"""

import re
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from itertools import accumulate, chain, islice
from pathlib import PurePath

from limn.platform.page_nodes import Node, OnPage, PageRecord, WordLines
from limn.platform.tex_order import LISTS, ReadingOrder, folded

REACH = 0.7  # points a word may stand out of the box it is in: a rounded edge, a letter's overhang
EDGE = 2.0  # points the kids around a word are from its two edges, at most, where the row is the word's own
RUN_WEIGHT_MAX = (
    8.0  # a longer word says no more about its place than one of this many letters; a Hangul syllable is two
)
PART_WEIGHT = 0.6  # what a part of a word weighs beside the whole: one hyphenated over two rows, a joined macro
NEXT_BONUS = 1.0  # what a word right after the one before it in the source weighs more
AGAIN_COST = 0.5  # what a second long word on one word of the source weighs less
LONE_WEIGHT_MAX = 2.0  # what a run weighs at most that says nothing on its own: a digit, a letter, 12, of
LONE_REACH = 2  # the atoms such a run may be away from one its neighbour in print is laid on
APART_WEIGHT_MIN = 9.0  # what a text laid on its own weighs at least: two words that are not common ones
WORD_SPACE = 0.9  # the widest space between two words of one text, in heights of a word
SPACE_MIN = 1.5  # points a kern is wide at least that no word stands over: a space of XeTeX, a move to the side
MOVED_SHARE = (
    0.2  # of the words of a column, how many must not fit the rows they are over for the column to be a moved one
)
LEVEL_GAP = 1.0  # points between the baselines of two rows, at least; nearer ones are at one level
TELLING = frozenset("kg$[(hv")  # the kinds of nodes that name the line TeX was reading as it made them (_Bounds)
WHOLE_PAGE = 0  # the unit of a page most words of which stand by nodes that tell nothing (_Bounds.of_page)
# The endings of the files that TeX writes what an environment holds to and reads again where that ends: a slide with code
# (beamer), a listing (tcolorbox), coloured code (minted), an argument with verbatim text (cprotect).
READ_RIGHT_BACK = (".vrb", ".listing", ".pygtex", ".minted", ".cpt")
COPIED_SHARE = (
    0.8  # of the words of a paragraph another file prints, how many the manuscript holds where it is from there
)
PART_ATOMS_MAX = 6000  # the words of the source that are looked through for a part of a printed one

_RUN = re.compile(r"[^\W_]+|[∑∏∂∇∞≤≥×±→∈≈≠∆]")
_PIECE = re.compile(r"[^\W\d_]+|\d+")


@dataclass(frozen=True, slots=True)
class _Window:
    """The first and the last place a word can have been read at, both in one stretch of the reading order."""

    first: int
    last: int


@dataclass(slots=True)
class _Placed:
    """A word in the row of the record it is printed in (`row`): its number among the page's words, the list of text it is
    one word of (`unit`), how far down the page the row is (`baseline`), where the word stands in the record's order
    there, its window, and whether it is part of the page itself, a head or a foot: then the window only ends where the
    page was put out."""

    index: int
    text: str
    unit: int
    row: int
    baseline: float
    order: tuple[int, float]
    window: _Window
    furniture: bool = False


def _runs_in(text: str) -> list[str]:
    """The runs of letters and digits of text, and its larger signs."""
    return [found[0] for found in _RUN.finditer(text)]


def _in_order(values: Sequence[int]) -> list[bool]:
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
    """What the nodes of one list tell of the words between them: of those that count, in order, where each stands in the
    record, the last place that may be read by then, and the first place anything read before it can stand at."""

    at: tuple[int, ...]
    last: tuple[int, ...]
    first: tuple[int, ...]
    stretch: int

    def after(self, at: int) -> int | None:
        """The last place that what stands before the node `at`, the next one, can have been read at."""
        index = bisect_left(self.at, at)
        return self.last[index] if index < len(self.last) else None

    def before(self, at: int) -> int | None:
        """The first place that what stands after the node `at`, the one before, can have been read at."""
        index = bisect_right(self.at, at)
        return self.first[index - 1] if index else None


@dataclass(slots=True)
class _Bounds:
    """The windows of a page's words. Which nodes tell a line is by how TeX makes them: a kern, a glue, a formula's ends
    and a box name the line it was reading then. A rule and the end of a run of characters name a line of their own only
    by chance - SyncTeX stamps them with the last line it wrote - and a node with the line the page was put out at may
    have been made then."""

    record: PageRecord
    order: ReadingOrder
    _lists: dict[int, _Told] = field(default_factory=dict)
    _columns: dict[int, _Told] = field(default_factory=dict)

    def _place(self, node: Node) -> tuple[int, int] | None:
        """The first and the last place of the line a node names, None when it tells nothing or names no input here."""
        if node.late or node.kind not in TELLING:
            return None
        first, last = self.order.first(node.tag, node.line), self.order.last(node.tag, node.line)
        return None if first is None or last is None else (first, last)

    def foreign(self, node: Node) -> tuple[int, int] | None:
        """The input and the line that a node which tells the line it was made at names, when the input is not the
        manuscript's own; None for any other, and for one that holds what the line that reads it closes
        (READ_RIGHT_BACK)."""
        if node.late or node.kind not in TELLING or self.order.first(node.tag, node.line) is not None:
            return None
        return None if self.record.names.get(node.tag, "").endswith(READ_RIGHT_BACK) else (node.tag, node.line)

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
        kept = [each for each, keep in zip(found, _in_order([place[0] for _, place in found]), strict=True) if keep]
        since = accumulate(
            (
                0 if (node.tag, node.line) in ends or _is_early(node) else self.order.opened[place[0]]
                for node, place in kept
            ),
            max,
        )
        return _Told(tuple(n.at for n, _ in kept), tuple(p[1] for _, p in kept), tuple(since), stretch)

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
            above = rows[0].parent
            broken = above is None or above.kind == "["  # else an \\hbox or a cell: nothing is added as it is closed
            told = self._told(nodes, frozenset((row.tag, row.line) for row in rows if broken))
            self._lists[rows[0].at] = told
        return told

    def _column(self, box: Node) -> _Told:
        """What the boxes of a column tell of those below them."""
        told = self._columns.get(box.at)
        if told is None:
            told = self._told((kid for kid in box.kids if kid.is_box), frozenset(((box.tag, box.line),)))
            self._columns[box.at] = told
        return told

    def window(self, row: Node, before: int, after: int) -> tuple[_Window, int] | None:
        """The window of a word of row that stands between the row's kids `before` and `after` (their numbers; -1 and the
        number of kids for its ends), and the unit it is a word of; None when nothing in the row or around it tells: the
        page's head and foot."""
        lasts: list[int] = []
        firsts: list[int] = []
        text = False  # whether a row around the word names, between its words, a line TeX read before this page was put out
        box, unit = row, row
        since = row.kids[before].at if before >= 0 else row.at
        until = row.kids[after].at if after < len(row.kids) else row.at + _size(row)
        while True:
            own = None if box.late else self._place(box)
            since_box = box.at - 1
            if box.kind == "(":
                rows = self.paragraph(box)
                told = self._list(rows)
                lasts += _within(told.after(until))
                firsts += _within(told.before(since))
                text = text or any(self._place(kid) for each in rows for kid in each.kids if not kid.is_box)
                unit, since_box = rows[0], rows[0].at - 1
            since = since_box
            if own is not None:
                lasts.append(own[1])
                if box.kind == "[" and self.order.opened[own[1]] < own[0]:
                    firsts.append(
                        self.order.opened[own[1]]
                    )  # a float, a minipage: it began where what closes there did
            above = box.parent
            if above is None or above.late:
                break
            if above.kind == "[":
                firsts += _within(self._column(above).before(since))
            until = box.at + _size(box)
            box = above
        return self._window(row, box, lasts, firsts, unit.at) if lasts or text or self._beside(box) else None

    def _beside(self, top: Node) -> list[tuple[Node, int]]:
        """The rows of text in the column that holds top, the last box around a word that TeX did not make to put the page out,
        and the first place of the line each names. A head and a foot have none beside them."""
        kids = () if top.parent is None or top.parent.kind != "[" else top.parent.kids
        return [(kid, place[0]) for kid in kids if kid.kind == "(" and (place := self._place(kid)) is not None]

    def of_page(self) -> _Window | None:
        """The window of every word of a page that TeX read whole before it printed any of it, a slide: what closes on the
        line the page was put out at. None when nothing closes there."""
        last = self.order.last(*self.record.shipped)
        return None if last is None or self.order.opened[last] == last else _Window(self.order.opened[last], last)

    def _window(
        self, row: Node, top: Node, lasts: Sequence[int], firsts: Sequence[int], unit: int
    ) -> tuple[_Window, int] | None:
        """The window that the bounds found from row up to top, the last box TeX did not make to put the page out, give."""
        shipped = self.order.last(*self.record.shipped)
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
        last = min(place for place in (*lasts, *_within(shipped)) if stretch[place] == near)
        first = max((place for place in firsts if stretch[place] == near and place <= last), default=0)
        first = min(first, self.order.opened[last])  # what closes there may print now what it was given earlier
        return _Window(min(last, max(first, self.order.starts[last])), last), unit


def _is_early(node: Node) -> bool:
    """Whether node may stand in the record before a word that it was made after: XeTeX puts a kern of no width where the
    word before it began."""
    return node.kind == "k" and not node.w


def _nearest(kids: Sequence[Node], before: int, after: int) -> Iterator[Node]:
    """The nearest of kids at or before the number `before`, and at or after `after`, that are of a telling kind."""
    yield from islice((kid for kid in reversed(kids[: before + 1]) if kid.kind in TELLING and not kid.late), 1)
    yield from islice((kid for kid in kids[after:] if kid.kind in TELLING and not kid.late), 1)


def _within(place: int | None) -> tuple[int, ...]:
    """place as a sequence: none, or the one."""
    return () if place is None else (place,)


def _same_break(one: Node, other: Node) -> bool:
    """Whether two boxes of a column were made as one paragraph was broken into rows: both rows, of one line."""
    return one.kind == "(" and (one.tag, one.line) == (other.tag, other.line)


def _size(box: Node) -> int:
    """How many places of the record's order box and what it holds take."""
    last = box
    while last.kids:
        last = last.kids[-1]
    return last.at - box.at + 1


@dataclass(frozen=True, slots=True)
class _Row:
    """A row of text of the record: its box, where what it holds begins and ends across the page, and how deep it is."""

    box: Node
    left: float
    right: float
    depth: int


def _rows(record: PageRecord) -> list[_Row]:
    """The horizontal boxes of a page that hold more than boxes, by their baselines."""
    rows: list[_Row] = []
    depths: dict[int, int] = {}
    for node in record.nodes:
        depths[node.at] = depth = 0 if node.parent is None else depths[node.parent.at] + 1
        if node.kind != "(" or not any(kid.kind in ("k", "g", "$", "x") for kid in node.kids):
            continue
        edges = [node.h, node.h + node.w]
        for kid in node.kids:
            edges += (kid.h, kid.h + kid.w) if kid.is_box else (kid.h,)
        rows.append(_Row(node, min(edges), max(edges), depth))
    rows.sort(key=lambda row: row.box.v)
    return rows


@dataclass(frozen=True, slots=True)
class _Spot:
    """Where a word stands in the record: a row, and the numbers of the kids of it that the word stands between, -1 and the
    number of kids where there is none. `gap`: how far, in points, those two are from the word's edges. `fits`: no space
    of the row stands within the word; one does when the row is another text's."""

    row: Node
    before: int
    after: int
    gap: float
    fits: bool

    @property
    def at(self) -> int:
        """The place in the record's order that the word stands after: the last of what the kid before it holds."""
        if self.before < 0:
            return self.row.at
        kid = self.row.kids[self.before]
        return kid.at + _size(kid) - 1


def _spots(row: Node, word: OnPage) -> Iterator[_Spot]:
    """The places in row that word can stand at: where the row passes the word's two edges. A row that goes back over itself
    passes them more than once. A wide kern may lie under a word's end, whose last letter leans out, but not under half
    of it."""
    before, gap = -1, abs(row.h - word.left)
    passed, fits = False, True
    middle = (word.left + word.right) / 2
    for index, kid in enumerate(row.kids):
        kern = kid.kind == "k"
        begins = kid.h - kid.w if kern else kid.h
        ends = kid.h + kid.w if kid.is_box else kid.h
        if ends <= word.left + REACH or (kern and begins < word.left and ends <= middle):
            before, gap, passed, fits = index, max(word.left - ends, 0.0), False, True
        elif begins < word.right - REACH and not (kern and ends > word.right and begins >= middle):
            fits = fits and not (kern and kid.w > SPACE_MIN)
        elif not passed:
            yield _Spot(row, before, index, gap + max(begins - word.right, 0.0), fits)
            passed = True
    if not passed:
        yield _Spot(row, before, len(row.kids), gap + max(row.h + row.w - word.right, 0.0), fits)


def _spot_of(word: OnPage, rows: Sequence[_Row], baselines: Sequence[float]) -> _Spot | None:
    """Where word stands: in a row whose baseline runs under it and that reaches over it, or over its middle where none
    reaches over the whole of it (a row too full for its width). Of several, one whose kids end at the word's edges, and of
    those the innermost: a row laid under another for its colour has none there. Where two rows beside each other hold it
    alike, they were moved after TeX set them and SyncTeX has them at one place: somewhere in the box around both."""
    low = bisect_left(baselines, word.top + 0.35 * (word.bottom - word.top))
    level = rows[low : bisect_right(baselines, word.bottom + 0.5)]
    middle = (word.left + word.right) / 2
    for left, right in ((word.left, word.right), (middle, middle)):
        over = [row for row in level if row.left - REACH <= left and right <= row.right + REACH]
        spots = sorted(
            (
                ((not spot.fits, spot.gap > EDGE, -row.depth, spot.gap), spot)
                for row in over
                for spot in _spots(row.box, word)
            ),
            key=lambda found: found[0],
        )
        if spots:
            (key, best), *others = spots
            inside = _boxes_around(best.row)
            alike = [
                spot.row
                for other, spot in others
                if other[:2] == key[:2]
                and abs(spot.row.v - best.row.v) < LEVEL_GAP
                and (spot.row.tag, spot.row.line) != (best.row.tag, best.row.line)
                and spot.row not in inside
            ]
            around = [box for box in inside if all(box in _boxes_around(row) for row in alike)]
            beside = [row for row in alike if best.row not in _boxes_around(row)]
            if beside and around and not around[0].late:
                return _Spot(around[0], -1, len(around[0].kids), 0.0, fits=False)
            return best
    return None


def _boxes_around(row: Node) -> list[Node]:
    """row and the boxes it is in, the innermost first."""
    out = [row]
    while out[-1].parent is not None:
        out.append(out[-1].parent)
    return out


def _box_over(word: OnPage, boxes: Sequence[Node]) -> Node | None:
    """The smallest of boxes that word's middle is in: the drawing a label is moved into place in, which SyncTeX does not
    see."""
    x, y = (word.left + word.right) / 2, (word.top + word.bottom) / 2
    over = [box for box in boxes if box.h <= x <= box.h + box.w and box.v - box.up <= y <= box.v + box.down]
    return min(over, key=lambda box: box.w * (box.up + box.down), default=None)


def _column_of(row: Node) -> Node | None:
    """The innermost column that row stands in and that TeX did not make to put the page out."""
    box = row.parent
    while box is not None and box.kind != "[":
        box = box.parent
    return None if box is None or box.late else box


def _spotted(words: Sequence[OnPage], record: PageRecord) -> list[_Spot | None]:
    """Where each of words stands. A word that no row holds, or whose rows were moved after TeX set them (a coloured box,
    a drawing: SyncTeX does not see that move), stands somewhere in the box around it."""
    rows = _rows(record)
    baselines = [row.box.v for row in rows]
    boxes = [node for node in record.nodes if node.is_box and not node.late]
    spots = [_spot_of(word, rows, baselines) for word in words]
    held: dict[int, list[bool]] = {}
    columns = [None if spot is None else _column_of(spot.row) for spot in spots]
    for spot, column in zip(spots, columns, strict=True):
        if spot is not None and column is not None:
            held.setdefault(column.at, []).append(spot.fits)
    moved = {at for at, fits in held.items() if fits.count(False) >= MOVED_SHARE * len(fits)}
    for index, (word, column) in enumerate(zip(words, columns, strict=True)):
        box = _box_over(word, boxes) if spots[index] is None else column
        if box is not None and (spots[index] is None or box.at in moved):
            spots[index] = _Spot(box, -1, len(box.kids), 0.0, fits=False)
    return spots


@dataclass(frozen=True, slots=True)
class _OfAnother:
    """Words of one paragraph (their numbers) that a file which is not the manuscript's prints, that file's number among
    the inputs, and the line of it. since: the first line of that file that a node of the paragraph names; for one whose
    nodes name none but the line that ended it, the line before that."""

    input: int
    line: int
    words: tuple[int, ...]
    since: int


def _placed(
    words: Sequence[OnPage],
    bounds: _Bounds,
    spots: Sequence[_Spot | None],
    others: Iterable[_OfAnother],
) -> list[_Placed]:
    """The words of a page that stand somewhere (spots), that no other file prints (others), and that can be told a
    window."""
    record, order = bounds.record, bounds.order
    shipped = order.last(*record.shipped)
    placed: list[_Placed] = []
    here: list[tuple[int, _Spot | None]] = []  # the words that are not another file's
    skipped = {index for other in others for index in other.words}
    for index, (word, spot) in enumerate(zip(words, spots, strict=True)):
        if index in skipped:
            continue
        here.append((index, spot))
        if spot is None:
            continue
        row, loose = spot.row, spot.before < 0 < spot.after == len(spot.row.kids)
        text = folded(word.text)
        at = (row.at, float(index)) if loose else (spot.at, word.left)
        if (told := bounds.window(row, spot.before, spot.after)) is not None:
            placed.append(_Placed(index, text, -1 - row.at if loose else told[1], row.at, row.v, at, told[0]))
        elif shipped is not None:
            level = -len(record.nodes) - 1 - round(row.v)  # one line of the head: XeTeX may give each word a box
            window = _Window(shipped, shipped)
            placed.append(_Placed(index, text, level, level, row.v, (0, word.left), window, furniture=True))
    whole = bounds.of_page()
    if whole is not None and 2 * sum(not word.furniture for word in placed) < len(here):
        return list(_placed_on_whole(words, here, whole))
    return placed


def _of_other_files(bounds: _Bounds, spots: Sequence[_Spot | None]) -> list[_OfAnother]:
    """The words that a file which is not the manuscript's prints, paragraph by paragraph: those made as TeX read one, and
    all of a paragraph half of whose words were."""
    paragraphs: dict[int, list[int]] = {}
    rows: dict[int, list[Node]] = {}
    read: dict[int, tuple[int, int]] = {}
    for index, spot in enumerate(spots):
        if spot is not None:
            row = next(box for box in _boxes_around(spot.row) if box.parent is None or box.parent.kind != "(")
            whole = bounds.paragraph(row)  # with the boxes in it, such as an entry's number
            rows[whole[0].at] = whole
            paragraphs.setdefault(whole[0].at, []).append(index)
            beside = _nearest(spot.row.kids, spot.before, spot.after)
            named = [line for node in (*beside, spot.row) if (line := bounds.foreign(node)) is not None]
            if named:
                read[index] = named[0]
    out: list[_OfAnother] = []
    for at, words in paragraphs.items():
        made = [index for index in words if index in read]
        if made:
            number, line = read[made[0]]
            told = [found for row in rows[at] for kid in row.kids if (found := bounds.foreign(kid)) is not None]
            ended = rows[at][0].line
            since = min((here for tag, here in told if tag == number and here != ended), default=ended - 1)
            out.append(_OfAnother(number, line, tuple(words if 2 * len(made) >= len(words) else made), since))
    return out


def _read_back(
    words: Sequence[OnPage], bounds: _Bounds, others: Iterable[_OfAnother]
) -> Iterator[tuple[int, WordLines]]:
    """The words of the paragraphs that a file prints which is not the manuscript's and no list of its headings, by their
    number. One that the manuscript holds word for word in one place, or nearly so, was written to that file from there:
    a note that is printed among the references or at the end. Any other is that file's."""
    order = bounds.order
    for other in others:
        if PurePath(bounds.record.names.get(other.input, "")).suffix in LISTS:
            continue
        runs = [(index, run) for index in other.words for run in _runs_in(folded(words[index].text))]
        pairs = [[(atom, _weight(run)) for atom in order.atoms.where.get(run, ())] for _, run in runs]
        laid: dict[int, set[int]] = {}
        held = 0.0
        for start, atoms in _word_for_word(pairs):
            for (index, run), at in zip(runs[start:], atoms, strict=False):
                laid.setdefault(index, set()).update(order.atoms.places[atom] for atom in at)
                held += _weight(run) if len(at) == 1 else 0.0
        written = sum(_weight(run) for _, run in runs if not run.isdigit())
        every = sorted({place for places in laid.values() for place in places})
        copied = bool(every) and held >= COPIED_SHARE * written
        for index in other.words:
            seat = (0, float(index))
            if copied:
                places = sorted(laid.get(index, every))
                how = "written" if index in laid and len(places) == 1 else "between"
                yield index, WordLines(_named(order, places), how, -1 - other.words[0], seat)
            else:
                yield index, WordLines(((other.input, other.since),), "read", -1 - other.words[0], seat)


def _entries(words: Sequence[OnPage], bounds: _Bounds, others: Iterable[_OfAnother]) -> Iterator[tuple[int, WordLines]]:
    """The words of a table of contents or another list by their number, and the headings or captions that the entries
    are of. TeX wrote each entry as a line of a file as it read the heading, so the entries of a page are laid on the
    headings' words together, in the order of their lines; what an entry says beside its heading, a number, a dot, is of
    that heading too."""
    order = bounds.order
    inputs: dict[int, dict[int, list[int]]] = {}
    for other in others:
        if PurePath(bounds.record.names.get(other.input, "")).suffix in LISTS:
            inputs.setdefault(other.input, {}).setdefault(other.line, []).extend(other.words)
    for number, lines in inputs.items():
        by = _named(order, order.lists.get(PurePath(bounds.record.names[number]).suffix, ()))
        entries = [sorted(lines[line]) for line in sorted(lines)]
        runs = [[run for index in entry for run in _runs_in(folded(words[index].text))] for entry in entries]
        pairs = [[(atom, _weight(run)) for atom in order.listed.where.get(run, ())] for entry in runs for run in entry]
        laid = iter(_choices(pairs, len(order.listed.texts)))
        for entry, texts in zip(entries, runs, strict=True):
            chosen = [(run, atoms) for run, atoms in zip(texts, islice(laid, len(texts)), strict=True) if atoms]
            letters = sum(len(run) for run, _ in chosen if not run.isdigit())
            known = 2 * letters > sum(len(run) for run in texts if not run.isdigit())
            places = sorted({order.listed.places[atom] for _, atoms in chosen for atom in atoms}) if known else ()
            at = _named(order, places) or by
            for index in entry if at else ():
                yield index, WordLines(at, "listed", -1 - entry[0], (0, float(index)), by)


def _named(order: ReadingOrder, places: Iterable[int]) -> tuple[tuple[int, int], ...]:
    """The input and the line of each place, each once."""
    return tuple(dict.fromkeys((order.tags[place], order.lines[place]) for place in places))


def _placed_on_whole(
    words: Sequence[OnPage], here: Sequence[tuple[int, _Spot | None]], whole: _Window
) -> Iterator[_Placed]:
    """The words `here` of a page that TeX read whole before it printed any of it: one unit, in the record's order, or in
    the page's where the record has no row for some of them (LuaTeX)."""
    recorded = all(spot is not None for _, spot in here)
    for index, spot in here:
        word = words[index]
        text = folded(word.text)
        if recorded and spot is not None:
            yield _Placed(index, text, WHOLE_PAGE, spot.row.at, spot.row.v, (spot.at, word.left), whole)
        else:
            yield _Placed(index, text, WHOLE_PAGE, round(word.bottom), word.bottom, (index, 0.0), whole)


Pair = tuple[int, float]  # an atom, and what it weighs that a run is that atom
_Scored = tuple[int, float, float]  # an atom, the best that ends (or begins) there, and its own weight


def _best(pairs: Sequence[Sequence[Pair]], size: int) -> list[list[_Scored]]:
    """For each run and each of the atoms it may be, the weight of the best way to lay the runs down to this one on atoms
    in one order, this run on that atom. A run may be laid on the atom of the one before it: the parts of a word."""
    tree = [0.0] * (size + 1)  # a prefix maximum by atom
    out: list[list[_Scored]] = []
    row: dict[int, float] = {}
    for run in pairs:
        scored: list[_Scored] = []
        for atom, weight in run:
            best, at = 0.0, atom
            while at > 0:
                best = max(best, tree[at])
                at -= at & -at
            if atom - 1 in row:
                best = max(best, row[atom - 1] + NEXT_BONUS)
            if atom in row:
                best = max(best, row[atom] - (AGAIN_COST if weight >= RUN_WEIGHT_MAX else 0.0))
            scored.append((atom, best + weight, weight))
        for atom, best, _ in scored:
            at = atom + 1
            while at <= size:
                tree[at] = max(tree[at], best)
                at += at & -at
        if scored:
            row = {atom: best for atom, best, _ in scored}
        out.append(scored)
    return out


def _choices(pairs: Sequence[Sequence[Pair]], size: int) -> list[list[int]]:
    """For each run, the atoms it is laid on in the best ways to lay all of them, none for one the best ways pass over."""
    forward = _best(pairs, size)
    backward = _best([[(size - 1 - atom, weight) for atom, weight in run] for run in reversed(pairs)], size)
    most = max((best for run in forward for _, best, _ in run), default=0.0)
    out: list[list[int]] = []
    for run, mirrored in zip(forward, reversed(backward), strict=True):
        rest = {size - 1 - atom: best for atom, best, _ in mirrored}
        out.append([atom for atom, best, weight in run if best + rest[atom] - weight > most - 1e-6])
    return out


def _weight(run: str) -> float:
    """What it weighs that a run is where its text stands: its letters, a Hangul syllable or a Chinese letter for two."""
    return min(float(sum(2 if letter >= "\u1100" else 1 for letter in run)), RUN_WEIGHT_MAX)


class _Laying:
    """Lays the words of one unit on the atoms of the source between their windows."""

    def __init__(self, order: ReadingOrder, words: Sequence[_Placed]) -> None:
        self._order: ReadingOrder = order
        self._words: Sequence[_Placed] = words
        first, last = min(word.window.first for word in words), max(word.window.last for word in words)
        self._atoms: range = order.atoms.between(first, last)
        began = bisect_left(order.stretch, order.stretch[last])
        self._read: range = order.atoms.between(began, last)  # all that was read by then

    def _whole(self, text: str, atoms: range) -> list[Pair]:
        """The atoms that are text."""
        hits = self._order.atoms.where.get(text, ())
        weight = _weight(text)
        return [(atom, weight) for atom in hits[bisect_left(hits, atoms.start) : bisect_left(hits, atoms.stop)]]

    def _parts(self, text: str, atoms: range) -> list[Pair]:
        """The atoms that begin or end with text, a word broken over two rows, or that text begins or ends with, one the
        source writes in two."""
        if len(text) < 2 or len(atoms) > PART_ATOMS_MAX:
            return []
        out: list[Pair] = []
        for atom in atoms:
            written = self._order.atoms.texts[atom]
            shorter, longer = sorted((text, written), key=len)
            if 1 < len(shorter) < len(longer) and (longer.startswith(shorter) or longer.endswith(shorter)):
                out.append((atom, PART_WEIGHT * min(len(shorter), RUN_WEIGHT_MAX)))
        return out

    def _runs(self, word: _Placed, *, edge: bool) -> Iterator[list[Pair]]:
        """What each run of letters or digits of a word may be; one the source writes in pieces (x_i, 3kg) gives each. edge:
        the word begins or ends its row, so that it may be a part even where the source holds it whole."""
        atoms = self._order.atoms.between(word.window.first, word.window.last)
        for text in _runs_in(word.text):
            found = self._whole(text, atoms)
            for cut in ([piece[0] for piece in _PIECE.finditer(text)], list(text)):
                if not found and len(cut) > 1:
                    pieces = [self._whole(piece, atoms) for piece in cut]
                    if all(pieces):
                        yield from pieces[:-1]
                        found = pieces[-1]
            yield sorted({*found, *self._parts(text, atoms)}) if edge or not found else found

    def _at_edges(self) -> Iterator[bool]:
        """For each word, whether it is the first or the last of its row."""
        rows = [None, *(word.row for word in self._words), None]
        yield from (not before == row == after for before, row, after in zip(rows, rows[1:], rows[2:], strict=False))

    def lines(self) -> Iterator[WordLines]:
        """Where each word came from."""
        furniture = self._words[0].furniture
        laid: list[list[list[int]]] = [[] for _ in self._words]
        apart = [0] * len(self._words)  # the number of the text a word is of that was laid on its own, 0 for none
        if not furniture:
            texts = [
                list(self._runs(word, edge=edge)) for word, edge in zip(self._words, self._at_edges(), strict=True)
            ]
            base = self._atoms.start
            pairs = [[(atom - base, weight) for atom, weight in run] for runs in texts for run in runs]
            chosen = iter(self._sure(pairs, _choices(pairs, len(self._atoms))))
            laid = [[[atom + base for atom in next(chosen)] for _ in runs] for runs in texts]
            self._lay_apart(texts, laid, apart, once=False)
        if self._words[0].unit != WHOLE_PAGE:
            self._lay_apart(
                [[self._whole(run, self._read) for run in _runs_in(word.text)] for word in self._words],
                laid,
                apart,
                once=True,
            )
        self._lengthen(laid, apart)
        for number, runs in enumerate(laid):
            held = [atom for run in runs for atom in run]
            if held:
                places = sorted({self._order.atoms.places[atom] for atom in held})
                lent = all(self._order.atoms.lent[atom] for atom in held)
                yield WordLines(_named(self._order, places), "called" if lent else "written")
            elif furniture:
                yield WordLines((), "page")
            else:
                yield WordLines(_named(self._order, self._open(number, laid, apart)), "between")

    def _sure(self, pairs: Sequence[Sequence[Pair]], chosen: Sequence[list[int]]) -> Iterator[list[int]]:
        """chosen, where each run is laid, without those that say nothing on their own. Of words less than half of which the
        source holds, another program's or a class's, that is each that stands alone: a long word too is somewhere in a
        long text."""
        printed = sum(_weight(run) for word in self._words for run in _runs_in(word.text))
        held = sum(max(weight for _, weight in run) for run, atoms in zip(pairs, chosen, strict=True) if atoms)
        return _without_lone(pairs, chosen, LONE_WEIGHT_MAX if 2 * held >= printed else RUN_WEIGHT_MAX)

    def _lay_apart(
        self, texts: Sequence[Sequence[Sequence[Pair]]], laid: list[list[list[int]]], apart: list[int], *, once: bool
    ) -> None:
        """Lay words that the best way passed over on their own, those of them that stand word for word in the source: a
        text TeX printed out of its turn, such as one of the notes under a title or the second of its authors, or one it
        kept, such as the title itself. once: only where they stand so in one place."""
        for first, last in _passed_over(laid):
            runs = [(number, at) for number in range(first, last) for at in range(len(texts[number]))]
            for start, atoms in _word_for_word([texts[number][at] for number, at in runs]):
                if once and len(atoms[0]) > 1:
                    continue
                name = max(apart) + 1
                for (number, at), chosen in zip(runs[start : start + len(atoms)], atoms, strict=True):
                    if len(laid[number]) != len(texts[number]):
                        laid[number] = [[] for _ in texts[number]]
                    laid[number][at] = chosen
                    apart[number] = name

    def _lengthen(self, laid: list[list[list[int]]], apart: list[int]) -> None:
        """Let each text laid on its own go on over the words beside it in print that stand beside it in the source too:
        one broken over two rows, and one that was laid where another word already is."""
        for step in (1, -1):
            numbers = range(len(laid)) if step > 0 else range(len(laid) - 1, -1, -1)
            left = ""  # what is still to come of the atom the word before is a part of
            for number in numbers:
                near = number - step
                if not 0 <= near < len(laid) or not apart[near] or apart[number]:
                    left = ""
                    continue
                runs, ends = _runs_in(self._words[number].text), [run for run in laid[near] if run]
                if not runs or not ends or not self._is_free(number, laid):
                    left = ""
                    continue
                at = set(ends[-1] if step > 0 else ends[0])
                found: list[list[int]] = []
                for run in runs[::step]:
                    at, left = self._next(run, at, left, step)
                    found.append(sorted(at))
                if all(found):
                    laid[number], apart[number] = found[::step], apart[near]
                else:
                    left = ""

    def _is_free(self, number: int, laid: Sequence[Sequence[Sequence[int]]]) -> bool:
        """Whether the word of that number is laid nowhere, or only where another word is too."""
        mine = {atom for run in laid[number] for atom in run}
        others = {atom for other, runs in enumerate(laid) if other != number for run in runs for atom in run}
        return mine <= others

    def _next(self, run: str, at: Iterable[int], left: str, step: int) -> tuple[set[int], str]:
        """The atoms of the source that run is where it is printed right beside (step: after 1, before -1) one laid on an
        atom of `at`: the rest of that atom, `left`, or the next word there or a part of that; and what is still to come
        of it."""
        texts = self._order.atoms.texts
        if left:
            whole = left.startswith(run) if step > 0 else left.endswith(run)
            return (set(at), left[len(run) :] if step > 0 else left[: -len(run)]) if whole else (set(), "")
        out: set[int] = set()
        rest = ""
        for atom in at:
            beside = atom + step
            while beside in self._read and not texts[beside]:
                beside += step
            if beside not in self._read:
                continue
            text = texts[beside]
            if text == run or (len(run) > 1 and (text.startswith(run) if step > 0 else text.endswith(run))):
                out.add(beside)
                rest = text[len(run) :] if step > 0 else text[: -len(run)]
        return out, rest

    def _span(self, runs: Sequence[Sequence[int]]) -> tuple[int, int] | None:
        """The first and the last atom of a word whose place is sure, None for any other."""
        atoms = {atom for run in runs for atom in run}
        sure = all(len({self._order.atoms.places[atom] for atom in run}) == 1 for run in runs if run)
        if not atoms or not sure or min(atoms) not in self._atoms or max(atoms) not in self._atoms:
            return None
        return min(atoms), max(atoms)

    def _open(self, number: int, laid: Sequence[Sequence[Sequence[int]]], apart: Sequence[int]) -> list[int]:
        """The places that the word of that number, which its text does not place, may have come from. Between the words
        around it that the source holds in its order: those that print something and, for a number or a name no line
        holds, those of the commands that print one. Beside a text laid on its own: the commands beside that text."""
        spans = [None if apart[at] else self._span(runs) for at, runs in enumerate(laid)]
        before = max((span[1] for span in spans[:number] if span is not None), default=None)
        after = min((span[0] for span in spans[number + 1 :] if span is not None), default=None)
        left = next((at for at in range(number - 1, -1, -1) if any(laid[at])), None)
        right = next((at for at in range(number + 1, len(laid)) if any(laid[at])), None)
        moved = [at for at in (left, right) if at is not None and apart[at]]
        beside: set[int] = set()
        for at in moved:
            beside |= self._beside(laid[at], 1 if at == left else -1)
            beside.update(atom for run in laid[at] for atom in run)  # what keeps a text may print a mark beside it
        places = self._order.atoms.places
        near = {places[atom] for atom in beside}
        if len(moved) == 2 and near:
            return sorted(near)
        return sorted(near.union(self._inside(self._words[number], before, after)))

    def _beside(self, runs: Sequence[Sequence[int]], step: int) -> set[int]:
        """The commands that print what no line holds right after (step 1) or before (-1) where a word is laid."""
        texts, held = self._order.atoms.texts, [run for run in runs if run]
        out: set[int] = set()
        for atom in held[-1] if step > 0 else held[0]:
            beside = atom + step
            while beside in self._read and not texts[beside]:
                out.add(beside)
                beside += step
        return out

    def _inside(self, word: _Placed, before: int | None, after: int | None) -> list[int]:
        """The places of word's window that it may have come from, after the atom `before` and before `after`."""
        places = self._order.atoms.places
        first = word.window.first if before is None else max(word.window.first, places[before])
        last = word.window.last if after is None else min(word.window.last, places[after])
        if first > last:
            (first, last), before, after = (word.window.first, word.window.last), None, None
        if written := self._out_of_turn(word):
            return written
        if (runs := _runs_in(word.text)) and not any(self._whole(run, self._atoms) for run in runs):
            atoms, texts = self._order.atoms.between(first, last), self._order.atoms.texts
            inner = range(
                atoms.start if before is None else max(atoms.start, before + 1),
                atoms.stop if after is None else min(atoms.stop, after),
            )
            if unknown := [atom for atom in inner if not texts[atom]]:
                return sorted({places[atom] for atom in unknown})
        return [place for place in range(first, last + 1) if self._order.prints[place]] or [last]

    def _out_of_turn(self, word: _Placed) -> list[int]:
        """The places of word's window where the source holds all of it, for a word that says something on its own: one the
        best way passed over was printed out of its turn."""
        atoms = self._order.atoms.between(word.window.first, word.window.last)
        runs = _runs_in(word.text)
        if sum(map(_weight, runs)) <= LONE_WEIGHT_MAX:
            return []
        found = set(range(word.window.first, word.window.last + 1))
        for run in runs:
            found &= {
                self._order.atoms.places[atom] for atom, _ in (*self._whole(run, atoms), *self._parts(run, atoms))
            }
        return sorted(found)


def _without_lone(pairs: Sequence[Sequence[Pair]], chosen: Sequence[list[int]], most: float) -> Iterator[list[int]]:
    """chosen, where each run is laid, without those that stand alone and weigh `most` or less: a digit that is somewhere
    in the source, but not beside what the runs printed around it are laid on, is as likely a number that TeX counted."""
    group: list[int] = []  # the runs laid one beside another
    lone: set[int] = set()
    for number in [number for number, atoms in enumerate(chosen) if atoms] + [-1]:
        if number >= 0 and group and _beside(chosen[group[-1]], chosen[number]):
            group.append(number)
            continue
        if sum(max(weight for _, weight in pairs[each]) for each in group) <= most:
            lone.update(group)
        group = [number]
    yield from ([] if number in lone else atoms for number, atoms in enumerate(chosen))


def _beside(one: Sequence[int], other: Sequence[int]) -> bool:
    """Whether an atom of other is at most LONE_REACH after one of `one`."""
    return any(0 <= b - a <= LONE_REACH for a in one for b in other)


def _word_for_word(pairs: Sequence[Sequence[Pair]]) -> Iterator[tuple[int, list[list[int]]]]:
    """The stretches of runs that stand word for word in the source and weigh APART_WEIGHT_MIN at least, the heaviest
    first: the number of the first run, and the atoms each run of the stretch may be, one for each place it stands at."""
    best, ends = 0.0, (0, 0)
    found: list[int] = []
    row: dict[int, tuple[float, int]] = {}
    for number, run in enumerate(pairs):
        here: dict[int, tuple[float, int]] = {}
        for atom, weight in run:
            above, size = row.get(atom - 1, (0.0, 0))
            total = above + weight + (NEXT_BONUS if size else 0.0)
            here[atom] = total, size + 1
            if total > best + 1e-6:
                best, ends, found = total, (number, size + 1), [atom]
            elif total > best - 1e-6 and ends == (number, size + 1):
                found.append(atom)
        row = here
    last, size = ends
    if best < APART_WEIGHT_MIN or size < 2:
        return
    first = last - size + 1
    yield from _word_for_word(pairs[:first])
    yield first, [[atom - last + number for atom in found] for number in range(first, last + 1)]
    yield from ((last + 1 + number, atoms) for number, atoms in _word_for_word(pairs[last + 1 :]))


def _passed_over(laid: Sequence[Sequence[Sequence[int]]]) -> list[tuple[int, int]]:
    """The stretches of words (first, one past the last) of which none was laid."""
    out: list[tuple[int, int]] = []
    first: int | None = None
    for number in range(len(laid) + 1):
        over = number < len(laid) and not any(laid[number])
        if over and first is None:
            first = number
        elif not over and first is not None:
            out.append((first, number))
            first = None
    return out


def printed_lines(words: Sequence[OnPage], record: PageRecord, order: ReadingOrder) -> tuple[WordLines | None, ...]:
    """Where each of a page's words came from, None for one that no row or box of the record holds (the words of an image).
    record is the page's, and order that of the build's inputs."""
    out: list[WordLines | None] = [None] * len(words)
    bounds, spots = _Bounds(record, order), _spotted(words, record)
    others = _of_other_files(bounds, spots)
    for index, lines in chain(_entries(words, bounds, others), _read_back(words, bounds, others)):
        out[index] = lines
    placed = _placed(words, bounds, spots, others)
    _lay(placed, order, out)
    if placed and placed[0].unit == WHOLE_PAGE:
        frame = list(_frame(placed, out, placed[0].window.last))
        _lay(frame, order, out)
        kept = {word.row for word in frame if (at := out[word.index]) is not None and at.at}
        for word in frame:
            if word.row not in kept:
                out[word.index] = None  # as likely a formula as a page number
    _tell_heads(words, placed, out)
    return tuple(out)


def _tell_heads(words: Sequence[OnPage], placed: Iterable[_Placed], out: list[WordLines | None]) -> None:
    """Put into out where the words of a head or a foot came from that no line holds, where they stand a word's space from
    one that a line does: the "CHAPTER 1." before a chapter's title. A number at the end of the row is the page's."""
    rows: dict[int, list[int]] = {}
    for word in placed:
        if word.furniture:
            rows.setdefault(word.unit, []).append(word.index)
    for row in rows.values():
        row.sort(key=lambda index: words[index].left)
        for run in _close_runs(words, row):
            while run and words[run[0]].text.isdigit() and run[0] == row[0]:
                del run[0]
            while run and words[run[-1]].text.isdigit() and run[-1] == row[-1]:
                del run[-1]
            known = [index for index in run if (at := out[index]) is not None and at.at]
            for index in run if known else ():
                here, near = out[index], out[min(known, key=lambda each: abs(each - index))]
                if here is not None and not here.at and near is not None:
                    out[index] = replace(near, how="between", seat=here.seat)


def _close_runs(words: Sequence[OnPage], row: Sequence[int]) -> Iterator[list[int]]:
    """The words of a row, from left to right, cut where more than a word's space parts two."""
    run: list[int] = []
    for index in row:
        if run and words[index].left - words[run[-1]].right > WORD_SPACE * (words[index].bottom - words[index].top):
            yield run
            run = []
        run.append(index)
    yield run


def _lay(words: Iterable[_Placed], order: ReadingOrder, out: list[WordLines | None]) -> None:
    """Put where each of words came from into out, unit by unit."""
    units: dict[int, list[_Placed]] = {}
    for word in words:
        units.setdefault(word.unit, []).append(word)
    for unit in units.values():
        unit.sort(key=lambda word: word.order)
        for group in _groups(unit):
            for word, lines in zip(group, _Laying(order, group).lines(), strict=True):
                out[word.index] = replace(lines, text=word.unit, seat=word.order)


def _frame(words: Sequence[_Placed], out: Sequence[WordLines | None], shipped: int) -> Iterator[_Placed]:
    """Of a page whose nodes tell nothing, the words of its head and foot: the rows above and below those of which half at
    least is written where the page was read."""
    rows = _levels(words)
    body = [row[0].baseline for row in rows if 2 * _written(row, out) >= sum(len(word.text) for word in row)]
    for level, row in enumerate(rows, WHOLE_PAGE + 1):
        if not body or not min(body) <= row[0].baseline <= max(body):
            window = _Window(shipped, shipped)
            yield from (replace(word, unit=level, row=level, window=window, furniture=True) for word in row)


def _levels(words: Iterable[_Placed]) -> list[list[_Placed]]:
    """words by the level they stand at, from the top: a box within a row, such as the name between two brackets, is at
    that row's."""
    levels: list[list[_Placed]] = []
    for word in sorted(words, key=lambda word: word.baseline):
        if levels and word.baseline - levels[-1][-1].baseline < LEVEL_GAP:
            levels[-1].append(word)
        else:
            levels.append([word])
    return levels


def _written(words: Iterable[_Placed], out: Sequence[WordLines | None]) -> int:
    """How many letters those of words have that the source holds."""
    return sum(len(word.text) for word in words if (at := out[word.index]) is not None and at.how != "between")


def _groups(words: Sequence[_Placed]) -> Iterator[list[_Placed]]:
    """The words of a unit, in the order they are printed in, cut where one was read before the words it follows, whatever
    their lines: it was moved to where it stands. In each piece the windows are narrowed by the words around them, since
    what is printed later was read no earlier."""
    group: list[_Placed] = []
    first = 0
    for word in words:
        if group and word.window.last < first:
            yield _narrowed(group)
            group, first = [], 0
        group.append(word)
        first = max(first, word.window.first)
    if group:
        yield _narrowed(group)


def _narrowed(words: list[_Placed]) -> list[_Placed]:
    """words with the window of each begun no earlier than those before it and ended no later than those after it."""
    firsts = list(accumulate((word.window.first for word in words), max))
    lasts = list(accumulate((word.window.last for word in reversed(words)), min))[::-1]
    for word, first, last in zip(words, firsts, lasts, strict=True):
        word.window = _Window(first, last)
    return words
