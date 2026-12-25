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
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from itertools import accumulate, islice
from typing import Literal, Protocol

from limn.platform.synctex_record import Node, PageRecord
from limn.platform.tex_order import ReadingOrder, folded

How = Literal["written", "called", "between"]

REACH = 0.7  # points a word may stand out of the box it is in: a rounded edge, a letter's overhang
EDGE = 2.0  # points the kids around a word are from its two edges, at most, where the row is the word's own
RUN_WEIGHT_MAX = 8  # a longer word says no more about its place than one of this many letters
PART_WEIGHT = 0.6  # what a part of a word weighs beside the whole: one hyphenated over two rows, a joined macro
NEXT_BONUS = 1.0  # what a word right after the one before it in the source weighs more
AGAIN_COST = 0.5  # what a second long word on one word of the source weighs less
APART_WEIGHT_MIN = 9.0  # what a text laid on its own weighs at least: two words that are not common ones
TELLING = frozenset("kg$[(hv")  # the kinds of nodes that name the line TeX was reading as it made them (_Bounds)
WHOLE_PAGE = -1  # the unit of a page whose nodes tell nothing (_Bounds.of_page)
PART_ATOMS_MAX = 6000  # the words of the source that are looked through for a part of a printed one

_RUN = re.compile(r"[^\W_]+|[∑∏∂∇∞≤≥×±→∈≈≠∆]")
_PIECE = re.compile(r"[^\W\d_]+|\d+")


class OnPage(Protocol):
    """A word of a page: its box in points from the top left of the paper, and its text."""

    @property
    def left(self) -> float:
        """The box's left edge."""
        ...

    @property
    def top(self) -> float:
        """The box's top edge."""
        ...

    @property
    def right(self) -> float:
        """The box's right edge."""
        ...

    @property
    def bottom(self) -> float:
        """The box's bottom edge."""
        ...

    @property
    def text(self) -> str:
        """The word."""
        ...


@dataclass(frozen=True, slots=True)
class WordLines:
    """Where a word came from: `at`, the (input, line) pairs it may have come from, in reading order, one when that is
    sure; and how that is known: its text is written there ("written"), the text of a macro that is called there
    ("called"), or it stands between what is ("between"), as a citation's number or a symbol does."""

    at: tuple[tuple[int, int], ...]
    how: How


@dataclass(frozen=True, slots=True)
class _Window:
    """The first and the last place a word can have been read at, both in one stretch of the reading order."""

    first: int
    last: int


@dataclass(slots=True)
class _Placed:
    """A word in the row of the record it is printed in (`row`): its number among the page's words, the list of text it is
    one word of (`unit`), where it stands in the record's order there, and its window."""

    index: int
    text: str
    unit: int
    row: int
    order: tuple[int, float]
    window: _Window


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

    def _foreign(self, node: Node) -> bool:
        """Whether a node that tells the line it was made at names an input that is not the manuscript's own."""
        return not node.late and node.kind in TELLING and self.order.first(node.tag, node.line) is None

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
            (0 if (node.tag, node.line) in ends else self.order.opened[place[0]] for node, place in kept), max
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
            told = self._told(nodes, frozenset((row.tag, row.line) for row in rows))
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
        page's head and foot, and text of an input that is not the manuscript's own."""
        if any(self._foreign(node) for node in (row, *_nearest(row.kids, before, after))):
            return None
        lasts: list[int] = []
        firsts: list[int] = []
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
                unit, since_box = rows[0], rows[0].at - 1
            since = since_box
            if own is not None:
                lasts.append(own[1])
            above = box.parent
            if above is None or above.late:
                break
            if above.kind == "[":
                firsts += _within(self._column(above).before(since))
            until = box.at + _size(box)
            box = above
        return self._window(row, box, lasts, firsts, unit.at)

    def of_page(self) -> _Window | None:
        """The window of every word of a page of which no node tells a line: what TeX read whole before it printed any of
        it, a slide. It closes on the line the page was put out at. None when the page has a node that tells, or nothing
        closes there."""
        if any(self._place(node) is not None for node in self.record.nodes):
            return None
        last = self.order.last(*self.record.shipped)
        return None if last is None or self.order.opened[last] == last else _Window(self.order.opened[last], last)

    def _window(
        self, row: Node, top: Node, lasts: Sequence[int], firsts: Sequence[int], unit: int
    ) -> tuple[_Window, int] | None:
        """The window that the bounds found from row up to top, the last box TeX did not make to put the page out, give."""
        shipped = self.order.last(*self.record.shipped)
        stretch = self.order.stretch
        if not lasts:
            # The paragraph ended on the very line the page was put out at, or a head, a foot: those have no row of the
            # text beside them.
            beside = [] if top.parent is None else [k for k in top.parent.kids if k.kind == "(" and not k.late]
            if shipped is None or not (firsts or any(self._place(kid) for kid in beside)):
                return None
            above = [place[0] for kid in beside if kid.at < row.at and (place := self._place(kid)) is not None]
            firsts = [*firsts, *(self.order.opened[place] for place in above[-1:])]
            lasts = [shipped]
        near = stretch[lasts[0]]
        last = min(place for place in (*lasts, *_within(shipped)) if stretch[place] == near)
        first = max((place for place in firsts if stretch[place] == near and place <= last), default=0)
        first = min(first, self.order.opened[last])  # what closes there may print now what it was given earlier
        return _Window(min(last, max(first, self.order.starts[last])), last), unit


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
    number of kids where there is none."""

    row: Node
    before: int
    after: int


def _spots(row: Node, word: OnPage) -> Iterator[tuple[float, _Spot]]:
    """The places in row that word can stand at, each with how far, in points, the kids around it are from its edges: where
    the row passes the word's two edges. A row that goes back over itself passes them more than once."""
    before, gap = -1, abs(row.h - word.left)
    passed = False
    for index, kid in enumerate(row.kids):
        ends = kid.h + kid.w if kid.is_box else kid.h
        if ends <= word.left + REACH:
            before, gap, passed = index, word.left - ends, False
        elif kid.h >= word.right - REACH and not passed:
            yield max(gap, 0.0) + max(kid.h - word.right, 0.0), _Spot(row, before, index)
            passed = True
    if not passed:
        yield max(gap, 0.0) + max(row.h + row.w - word.right, 0.0), _Spot(row, before, len(row.kids))


def _spot_of(word: OnPage, rows: Sequence[_Row], baselines: Sequence[float]) -> _Spot | None:
    """Where word stands: in a row whose baseline runs under it and that reaches over it, or over its middle where none
    reaches over the whole of it (a row too full for its width). Of several, one whose kids end at the word's edges, and of
    those the innermost: a row laid under another for its colour has none there."""
    low = bisect_left(baselines, word.top + 0.35 * (word.bottom - word.top))
    level = rows[low : bisect_right(baselines, word.bottom + 0.5)]
    middle = (word.left + word.right) / 2
    for left, right in ((word.left, word.right), (middle, middle)):
        over = [row for row in level if row.left - REACH <= left and right <= row.right + REACH]
        spots = [(gap > EDGE, -row.depth, gap, spot) for row in over for gap, spot in _spots(row.box, word)]
        if spots:
            return min(spots, key=lambda found: found[:3])[3]
    return None


def _placed(words: Sequence[OnPage], record: PageRecord, order: ReadingOrder) -> Iterator[_Placed]:
    """The words of a page that a row holds and that can be told a window."""
    rows = _rows(record)
    baselines = [row.box.v for row in rows]
    bounds = _Bounds(record, order)
    whole = bounds.of_page()
    for index, word in enumerate(words):
        spot = _spot_of(word, rows, baselines)
        if spot is None:
            continue
        row, before = spot.row, spot.before
        told = bounds.window(row, before, spot.after)
        if whole is not None:
            told = whole, WHOLE_PAGE
        if told is not None:
            at = row.kids[before].at if before >= 0 else row.at
            yield _Placed(index, folded(word.text), told[1], row.at, (at, word.left), told[0])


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


class _Laying:
    """Lays the words of one unit on the atoms of the source between their windows."""

    def __init__(self, order: ReadingOrder, words: Sequence[_Placed]) -> None:
        self._order = order
        self._words = words
        first, last = min(word.window.first for word in words), max(word.window.last for word in words)
        self._atoms = order.atoms.between(first, last)
        self._where: dict[str, list[int]] = {}
        for atom in self._atoms:
            if text := order.atoms.texts[atom]:
                self._where.setdefault(text, []).append(atom)

    def _whole(self, text: str, atoms: range) -> list[Pair]:
        """The atoms that are text."""
        hits = self._where.get(text, [])
        weight = float(min(len(text), RUN_WEIGHT_MAX))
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
            if len(shorter) > 1 and (longer.startswith(shorter) or longer.endswith(shorter)):
                out.append((atom, PART_WEIGHT * min(len(shorter), RUN_WEIGHT_MAX)))
        return out

    def _runs(self, word: _Placed) -> Iterator[list[Pair]]:
        """What each run of letters or digits of a word may be; one the source writes in pieces (x_i, 3kg) gives each."""
        atoms = self._order.atoms.between(word.window.first, word.window.last)
        for text in _RUN.findall(word.text):
            found = self._whole(text, atoms)
            for cut in (_PIECE.findall(text), list(text)):
                if not found and len(cut) > 1:
                    pieces = [self._whole(piece, atoms) for piece in cut]
                    if all(pieces):
                        yield from pieces[:-1]
                        found = pieces[-1]
            yield found or self._parts(text, atoms)

    def lines(self) -> Iterator[tuple[int, WordLines]]:
        """Each word's number and where it came from."""
        texts = [list(self._runs(word)) for word in self._words]
        base = self._atoms.start
        pairs = [[(atom - base, weight) for atom, weight in run] for runs in texts for run in runs]
        chosen = iter(_choices(pairs, len(self._atoms)))
        laid = [[[atom + base for atom in next(chosen)] for _ in runs] for runs in texts]
        for first, last in _passed_over(laid):
            self._lay_apart(texts, laid, range(first, last))
        spans = [self._span(runs) for runs in laid]
        before = _running((span and span[1] for span in spans), max)
        after = _running((span and span[0] for span in reversed(spans)), min)[::-1]
        for number, (word, runs) in enumerate(zip(self._words, laid, strict=True)):
            held = [atom for run in runs for atom in run]
            if held:
                places = sorted({self._order.atoms.places[atom] for atom in held})
                lent = all(self._order.atoms.lent[atom] for atom in held)
                yield word.index, WordLines(self._at(places), "called" if lent else "written")
            else:
                yield word.index, WordLines(self._at(self._open(word, before[number], after[number])), "between")

    def _lay_apart(self, texts: Sequence[Sequence[Sequence[Pair]]], laid: list[list[list[int]]], words: range) -> None:
        """Lay words that the best way passed over on their own, those of them that stand word for word in the source: a
        text TeX printed out of its turn, such as one of the notes under a title or the second of its authors."""
        base = self._atoms.start
        runs = [(number, at) for number in words for at in range(len(texts[number]))]
        pairs = [[(atom - base, weight) for atom, weight in texts[number][at]] for number, at in runs]
        chosen = _choices(pairs, len(self._atoms))
        first = 0
        while first < len(runs):
            last, weight = first, max((weight for _, weight in pairs[first]), default=0.0)
            while last + 1 < len(runs) and chosen[last] and _follow(chosen[last], chosen[last + 1]):
                last += 1
                weight += NEXT_BONUS + max(weight for _, weight in pairs[last])
            if weight >= APART_WEIGHT_MIN and last > first:
                for (number, at), atoms in zip(runs[first : last + 1], chosen[first : last + 1], strict=True):
                    laid[number][at] = [atom + base for atom in atoms]
            first = last + 1

    def _span(self, runs: Sequence[Sequence[int]]) -> tuple[int, int] | None:
        """The first and the last place of a word whose place is sure, None for any other."""
        places = {self._order.atoms.places[atom] for run in runs for atom in run}
        sure = all(len({self._order.atoms.places[atom] for atom in run}) == 1 for run in runs if run)
        return (min(places), max(places)) if places and sure else None

    def _open(self, word: _Placed, before: int | None, after: int | None) -> list[int]:
        """The places between the words around it that a word its text does not place may have come from: those that
        print something."""
        first = word.window.first if before is None else max(word.window.first, before)
        last = word.window.last if after is None else min(word.window.last, after)
        if first > last:
            first, last = word.window.first, word.window.last
        printing = sorted({self._order.atoms.places[atom] for atom in self._order.atoms.between(first, last)})
        return printing or [last]

    def _at(self, places: Iterable[int]) -> tuple[tuple[int, int], ...]:
        """The input and line of each place."""
        return tuple(dict.fromkeys((self._order.tags[place], self._order.lines[place]) for place in places))


def _follow(atoms: Sequence[int], after: Sequence[int]) -> bool:
    """Whether each of the atoms `after` comes right after one of atoms."""
    return bool(after) and {atom - 1 for atom in after} <= set(atoms)


def _passed_over(laid: Sequence[Sequence[Sequence[int]]]) -> list[tuple[int, int]]:
    """The stretches of two words or more (first, one past the last) of which none was laid."""
    out: list[tuple[int, int]] = []
    first: int | None = None
    for number in range(len(laid) + 1):
        over = number < len(laid) and not any(laid[number])
        if over and first is None:
            first = number
        elif not over and first is not None:
            if number - first > 1:
                out.append((first, number))
            first = None
    return out


def _running(values: Iterable[int | None], choose: Callable[[int, int], int]) -> list[int | None]:
    """Of each value and those before it, the one choose prefers of any two; None before the first."""
    out: list[int | None] = []
    here: int | None = None
    for value in values:
        if value is not None:
            here = value if here is None else choose(here, value)
        out.append(here)
    return out


def printed_lines(words: Sequence[OnPage], record: PageRecord, order: ReadingOrder) -> tuple[WordLines | None, ...]:
    """Where each of a page's words came from, None for one that no row of the record holds (the words of an image) or
    that nothing around tells (the page's head and foot). record is the page's, and order that of the build's inputs."""
    units: dict[int, list[_Placed]] = {}
    for placed in _placed(words, record, order):
        units.setdefault(placed.unit, []).append(placed)
    out: list[WordLines | None] = [None] * len(words)
    for key, unit in units.items():
        unit.sort(key=lambda word: word.order)
        for group in _groups(unit):
            for index, lines in _Laying(order, group).lines():
                out[index] = lines
        if key == WHOLE_PAGE:
            _drop_frame(unit, out)
    return tuple(out)


def _drop_frame(words: Sequence[_Placed], out: list[WordLines | None]) -> None:
    """Of a page whose nodes tell nothing, leave out the rows that are its head, foot or side bar: those of which less
    than half is written where the page was read."""
    rows: dict[int, list[_Placed]] = {}
    for word in words:
        rows.setdefault(word.row, []).append(word)
    for row in rows.values():
        written = sum(
            len(word.text) for word in row if (lines := out[word.index]) is not None and lines.how != "between"
        )
        if 2 * written < sum(len(word.text) for word in row):
            for word in row:
                out[word.index] = None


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
