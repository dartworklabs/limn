"""Which atom of the source each word of a text is, by the order the words are printed in.

Within their windows (read_windows) the words of a paragraph stand in the source in the order they are printed in. The
best ways to lay them on it in that order tell their atoms, and a word that two of those lay on two atoms is told both.
docs/adr/0107-lines-by-reading-order.md.
"""

import re
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import chain, groupby, pairwise, zip_longest
from typing import NamedTuple, TypeAlias

from limn.platform.page_nodes import WordLines
from limn.platform.read_windows import Window
from limn.platform.tex_order import ReadingOrder
from limn.platform.tex_reader import folded
from limn.platform.unspaced_words import cuts, is_unspaced, may_adjoin, pieces, reworded
from limn.platform.word_matches import (
    APART_WEIGHT_MIN,
    NEXT_BONUS,
    RUN_WEIGHT_MAX,
    Match,
    Pair,
    runs_in,
    weight_alone,
    weight_of,
    word_for_word,
)

PART_WEIGHT = 0.6  # what a part of a word weighs beside the whole: one hyphenated over two rows, a joined macro
CHANGE_COST = (
    2.0  # what it weighs less that another text of the page begins at a row no box begins: a command's word more
)
JUMP_COST = 8.0  # what a way weighs less for each row at which it goes on with a text read before the one above
# What a word weighs, whatever its length, that a command prints whose text no line holds, and one the source holds too: it
# is never laid there at the cost of a word that stands where it may have been read.
UNWRITTEN_WEIGHT, UNWRITTEN_WEIGHT_OF_HELD = 1.0, 0.5
LONE_WEIGHT_MAX = 2.0  # what a run weighs at most that says nothing on its own: a digit, a letter, 12, of
TEXT_ORDER_MIN = 0.9  # the share of the words in a box that are laid in their order at least where it holds a text
LONE_REACH = 2  # the atoms such a run may be away from one its neighbour in print is laid on
SOLID_WEIGHT_MIN = 18.0  # what words laid right beside each other weigh at least that no text elsewhere is looked for
# What a text elsewhere weighs more at least than its words where they are laid on others that TeX kept: two pairs in a row.
APART_GAIN_MIN = 2.0
REFERRED_WEIGHT_MAX = (
    25.0  # what a citation prints weighs less, some names and a year; a title that \nameref does may not
)
# The pairs of a run and an atom that holds it which are weighed at most, about a second's work: a page of noughts and ones
# has millions. The texts with the most pairs are left out until that many are left (Laying._left_out).
PAIRS_MAX = 200_000
PLACES_MAX = 300  # the places of a word that are all looked at for such a text
TWICE_ROUNDS_MAX = 4  # how often the best ways are looked for anew that lay no two words on one
WHOLE_PAGE = 0  # the unit of a page most words of which stand by nodes that tell nothing (Bounds.of_page)
PART_ATOMS_MAX = 6000  # the words of the source that are looked through for a part of a printed one
_ROMAN = frozenset("ivxlcdm")
_LETTERED = re.compile(r"[a-z]{1,2}\d{1,3}[a-z]?|\d{1,3}[a-z]")
_HYPHENS = ("-", "\u00ad", "\u2010")
_Scored = tuple[int, float, float]  # an atom, the best that ends (or begins) there, and its own weight


@dataclass(slots=True)
class PlacedWord:
    """A word in the row of the record it is printed in (`row`): its number among the page's words, the list of text it is
    one word of (`unit`), how far down the page the row is (`baseline`), where the word stands in the record's order
    there, its window, whether it is part of the page itself, a head or a foot - then the window only ends where the page
    was put out - and the row of the unit that row is in, or is (`line`). `opens`: whether that begins with a box, the
    space a paragraph begins with or a note's number, so it may begin another text than the one above it. `counts`: whether
    the word is a number in that box, the note's or the item's, which TeX counts: the same number in the text tells
    nothing of it. `behind`: the row and the node of it that the word begins right behind, None where the record tells of
    none."""

    index: int
    text: str
    unit: int
    row: int
    baseline: float
    order: tuple[int, float]
    window: Window
    furniture: bool = False
    line: int = 0
    opens: bool = False
    counts: bool = False
    behind: tuple[int, int] | None = None


class _Best:
    """The best way down to a run and an atom at most, of the ways laid so far. It holds only those that no other beats
    which ends no further on: their atoms and what they weigh, both rising."""

    def __init__(self) -> None:
        self._atoms: list[int] = []
        self._weights: list[float] = []

    def put(self, atom: int, best: float) -> None:
        """Add a way that ends on atom."""
        if best <= 0.0:
            return
        atoms, weights = self._atoms, self._weights
        at = bisect_right(atoms, atom)
        if at and weights[at - 1] >= best:
            return
        stop = bisect_right(weights, best, at)  # those further on that weigh no more
        at -= 1 if at and atoms[at - 1] == atom else 0
        atoms[at:stop] = [atom]
        weights[at:stop] = [best]

    def before(self, atom: int) -> float:
        """What the best way that ends before atom weighs, 0 when there is none."""
        at = bisect_left(self._atoms, atom)
        return self._weights[at - 1] if at else 0.0


@dataclass(frozen=True, slots=True)
class Bounds:
    """What ends a text among the runs of a unit, by their numbers. `jumps`: those that may go on with a text read before the
    one above, for JUMP_COST; `rows`: those that may begin one of another list of the page, read after it, and what that
    costs; `full`: the runs and the atoms that do not hold both that run and the last one before it that may be anywhere;
    `homes`: the list of the page that each atom is of, where not all are of one: a text is of one; `labels`: for the
    command of a note, the list that the note is, where its number is printed too, by a run of `counted`."""

    jumps: Collection[int] = ()
    rows: Mapping[int, float] = field(default_factory=dict[int, float])
    full: Collection[tuple[int, int]] = ()
    homes: Mapping[int, int] = field(default_factory=dict[int, int])
    labels: Mapping[int, int] = field(default_factory=dict[int, int])
    counted: Collection[int] = ()

    def home(self, number: int, atom: int) -> int:
        """The list of the page that the run of that number is of when it is laid on atom, 0 for the text itself."""
        if number in self.counted and atom in self.labels:
            return self.labels[atom]
        return self.homes.get(atom, 0)


@dataclass(frozen=True, slots=True)
class _Way:
    """The runs of a unit in the order they are laid in, and by run: the atoms it may be, by atom the list of the page that
    it is of there (homes), and the atoms of the run laid before it that it goes right on (near). `jumps`, `rows`, `full`:
    as of Bounds, but `full` holds those of two lists of the page too."""

    pairs: Sequence[Sequence[Pair]]
    homes: Sequence[Mapping[int, int]]
    near: Sequence[Mapping[int, Sequence[int]]]
    jumps: Collection[int]
    rows: Mapping[int, float]
    full: Collection[tuple[int, int]]


def _best(way: _Way) -> list[list[_Scored]]:
    """For each run and each of the atoms it may be, the weight of the best way to lay the runs down to this one on atoms
    in one order, this run on that atom. A run may be laid on the atom of the one before it: the parts of a word."""
    ended = _Best()  # the ways that end above the last run that may begin a text, less what that costs
    going: dict[int, _Best] = {}  # by list of the page, all ways
    waiting: dict[float, list[tuple[int, float]]] = {cost: [] for cost in {*way.rows.values()}}  # by what it costs
    out: list[list[_Scored]] = []
    row: dict[int, float] = {}
    most = above = 0.0  # the best way down to the run before, and to the one before the last that may begin a text
    for number, (run, homes, near) in enumerate(zip(way.pairs, way.homes, way.near, strict=True)):
        scored: list[_Scored] = []
        if number in way.jumps:
            above = most
        if number in way.rows:
            cost = way.rows[number]
            for atom, best in waiting[cost]:
                ended.put(atom, best - cost)
            waiting[cost].clear()
        for atom, weight in run:
            here = going.get(homes[atom])
            best = max(0.0, above - JUMP_COST, ended.before(atom), 0.0 if here is None else here.before(atom))
            for other in near.get(atom, ()):
                best = max(best, row[other] + NEXT_BONUS)
            if atom in row and (number, atom) not in way.full:
                best = max(best, row[atom])
            scored.append((atom, best + weight, weight))
        for atom, best, _ in scored:
            if homes[atom] not in going:
                going[homes[atom]] = _Best()
            going[homes[atom]].put(atom, best)
            for ways_above in waiting.values():
                ways_above.append((atom, best))
        if scored:
            row = {atom: best for atom, best, _ in scored}
            most = max(most, *row.values())
        out.append(scored)
    return out


Beside: TypeAlias = Callable[[int, int], Iterable[int]]  # of a run's number and an atom, the atoms it may go right on


NO_BOUNDS = Bounds()


def ways(
    pairs: Sequence[Sequence[Pair]], size: int, beside: Beside, bounds: Bounds = NO_BOUNDS
) -> list[dict[int, float]]:
    """For each run and each of the atoms it may be, what the best way to lay all runs weighs that lays this one there.
    beside: which atoms, of any, the run of that number goes right on when it is laid on that atom."""
    end = len(pairs)
    near: list[dict[int, list[int]]] = []
    back: list[dict[int, list[int]]] = [{} for _ in pairs]
    full: set[tuple[int, int]] = set()  # the runs and the atoms that do not hold both that run and the one before it
    turned_full: set[tuple[int, int]] = set()
    homes = [{atom: bounds.home(number, atom) for atom, _ in run} for number, run in enumerate(pairs)]
    last, row = -1, dict[int, int]()
    for number, here in enumerate(homes):
        goes = {
            atom: [other for other in beside(number, atom) if other in row and row[other] == home]
            for atom, home in (here if row else row).items()
        }
        near.append(goes)
        for atom, others in goes.items():
            for other in others:
                back[last].setdefault(size - 1 - other, []).append(size - 1 - atom)
        for atom in here.keys() & row.keys():
            if (number, atom) in bounds.full or row[atom] != here[atom]:
                full.add((number, atom))
                turned_full.add((end - 1 - last, size - 1 - atom))
        if here:
            last, row = number, here
    forward = _best(_Way(pairs, homes, near, bounds.jumps, bounds.rows, full))
    backward = _best(
        _Way(
            [[(size - 1 - atom, weight) for atom, weight in run] for run in reversed(pairs)],
            [{size - 1 - atom: home for atom, home in here.items()} for here in reversed(homes)],
            back[::-1],
            {end - number for number in bounds.jumps},
            {end - number: cost for number, cost in bounds.rows.items()},
            turned_full,
        )
    )
    out: list[dict[int, float]] = []
    for run, mirrored in zip(forward, reversed(backward), strict=True):
        rest = {size - 1 - atom: best for atom, best, _ in mirrored}
        out.append({atom: best + rest[atom] - weight for atom, best, weight in run})
    return out


def _heaviest(found: Sequence[Mapping[int, float]]) -> float:
    """What the best ways weigh, of what each run weighs on each atom (ways)."""
    return max((weight for run in found for weight in run.values()), default=0.0)


def _on_best(found: Sequence[Mapping[int, float]]) -> list[list[int]]:
    """For each run, the atoms it is laid on in the best ways, none for one that they pass over."""
    most = _heaviest(found)
    return [[atom for atom, weight in run.items() if weight > most - 1e-6] for run in found]


def _twice(best: Sequence[Sequence[int]], spoken: Collection[int]) -> tuple[set[tuple[int, int]], set[tuple[int, int]]]:
    """The runs, by number, that are laid on one atom alone which another run is laid on alone too, though no word is
    printed twice: the first of each, and the others. Parts of one word follow each other. spoken: the atoms that count."""
    first: dict[int, int] = {}
    last: dict[int, int] = {}
    once, again = set[tuple[int, int]](), set[tuple[int, int]]()
    above = -1
    for number, run in enumerate(best):
        if len(run) == 1 and run[0] in spoken:
            atom = run[0]
            if atom in first and last[atom] != above:
                once.add((first[atom], atom))
                again.add((number, atom))
            first.setdefault(atom, number)
            last[atom] = number
        above = number if run else above
    return once, again


def ways_once(
    pairs: Sequence[Sequence[Pair]], size: int, beside: Beside, bounds: Bounds, spoken: Collection[int]
) -> list[dict[int, float]]:
    """As ways, of those that lay no two runs on one of the atoms `spoken`, which hold a text that is printed once as a
    rule. Two that would both be on one may be there still: a command may print what it is given more than once."""
    found = ways(pairs, size, beside, bounds)
    shared: set[tuple[int, int]] = set()
    for _ in range(TWICE_ROUNDS_MAX):
        once, again = _twice(_on_best(found), spoken)
        if not again:
            break
        shared |= once | again
        tried: list[tuple[list[list[Pair]], list[dict[int, float]]]] = []
        for barred in (once, again):
            left = [[pair for pair in run if (at, pair[0]) not in barred] for at, run in enumerate(pairs)]
            tried.append((left, ways(left, size, beside, bounds)))
        tried.sort(key=lambda one: -_heaviest(one[1]))
        (pairs, found), (_, other) = tried
        if _heaviest(found) - _heaviest(other) < 1e-6:
            found = [
                {atom: max(run.get(atom, 0.0), more.get(atom, 0.0)) for atom in run.keys() | more.keys()}
                for run, more in zip(found, other, strict=True)
            ]
            break
    most = _heaviest(found)
    for at, atom in shared:
        found[at][atom] = most
    return found


def choices(
    pairs: Sequence[Sequence[Pair]], size: int, beside: Beside, bounds: Bounds = NO_BOUNDS
) -> tuple[list[list[int]], float]:
    """For each run, the atoms it is laid on in the best ways to lay all of them (ways), none for one the best ways pass
    over; and what the best ways weigh."""
    found = ways(pairs, size, beside, bounds)
    return _on_best(found), _heaviest(found)


@dataclass(frozen=True, slots=True)
class _Laid:
    """The runs of a unit as they were laid, by their numbers. `pairs`: what each may be; `found`: what the best way weighs
    that lays it on each of those (ways); `best`: those that the best ways of all lay it on; `sure`: these without those
    that say nothing on their own; `beside`, `bounds`, `spoken`: what the ways were looked for with (ways_once); `asked`:
    what was found with a text on one list (with_on), by its first run, the one behind its last, and the list."""

    pairs: Sequence[Sequence[Pair]]
    found: Sequence[Mapping[int, float]]
    best: Sequence[Sequence[int]]
    sure: Sequence[Sequence[int]]
    beside: Beside
    bounds: Bounds
    spoken: Collection[int]
    asked: dict[tuple[int, int, int], Sequence[Sequence[int]]] = field(default_factory=dict)

    def _is_on(self, runs: range, home: int) -> bool:
        """Whether the best ways of all lay those runs, a text, on nothing but that list of the page."""
        return all(self.bounds.home(at, atom) == home for at in runs for atom in self.best[at])

    def with_on(self, runs: range, home: int) -> Sequence[Sequence[int]]:
        """What every run is laid on in the best ways that lay those runs, a text, on one list of the page: where the text
        is of that list, the texts above and below it were read before and after it, and that may move them."""
        if self._is_on(runs, home):
            return self.best  # none of the ways that are left out was one of the best
        key = (runs.start, runs.stop, home)
        if key not in self.asked:
            self.asked[key] = self._laid_with(runs, home)
        return self.asked[key]

    def _laid_with(self, runs: range, home: int) -> list[list[int]]:
        """What with_on finds, looked for anew: that takes as long as to lay the unit."""
        size = 1 + max((atom for run in self.found for atom in run), default=0)
        mine = [[pair for pair in self.pairs[at] if self.bounds.home(at, pair[0]) == home] for at in runs]
        pairs = [*self.pairs[: runs.start], *mine, *self.pairs[runs.stop :]]
        return _on_best(ways_once(pairs, size, self.beside, self.bounds, self.spoken))

    def on_list(self, runs: range, home: int) -> list[list[int]]:
        """What each of those runs, a text, is laid on in the best ways that lay all of them on one list of the page."""
        if self._is_on(runs, home):
            return [[*self.best[at]] for at in runs]
        mine = [
            [pair for pair in self.pairs[at] if pair[0] in self.found[at] and self.bounds.home(at, pair[0]) == home]
            for at in runs
        ]
        held = [atom for run in mine for atom, _ in run]
        if not home:  # it stands between the texts around it
            return [[*run] for run in self.with_on(runs, home)[runs.start : runs.stop]]
        if not held:
            return [[] for _ in runs]
        first, size = min(held), max(held) - min(held) + 1
        bounds = Bounds(
            jumps={at - runs.start for at in self.bounds.jumps if at in runs},
            full={(at - runs.start, atom - first) for at, atom in self.bounds.full if at in runs},
        )

        def beside(number: int, atom: int) -> Iterator[int]:
            """The atoms, of those of the list, that a run laid on atom goes right on."""
            return (other - first for other in self.beside(number + runs.start, atom + first) if other >= first)

        shifted = [[(atom - first, weight) for atom, weight in run] for run in mine]
        return [[atom + first for atom in run] for run in _on_best(ways(shifted, size, beside, bounds))]


@dataclass(slots=True)
class Text:
    """A text of a unit, a paragraph or one of the lists of the page, as far as its rows tell. `lists`: by the list of the
    page that all of it may be of (Atoms.homes), what each run is there; `numbered`: those of them whose number is printed
    in it; `others`: those of them that no best way lays it on, but whose commands may print what they do not hold of it.
    By run: the atoms that the best ways lay it on, without those that say nothing on their own (laid), those of a list
    that not all of the text may be of (rest), and those it is laid on where another text of the unit is of another of the
    lists that one may be of, each after its list (moved)."""

    lists: dict[int, list[list[int]]]
    numbered: set[int]
    others: set[int]
    laid: list[list[int]]
    rest: list[list[int]]
    moved: list[set[tuple[int, int]]]

    def told(self) -> list[list[int]]:
        """What each run is, in every list that the text and the others of the unit may be of. A run that is told nothing
        stands between the runs around it, whatever they are."""
        taken = self.others - self.lists.keys()  # by other texts (claimed)
        return [
            sorted({*run, *(atom for home, atom in more if home not in taken)}) if run and more else run
            for run, more in zip(self._by_lists(), self.moved, strict=True)
        ]

    def _by_lists(self) -> list[list[int]]:
        """What each run is, in every list that the text may be of: nothing where one of these does not say what it is."""
        if not self.numbered and not self.others:
            return self.laid
        lists = [*self.lists.values()]
        return [
            sorted({*rest}.union(*(told[number] for told in lists))) if all(told[number] for told in lists) else []
            for number, rest in enumerate(self.rest)
        ]


def _of_one_note(texts: Sequence[Text], home: int) -> Iterator[Text]:
    """The texts, in the order of the page, that may be the paragraphs of the note home, whose number the first is printed
    with: that one and those right below it, as long as each has no number that could be the note's and may stand behind
    the first there."""
    first, *below = texts
    yield first
    ends = min(next((run for run in reversed(first.lists[home]) if run), [-1]))
    for text in below:
        runs = text.lists.get(home, ())
        if home in text.numbered or not any(runs) or any(run and max(run) <= ends for run in runs):
            return
        yield text


def claimed(texts: Sequence[Text]) -> dict[int, int]:
    """How many texts of a page may be each float, caption and note of the source, which is printed once: the one that can
    only be that one, for its number is printed with it, takes it from the others, but not from the next paragraphs of the
    same note (_of_one_note). One that is left with none is told by what else its words may be. texts: in the order of the
    page."""
    left = [text for text in texts if text.lists.keys() != {0}]
    sure = True
    while sure:
        sure = False
        owners: dict[int, list[int]] = {}
        for number, text in enumerate(texts):
            if len(text.lists) == 1 and text.numbered:
                (home,) = text.numbered
                owners.setdefault(home, []).append(number)
        for home, (owner, *more) in owners.items():
            own = {id(text) for text in _of_one_note(texts[owner:], home)}
            for other in left if not more else ():
                if home in other.lists and id(other) not in own:
                    del other.lists[home]
                    other.numbered.discard(home)
                    other.others.add(home)  # so that it is told by the lists that are left
                    sure = True
    return Counter(home for text in left for home in text.lists if home)


class _Clause(NamedTuple):
    """A text of the source without spaces that a page prints in parts of its own: how many letters it has, and for each
    of its words the numbers of the printed runs that have letters of it, and the atoms it may be."""

    letters: int
    parts: list[tuple[tuple[int, ...], tuple[int, ...]]]


class Laying:
    """Lays the words of one unit on the atoms of the source between their windows."""

    def __init__(self, order: ReadingOrder, words: Sequence[PlacedWord]) -> None:
        """words: those of one unit, at least one, in the order they are printed in."""
        self._order: ReadingOrder = order
        self._words: Sequence[PlacedWord] = words
        first, last = min(word.window.first for word in words), max(word.window.last for word in words)
        self._atoms: range = order.atoms.between(first, last)
        began = bisect_left(order.stretch, order.stretch[last])
        self._read: range = order.atoms.between(began, last)  # all that was read by then
        self._refers: list[int] = [atom for atom in self._atoms if atom in order.atoms.refers]
        labels = order.atoms.labels.items()
        self._marks: set[int] = {
            atom for home, atom in labels if order.atoms.homes[atom] != home
        }  # a note's, in the text
        self._closed: set[int] = set()  # the lists of the page that other units alone may be
        self._common: set[str] = self._left_out()  # the texts whose runs are laid nowhere
        self._owner: list[int] = []  # the word of each run
        self.texts: list[Text] = self._in_order()  # what the words may be, text by text
        self._unsure: set[int] = set()  # the words of a text that stands elsewhere in more places than one
        # By word and run the atoms it is laid on; of a word that none but commands may print, those are apart.
        self._laid: list[list[list[int]]] = []
        self._unwritten: list[list[int]] = []
        self._referring: set[int] = set()  # the words that a reference prints in one of the best ways, sure or not
        self._lists: dict[
            int, set[int]
        ] = {}  # by row, the lists of the page that a text with a word laid in it may be of
        self._is_legible: bool = True  # whether the page gives the words as the source has them (_weigh)
        self._in_pieces: bool = False  # and whether most of them are a letter or two
        self._is_scattered: bool = (
            False  # whether they stand on the page in another order than TeX read them (_is_drawn)
        )

    def _settle(self, claims: Mapping[int, int]) -> None:
        """Tell the runs by what each text may be."""
        self._closed = claims.keys() - {home for text in self.texts for home in text.lists}
        refers = {*self._refers}
        runs = ([may[at] for may in text.lists.values()] for text in self.texts for at in range(len(text.laid)))
        self._referring = {
            number
            for number, mays in zip(self._owner, runs, strict=True)
            if any(not refers.isdisjoint(may) for may in mays)
        }
        out: list[list[list[int]]] = [[] for _ in self._words]
        owner = iter(self._owner)
        for text in self.texts:
            for run in text.told():
                number = next(owner)
                out[number].append(run)
                if run and text.lists:
                    self._lists.setdefault(self._words[number].line, set()).update(text.lists)
        self._laid = [[run if any(self._holds(at) for at in run) else [] for run in runs] for runs in out]
        self._unwritten = [
            [] if any(kept) else [at for run in runs for at in run] for runs, kept in zip(out, self._laid, strict=True)
        ]

    def _holds(self, atom: int) -> bool:
        """Whether the source holds the text of atom."""
        return bool(self._order.atoms.texts[atom])

    def _hits(self, text: str, atoms: range) -> range:
        """Which of the atoms that are text, by their number among those of the whole source, are among atoms."""
        hits = self._order.atoms.where.get(text, ())
        return range(bisect_left(hits, atoms.start), bisect_left(hits, atoms.stop))

    def _whole(self, text: str, atoms: range) -> list[Pair]:
        """The atoms that are text."""
        hits = self._order.atoms.where.get(text, ())
        weight = weight_of(text)
        return [(hits[at], weight) for at in self._hits(text, atoms) if self._is_open(hits[at])]

    def _left_out(self) -> set[str]:
        """The texts that stand at so many places, for so many of the words, that no answer could wait until all were weighed.
        Their runs are laid on nothing and are no part of what is: such a word came from between the words around it."""
        pairs: Counter[str] = Counter()
        for word in self._words:
            atoms = self._order.atoms.between(word.window.first, word.window.last)
            for text in chain.from_iterable(self._read_as(run, atoms) for run in runs_in(word.text)):
                pairs[text] += len(self._hits(text, atoms))
        left = pairs.total()
        out: set[str] = set()
        for text, number in pairs.most_common():
            if left <= PAIRS_MAX:
                break
            out.add(text)
            left -= number
        return out

    def _read_as(self, run: str, atoms: range) -> Iterable[str]:
        """The texts that a run of a word is looked for as: itself, or each of its letters where the source writes it so
        (x_i)."""
        if len(run) == 1 or self._hits(run, atoms) or not all(self._hits(letter, atoms) for letter in run):
            return (run,)
        return run

    def _is_open(self, atom: int) -> bool:
        """Whether the words may be of the list of the page that atom is of."""
        return self._order.atoms.homes[atom] not in self._closed

    def _parts(self, text: str, atoms: range) -> list[Pair]:
        """The atoms that begin or end with text, a word broken over two rows, or that text begins or ends with, one the
        source writes in two."""
        if len(text) < 2 or len(atoms) > PART_ATOMS_MAX:
            return []
        out: list[Pair] = []
        for atom in self._order.atoms.alike(text, atoms):
            if not self._is_open(atom):
                continue
            written = self._order.atoms.texts[atom]
            shorter, longer = sorted((text, written), key=len)
            if 1 < len(shorter) < len(longer) and (longer.startswith(shorter) or longer.endswith(shorter)):
                weight = PART_WEIGHT * min(len(shorter), RUN_WEIGHT_MAX)
                out.append((atom, min(weight, UNWRITTEN_WEIGHT) if text.isdigit() else weight))  # as a command's number
        return out

    def _runs(self, word: PlacedWord) -> Iterator[tuple[str, list[Pair]]]:
        """The runs of letters or digits of a word, and what each may be: itself, letter by letter where the source writes it
        so (_read_as), or a part of a word or a word of which one is a part (3kg)."""
        atoms = self._order.atoms.between(word.window.first, word.window.last)
        for text in chain.from_iterable(self._read_as(run, atoms) for run in runs_in(word.text)):
            if text not in self._common:
                yield text, self._whole(text, atoms) or self._parts(text, atoms)

    def _in_order(self) -> list[Text]:
        """The texts of the unit, by the best ways to lay all words in their order."""
        texts: list[str] = []
        pairs: list[list[Pair]] = []
        owner = self._owner
        counted = {word.text for word in self._words if word.counts}
        for number, word in enumerate(self._words):
            for text, found in self._runs(word):
                texts.append(text)
                pairs.append(found)
                owner.append(number)
                if text in counted:  # one line may hold the item's number, or one that only equals it
                    pairs[-1] = [(atom, UNWRITTEN_WEIGHT) for atom, _ in found]
        unspaced = self._unspaced(texts, pairs, owner)
        broken = unspaced | self._broken(texts, pairs, owner) | self._split(texts, pairs, owner)
        cut = self._cut_off(texts, pairs, owner)
        self._let_commands_print(texts, pairs, owner, counted, cut)
        base = self._atoms.start
        words = [self._words[number] for number in owner]
        jumps, begins = set[int](), set[int]()
        rows: dict[int, float] = {}
        for at, (above, word) in enumerate(pairwise(words), 1):
            if above.row != word.row:
                jumps.add(at)
            if above.line != word.line:
                rows[at] = 0.0 if word.opens else CHANGE_COST
                begins.update([at] if word.opens else [])

        full = {(number, atom - base) for number, atom in self._full(texts, pairs, owner, broken)}

        def beside(number: int, atom: int) -> Iterator[int]:
            """The atoms that a run laid on atom goes right on: none where it may begin another text."""
            if words[number - 1].counts or number in begins:
                return
            yield from (other - base for other in self._order.atoms.before(atom + base))
            alone = not self._order.atoms.texts[atom + base] and (number, atom) not in full
            if alone or (number, atom + base) in broken:
                yield atom

        atoms = self._order.atoms
        homes = {atom - base: atoms.homes[atom] for atom in self._atoms if atoms.homes[atom]}
        labels = {atom - base: home for home, atom in atoms.labels.items() if atom in self._atoms}
        shifted = [[(atom - base, weight) for atom, weight in run] for run in pairs]
        bounds = Bounds(
            jumps,
            rows if self._words[0].unit != WHOLE_PAGE else {},
            full,
            *((homes, labels) if self._words[0].unit != WHOLE_PAGE else ()),
            counted={at for at, word in enumerate(words) if word.counts},
        )
        spoken = {
            atom - base
            for atom in self._atoms
            if atoms.texts[atom] and atoms.places[atom] == atoms.written[atom] and atom not in atoms.aside
        }
        found = ways_once(shifted, len(self._atoms), beside, bounds, spoken)
        best = _on_best(found)
        self._let_references_print(shifted, best)
        sure = list(self._sure(shifted, best))
        laying = _Laid(shifted, found, best, sure, beside, bounds, spoken)
        parts = list(self._apart(best, begins, bounds))
        out = [self._text(runs, lists, texts, laying) for runs, lists in parts]
        if len(parts) > 1:
            self._move([runs for runs, _ in parts], out, laying)
        return out

    def _move(self, parts: Sequence[range], texts: Sequence[Text], laying: _Laid) -> None:
        """Let the runs of each text of the unit be what they are laid on, too, where another text is of another of the lists
        that one may be of. parts: the runs of each."""
        base = self._atoms.start
        for runs, text in zip(parts, texts, strict=True):
            for home in text.lists if len(text.lists) > 1 else ():
                found = laying.with_on(runs, home)
                for others, other in zip(parts, texts, strict=True):
                    for at, more in zip(others, other.moved, strict=True) if other is not text else ():
                        more.update((laying.bounds.home(at, atom), atom + base) for atom in found[at])

    def _apart(
        self, best: Sequence[Sequence[int]], begins: Collection[int], bounds: Bounds
    ) -> Iterator[tuple[range, set[int]]]:
        """The texts of the unit, by the numbers of their runs, and the lists of the page that the best ways lay all of
        each on: one ends where a row begins with a box, and where the next is of no list that all of it may be of."""
        start = row = 0
        lists: set[int] | None = None
        for number, run in enumerate(best):
            row = number if number in bounds.rows else row
            here = {bounds.home(number, atom) for atom in run}
            if number in begins or (here and lists is not None and lists.isdisjoint(here)):
                yield range(start, row), lists or set()
                start, lists = row, None
            if here:
                lists = here if lists is None else lists & here
        yield range(start, len(best)), lists or set()

    def _text(self, runs: range, lists: Collection[int], texts: Sequence[str], laying: "_Laid") -> Text:
        """What the text of those runs may be. lists: those of the page that the best ways lay all of it on."""
        atoms, base, bounds, found = self._order.atoms, self._atoms.start, laying.bounds, laying.found
        most = _heaviest(found)
        held = {bounds.home(at, atom) for at in runs for atom in found[at]}
        if bounds.homes:
            held.update(atoms.homes[atom] for atom in self._refers)
        may = [[*laying.best[at]] for at in runs]
        laid = [[*laying.sure[at]] for at in runs]
        by: dict[int, list[list[int]]] = {}
        numbered: set[int] = set()
        told: list[Collection[int]] = []  # by each of `lists` that tells all of the text, what its commands print of it
        for home in sorted(held.union(lists), key=lambda home: (home not in lists, home)):
            here = laying.on_list(runs, home)
            referred = self._referred(runs, here, laying.best, home) if bounds.homes else {}
            printed = self._by_commands(runs, here, referred, texts)
            if home in lists:
                told += [] if printed is None else [printed]
            elif printed is None:
                continue
            elif told:
                loss = min(
                    (most - found[at][atom] for at, run in zip(runs, here, strict=True) for atom in run), default=0.0
                )
                marks = {
                    at for at, run in zip(runs, here, strict=True) if any(atom + base in self._marks for atom in run)
                }
                named = {at: weight for at, weight in printed.items() if at not in marks}  # no reference prints a mark
                chance = max(sum(weight for at, weight in named.items() if at not in known) for known in told)
                if chance > APART_WEIGHT_MIN or loss > self._gain_max(runs, home, laying, texts):
                    continue
            label = atoms.labels.get(home, -1) - base
            if any(label in run and bounds.home(at, label) == home for at, run in zip(runs, here, strict=True)):
                numbered.add(home)
            for number, at in enumerate(runs):
                here[number] = referred.get(at, here[number])
                if home in lists:
                    may[number] = sorted({*may[number], *here[number]})
                    laid[number] = sorted({*laid[number], *here[number]}) if laid[number] or at in referred else []
            by[home] = [[atom + base for atom in run] for run in here]
        rest = [{atom + base for atom in run} for run in may]
        for home in lists:
            for run, known in zip(rest, by[home], strict=True):
                run.difference_update(known)
        return Text(
            by,
            numbered,
            by.keys() - lists,
            [[atom + base for atom in run] for run in laid],
            [*map(sorted, rest)],
            [set() for _ in runs],
        )

    def _gain_max(self, runs: range, home: int, laying: _Laid, texts: Sequence[str]) -> float:
        """What the best ways may weigh more, by chance alone, than the way the unit was read when the text of those runs is
        of that list of the page: each run that a command may have printed weighs all its letters on a word that is the
        same, and stands beside two others there."""
        base = self._atoms.start
        gain = 0.0
        for at, (run, text) in enumerate(zip(laying.pairs, texts, strict=True)):
            commands = (atom for atom, _ in run if not self._holds(atom + base))
            if any(at not in runs or laying.bounds.home(at, atom) == home for atom in commands):
                gain += weight_of(text) + 2 * NEXT_BONUS
        return gain

    def _by_commands(
        self, runs: range, here: Sequence[Sequence[int]], referred: Collection[int], texts: Sequence[str]
    ) -> dict[int, float] | None:
        """By number what each of those runs weighs that a command prints and no line holds when they are the text of one
        list of the page (here); None when nothing there prints one of them."""
        base = self._atoms.start
        out: dict[int, float] = {}
        for at, run in zip(runs, here, strict=True):
            if any(self._holds(atom + base) for atom in run):
                continue
            if not run and at not in referred:
                return None
            out[at] = weight_of(texts[at])
        return out

    def _referred(
        self, text: range, may: Sequence[Sequence[int]], best: Sequence[Sequence[int]], home: int
    ) -> dict[int, list[int]]:
        """By number, the references of one list of the page that may print a run of a text that is laid on nothing there
        (may): those of its window that stand between what the runs around it are laid on."""
        atoms, base = self._order.atoms, self._atoms.start
        refers = [atom for atom in self._refers if atoms.homes[atom] == home]
        set_apart = len({self._words[self._owner[number]].behind for number in text} - {None}) > 1
        ends = [len(self._atoms)] * len(may)
        for at in range(len(may) - 1, 0, -1):
            ends[at - 1] = max(may[at], default=ends[at])
        above = max((atom for run in best[: text.start] for atom in run), default=0)
        out: dict[int, list[int]] = {}
        for number, laid, below in zip(text, may, ends, strict=True):
            if laid:
                above = min(laid)
                continue
            word = self._words[self._owner[number]]
            held = atoms.between(word.window.first, word.window.last)
            found = [atom - base for atom in refers if atom in held and above <= atom - base <= below]
            if set_apart and word.behind is not None:
                found = [atom for atom in found if atom + base not in atoms.pictures]
            if found:
                out[number] = found
        return out

    def _full(
        self,
        texts: Sequence[str],
        pairs: Sequence[Sequence[Pair]],
        owner: Sequence[int],
        broken: Collection[tuple[int, int]],
    ) -> Iterator[tuple[int, int]]:
        """The runs, by number, and the atoms whose text is too short for both that run and the last before it that may be
        anywhere: one word of the source is not two printed ones, though each may be a part of it, a note's mark is one
        number, and a picture is one box, in which TeX sets no two words apart."""
        written = self._order.atoms.texts
        pictures = self._order.atoms.pictures
        for above, number in pairwise(number for number, run in enumerate(pairs) if run):
            both = {atom for atom, _ in pairs[above]}
            size = len(texts[above]) + len(texts[number])
            apart = self._is_set_apart(self._words[owner[above]], self._words[owner[number]])
            for atom, _ in pairs[number]:
                if atom not in both or (number, atom) in broken:
                    continue
                if (
                    0 < len(written[atom]) < size
                    or (atom in self._marks and owner[above] != owner[number])
                    or (apart and atom in pictures)
                ):
                    yield number, atom

    def _is_set_apart(self, one: PlacedWord, other: PlacedWord) -> bool:
        """Whether TeX set the two words itself: a node of the record parts them, or they are in two rows."""
        return one.behind is not None and other.behind is not None and one.behind != other.behind

    def _broken(self, texts: Sequence[str], pairs: list[list[Pair]], owner: Sequence[int]) -> set[tuple[int, int]]:
        """Let the two parts of a word that is broken over two rows be that word, each for all it weighs: a Korean one is
        broken without a hyphen. The number of each second part, and the atom it goes on with."""
        out: set[tuple[int, int]] = set()
        for number in range(1, len(texts)):
            one, other = self._words[owner[number - 1]], self._words[owner[number]]
            ends = one.text.rstrip("".join(_HYPHENS)).endswith(texts[number - 1])
            if one.row == other.row or not ends or not other.text.startswith(texts[number]):
                continue
            first, last = max(one.window.first, other.window.first), min(one.window.last, other.window.last)
            for atom, _ in self._whole(texts[number - 1] + texts[number], self._order.atoms.between(first, last)):
                for part in (number - 1, number):
                    kept = [pair for pair in pairs[part] if pair[0] != atom]
                    pairs[part] = sorted([*kept, (atom, weight_of(texts[part]))])
                out.add((number, atom))
        return out

    def _unspaced(self, texts: list[str], pairs: list[list[Pair]], owner: list[int]) -> set[tuple[int, int]]:
        """Let runs of a script without spaces (unspaced_words) that are printed one after the other, over the end of a row
        too, be what the source holds of their letters: some of them one clause, and one of them the end of a line of the
        file and the beginning of the next, which is two runs from here on. The number of each run that goes on with the
        atom of the one before it, and that atom."""
        out: set[tuple[int, int]] = set()
        if len(self._atoms) > PART_ATOMS_MAX or not any(map(is_unspaced, texts)):
            return out
        new_texts, new_pairs, new_owner = list[str](), list[list[Pair]](), list[int]()
        for runs in self._adjoining(texts, owner):
            found = self._in_clauses(runs, texts, pairs, owner) if any(is_unspaced(texts[at]) for at in runs) else None
            for text, may, word, goes_on in found or [(texts[at], pairs[at], owner[at], ()) for at in runs]:
                out.update((len(new_texts), atom) for atom in goes_on)
                new_texts.append(text)
                new_pairs.append(may)
                new_owner.append(word)
        texts[:], pairs[:], owner[:] = new_texts, new_pairs, new_owner
        return out

    def _adjoining(self, texts: Sequence[str], owner: Sequence[int]) -> Iterator[range]:
        """The runs, by their numbers, that are printed one after the other with no sign between them and that the source
        may write as one word (may_adjoin): all of them, some alone."""
        start = 0
        for number in range(1, len(texts)):
            one, other = self._words[owner[number - 1]], self._words[owner[number]]
            if one is other:
                beside = texts[number - 1] + texts[number] in one.text
            else:
                beside = one.text.endswith(texts[number - 1]) and other.text.startswith(texts[number])
            if not beside or one.counts or not may_adjoin(texts[number - 1], texts[number]):
                yield range(start, number)
                start = number
        if texts:
            yield range(start, len(texts))

    def _in_clauses(
        self, runs: range, texts: Sequence[str], pairs: Sequence[list[Pair]], owner: Sequence[int]
    ) -> list[tuple[str, list[Pair], int, set[int]]] | None:
        """The runs of one text without a sign in it, each cut where the source begins another word: the letters of each part,
        what it may be, its word, and the atoms that it shares with the part before it. None where they are what they were."""
        text = "".join(texts[at] for at in runs)
        if len(runs) == 1 and (len(text) < 2 or any(weight >= weight_of(text) for _, weight in pairs[runs.start])):
            return None  # it is a word of the source
        windows = [self._words[owner[at]].window for at in runs]
        among = self._order.atoms.between(min(one.first for one in windows), max(one.last for one in windows))
        found = [piece for piece in pieces(text, self._order.atoms, among) if self._is_open(piece.atom)]
        if not found:
            return None
        inner = cuts(found, self._order.atoms)
        out: list[tuple[str, list[Pair], int, set[int]]] = []
        begin, above = 0, set[tuple[int, int]]()  # the pieces that the part before is of, by atom and where they begin
        for at, window in zip(runs, windows, strict=True):
            end = begin + len(texts[at])
            held = self._order.atoms.between(window.first, window.last)
            ends = [begin, *sorted(cut for cut in inner if begin < cut < end), end]
            for first, last in pairwise(ends):
                part = text[first:last]
                may = dict(pairs[at]) if len(ends) == 2 else {}
                mine = [one for one in found if one.start <= first and last <= one.stop and one.atom in held]
                for one in mine:
                    weight = weight_of(part) * (1.0 if one.whole else PART_WEIGHT)
                    may[one.atom] = max(may.get(one.atom, 0.0), weight)
                here = {(one.atom, one.start) for one in mine}
                out.append((part, sorted(may.items()), owner[at], {atom for atom, _ in here & above}))
                above = here
            begin = end
        return out

    def _split(self, texts: Sequence[str], pairs: list[list[Pair]], owner: Sequence[int]) -> set[tuple[int, int]]:
        """Let a letter that is printed apart from the word it ends in the source be a part of that word, for a part's
        weight, and what stands before it too when it is one letter: a Korean particle after a word in another font, which
        the page parts from it, or both letters of a word that a logo or a listing sets apart (k o.TeX, i f). A Latin letter
        behind a longer run is a word or a unit of its own (10 m). The number of each such letter, and the atom it goes on
        with."""
        out: set[tuple[int, int]] = set()
        for number in range(1, len(texts)):
            one, other = self._words[owner[number - 1]], self._words[owner[number]]
            if len(texts[number]) != 1 or one.row != other.row or one is other:
                continue
            if not _is_syllable(texts[number]) and not (len(texts[number - 1]) == 1 and texts[number - 1].isalpha()):
                continue
            if not one.text.endswith(texts[number - 1]) or not other.text.startswith(texts[number]):
                continue
            first, last = max(one.window.first, other.window.first), min(one.window.last, other.window.last)
            for atom, _ in self._whole(texts[number - 1] + texts[number], self._order.atoms.between(first, last)):
                for part in (number - 1, number):
                    if atom not in {held for held, _ in pairs[part]}:
                        pairs[part] = sorted([*pairs[part], (atom, PART_WEIGHT * weight_of(texts[part]))])
                out.add((number, atom))
        return out

    def _cut_off(self, texts: Sequence[str], pairs: list[list[Pair]], owner: Sequence[int]) -> set[int]:
        """Let the Hangul syllable or the Chinese letter that the text begins with be the last of a word, and the one it ends
        with the first, for a part's weight: the page ends within a word there, and the rest is on another. The numbers of
        those that no line holds otherwise."""
        out: set[int] = set()
        if len(texts) < 2 or len(self._atoms) > PART_ATOMS_MAX:
            return out
        for number, step in ((0, 1), (len(texts) - 1, -1)):
            text, word = texts[number], self._words[owner[number]]
            if not _is_syllable(text) or word.text[::step][0] != text:
                continue
            held = {atom for atom, _ in pairs[number]}
            out.update([] if held else [number])
            for atom in self._order.atoms.between(word.window.first, word.window.last):
                written = self._order.atoms.texts[atom]
                if len(written) > 1 and written[::-step][0] == text and atom not in held and self._is_open(atom):
                    pairs[number].append((atom, PART_WEIGHT * weight_of(text)))
            pairs[number].sort()
        return out

    def _let_commands_print(
        self,
        texts: Sequence[str],
        pairs: list[list[Pair]],
        owner: Sequence[int],
        counted: Collection[str],
        cut: Collection[int],
    ) -> None:
        """Let each run be printed by a command whose text no line holds, too, where one stands beside what the runs before
        and after it may be: a number, a name, a word of another program's; one that prints a number prints that, and the
        name beside it, no other word. counted: the numbers of items and notes, which
        weigh no more than that even where a line holds them; cut: the runs that no line holds but as a part of a word
        that the page ends within (_cut_off), which a command prints as likely."""
        atoms = self._order.atoms
        written = atoms.texts
        found: list[set[int]] = [set() for _ in pairs]
        for numbers, near in ((range(len(pairs)), atoms.after), (range(len(pairs) - 1, -1, -1), atoms.before)):
            ends: Iterable[int] = ()
            for number in numbers:
                window = self._words[owner[number]].window
                held = atoms.between(window.first, window.last)
                for atom in ends:
                    if not written[atom] and atom in held:
                        found[number].add(atom)
                    found[number].update(at for at in near(atom) if not written[at] and at in held)
                ends = {atom for atom, _ in pairs[number]} | found[number] or ends
        # The text of a group that may be printed elsewhere tells no more of a number than a command here that prints one.
        aside = {text for text, run in zip(texts, pairs, strict=True) if any(atom in atoms.aside for atom, _ in run)}
        for number, (text, more) in enumerate(zip(texts, found, strict=True)):
            most = UNWRITTEN_WEIGHT if not pairs[number] or text.isdigit() else UNWRITTEN_WEIGHT_OF_HELD
            if number in cut:
                most = PART_WEIGHT * weight_of(text)
            window = self._words[owner[number]].window
            held = atoms.between(window.first, window.last)
            counts = is_number(text)
            named = counts or any(map(is_number, texts[max(0, number - 1) : number + 2]))
            extra = [
                (atom, min(weight_of(text), most))
                for atom in more
                if atom in held and (counts if atom in self._marks else named or atom not in atoms.counts)
            ]
            if text.isdigit() and text in aside and text not in counted:
                known = atoms.refers | atoms.counts
                extra = [
                    (atom, weight_of(text) if atom in known else min(weight_of(text), LONE_WEIGHT_MAX))
                    for atom, _ in extra
                ]
            pairs[number] = sorted([*pairs[number], *extra])

    def _let_references_print(self, pairs: Sequence[Sequence[Pair]], chosen: list[list[int]]) -> None:
        """Let each run that is laid on a word of a group whose text may be printed elsewhere, but not between the runs beside
        it in print, be printed as well by the reference that stands beside what one of those is laid on: \\autoref prints a
        word that a caption may hold too."""
        atoms, base = self._order.atoms, self._atoms.start
        laid = [{atom + base for atom in run} for run in chosen]
        told = [number for number, run in enumerate(laid) if run]
        for at, number in enumerate(told):
            above = laid[told[at - 1]] if at else set[int]()
            below = laid[told[at + 1]] if at + 1 < len(told) else set[int]()
            here = laid[number]
            if not here <= atoms.aside or (self._goes_on(above, here) and self._goes_on(here, below)):
                continue
            homes = {atoms.homes[atom] for atom in here}
            chosen[number] += [
                atom - base
                for atom in (other + base for other, _ in pairs[number])
                if atom in atoms.refers
                and atoms.homes[atom] in homes
                and (atom in above or atom in below or self._goes_on(above, [atom]) or self._goes_on([atom], below))
            ]

    def lines(self, claims: Mapping[int, int]) -> Iterator[WordLines]:
        """Where each word came from. claims: how many units of the page may be each list of it."""
        self._settle(claims)
        laid = self._laid
        apart = [0] * len(self._words)  # the number of the text a word is of that was laid on its own, 0 for none
        loose = list(self._loose(laid))
        texts = [[found for _, found in self._runs(word)] for word in self._words]
        for first, last in loose:
            self._lay_apart(first, texts[first:last], laid, apart, once=False)
        # What TeX kept is found in what it had read by then; the entry of a list, in what the build before this one read,
        # and a text of a file that a macro reads again, in that file as it was read first.
        if self._words[0].unit != WHOLE_PAGE:
            for among in (self._read, range(len(self._order.atoms.texts))):
                for first, last in loose:
                    self._lay_apart(first, self._everywhere(first, last, among), laid, apart, once=True)
                    self._lay_clauses(first, last, among, laid, apart)
        self._is_scattered = self._is_drawn(laid, apart)
        self._lengthen(laid, apart)
        self._weigh(laid)
        atoms = self._order.atoms
        spans = [None if apart[number] or self._in_pieces else self._span(runs) for number, runs in enumerate(laid)]
        for number, (runs, (before, after)) in enumerate(zip(laid, _around(spans), strict=True)):
            held = [atom for run in runs for atom in run]
            if number in self._unsure or (held and (self._words[number].counts or self._in_pieces)):
                at = {self._order.atoms.written[atom] for atom in held}.union(
                    self._inside(self._words[number], None, None)
                )
                yield WordLines(self._order.named(sorted(at)), "between")
            elif self._is_scattered:
                at, is_sure = self._drawn_at(self._words[number], held)
                yield WordLines(self._order.named(sorted(at)), "written" if is_sure else "between")
            elif held:
                at = self._named(held)
                lent = all(atoms.lent[atom] for atom in held)
                unsure = len(at) > 1 and not all(map(self._holds, held))  # as likely a command's as a text's
                yield WordLines(at, "between" if unsure else "called" if lent else "written")
            elif self._unwritten[number]:
                at = self._by_a_command(number, laid, before, after)
                yield WordLines(self._order.named(sorted(at)), "between")
            else:
                # Between the words around it that the source holds in its order.
                yield WordLines(self._order.named(self._inside(self._words[number], before, after)), "between")

    def _by_a_command(
        self, number: int, laid: Sequence[Sequence[Sequence[int]]], before: int | None, after: int | None
    ) -> set[int]:
        """The places a word that no text of the source is laid on may have come from: the commands that may print it, or
        where the source holds it out of its turn. before, after: the atoms that the words around it were laid on."""
        written = self._order.atoms.written
        at = {written[atom] for atom in self._unwritten[number]}
        taken = {atom for runs in laid for run in runs for atom in run} if self._is_referred(number) else ()
        at.update(self._out_of_turn(self._words[number], taken))
        if not self._is_legible:  # a letter of a word the source holds, as likely as what the command prints
            at.update(self._inside(self._words[number], before, after))
        return at

    def _is_drawn(self, laid: Sequence[Sequence[Sequence[int]]], apart: Sequence[int]) -> bool:
        """Whether the unit is of the labels of a picture, of which no word says what stands before or behind another: words
        of which only the box around them is known (their unit is below 0), and nothing says that the source holds them in
        the order of the page. That is said by those that say something on their own, where nearly all that the source holds
        (TEXT_ORDER_MIN) are laid in that order: a coloured box that was moved the same way holds a text, and may print a
        word of it out of its turn. Where there are none of these, it is said by half of the rest."""
        if self._words[0].unit >= WHOLE_PAGE or self._words[0].furniture:
            return False
        held = [
            (weight_of(run) > LONE_WEIGHT_MAX, bool(atoms) and not apart[number])
            for number, (word, runs) in enumerate(zip(self._words, laid, strict=True))
            for run, atoms in zip_longest(runs_in(word.text), runs, fillvalue="")
            if atoms or self._whole(run, self._atoms)
        ]
        telling = [in_order for is_telling, in_order in held if is_telling]
        return (
            sum(telling) < TEXT_ORDER_MIN * len(telling)
            if telling
            else 2 * sum(in_order for _, in_order in held) < len(held)
        )

    def _drawn_at(self, word: PlacedWord, held: Iterable[int]) -> tuple[set[int], bool]:
        """The places a label of a picture may have come from, and whether that is one for sure: those where the source
        holds it whole, or else the atoms it was laid on (held). What says nothing on its own, a digit or a letter, may be
        any command's too."""
        written = self._order.atoms.written
        whole = [{written[atom] for atom, _ in self._whole(run, self._atoms)} for run in runs_in(word.text)]
        at = set[int]().union(*whole[:1]).intersection(*whole[1:]) or {written[atom] for atom in held}
        if at and sum(map(weight_of, runs_in(word.text))) > LONE_WEIGHT_MAX:
            return at, len(at) == 1
        return at.union(self._inside(word, None, None)), False

    def _weigh(self, laid: Sequence[Sequence[Sequence[int]]]) -> None:
        """Tell whether the page gives the unit's words as the source has them: it holds half of a text's weight. It does
        not of one whose font does not name its letters or that is printed letter by letter. Such a text tells nothing by
        what it does not hold; and where most of its words are a letter or two (`_in_pieces`), a word it holds may be
        anywhere it is written, for none beside it says where. One lighter than SOLID_WEIGHT_MIN may as well be what a
        command prints."""
        weights = [
            (weight_of(run), bool(atoms))
            for word, runs in zip(self._words, laid, strict=True)
            for run, atoms in zip_longest(runs_in(word.text), runs, fillvalue="")
            if not run.isdigit()
        ]
        printed = sum(weight for weight, _ in weights)
        self._is_legible = printed < SOLID_WEIGHT_MIN or 2 * sum(weight for weight, held in weights if held) >= printed
        pieces = sum(weight <= LONE_WEIGHT_MAX for weight, _ in weights)
        self._in_pieces = not self._is_legible and 2 * pieces > len(weights)

    def _named(self, atoms: Iterable[int]) -> tuple[tuple[int, int], ...]:
        """The input and the line that each of atoms is written on, each once."""
        written = self._order.atoms.written
        return self._order.named(sorted({written[atom] for atom in atoms}))

    def _sure(self, pairs: Sequence[Sequence[Pair]], chosen: Sequence[list[int]]) -> Iterator[list[int]]:
        """chosen, where each run is laid, without those that say nothing on their own. Of words less than half of which the
        source holds, another program's or a class's, that is each that stands alone: a long word too is somewhere in a
        long text."""
        printed = sum(weight_of(run) for word in self._words for run in runs_in(word.text) if run not in self._common)
        held = [max(weight for _, weight in run) if atoms else 0.0 for run, atoms in zip(pairs, chosen, strict=True)]
        homes = self._order.atoms.homes[self._atoms.start : self._atoms.stop]
        return _without_lone(held, chosen, homes, LONE_WEIGHT_MAX if 2 * sum(held) >= printed else RUN_WEIGHT_MAX)

    def _loose(self, laid: Sequence[Sequence[Sequence[int]]]) -> Iterator[tuple[int, int]]:
        """The stretches of words (first, one past the last) that may be a text printed out of its turn: all but those that
        are laid one right beside the other and weigh SOLID_WEIGHT_MIN together."""
        cuts = [0]
        above: Sequence[int] = ()
        for number, runs in enumerate(laid):
            if not runs_in(self._words[number].text):
                continue
            here = runs[0] if runs else ()
            if not self._goes_on(above, here) and number:
                cuts.append(number)
            above = runs[-1] if runs else ()
        cuts.append(len(laid))
        first = 0
        for start, end in pairwise(cuts):
            if start < end and self._value(laid[start:end]) >= SOLID_WEIGHT_MIN:
                if first < start:
                    yield first, start
                first = end
        if first < len(laid):
            yield first, len(laid)

    def _goes_on(self, above: Collection[int], here: Iterable[int]) -> bool:
        """Whether a run laid on one of here may be printed right after one laid on one of above."""
        return any(near in above for atom in here for near in self._order.atoms.before(atom))

    def _is_in_place(self, atom: int) -> bool:
        """Whether TeX sets atom where it read it, no text that it kept."""
        atoms = self._order.atoms
        return atoms.lent[atom] or atoms.places[atom] == atoms.written[atom]

    def _value(self, laid: Iterable[Sequence[Sequence[int]]]) -> float:
        """What words weigh as they are laid, and those that stand one right after another."""
        total = 0.0
        above: Sequence[int] = ()
        for runs in laid:
            for run in runs:
                if run:
                    total += max(weight_of(self._order.atoms.texts[atom]) for atom in run)
                    total += NEXT_BONUS * self._goes_on(above, run)
                above = run
        return total

    def _everywhere(self, first: int, last: int, among: range) -> list[list[list[Pair]]]:
        """By word and run what the words first to last may be among all atoms of `among`. A run that stands at more than
        PLACES_MAX is looked for only beside those around it."""
        words = [runs_in(word.text) for word in self._words[first:last]]
        runs = [run for word in words for run in word]
        where, atoms = self._order.atoms.where, self._order.atoms
        found = [self._whole(run, among) if len(where.get(run, ())) <= PLACES_MAX else None for run in runs]
        for numbers, near in ((range(len(runs)), atoms.after), (range(len(runs) - 1, -1, -1), atoms.before)):
            beside: list[Pair] = []
            for number in numbers:
                known = found[number]
                if len(where.get(runs[number], ())) > PLACES_MAX:
                    more = {
                        at
                        for atom, _ in beside
                        for at in near(atom)
                        if atoms.texts[at] == runs[number] and self._is_open(at)
                    }
                    known = sorted({*(known or ()), *((atom, weight_of(runs[number])) for atom in more)})
                    found[number] = known
                beside = known or []
        each = iter(found)
        return [[next(each) or [] for _ in word] for word in words]

    def _lay_apart(
        self,
        start: int,
        texts: Sequence[Sequence[Sequence[Pair]]],
        laid: list[list[list[int]]],
        apart: list[int],
        *,
        once: bool,
    ) -> None:
        """Lay words, from the number start on, on their own, those of them that stand word for word in the source and weigh
        more there than where they are laid: a text TeX printed out of its turn, such as one of the notes under a title or
        the second of its authors, or one it kept, such as the title itself. texts: by word and run what each may be;
        once: only where they stand so in one place, or
        in several when they are laid nowhere."""
        runs = [(number, at) for number, word in enumerate(texts, start) for at in range(len(word))]
        for match in word_for_word([run for word in texts for run in word], self._order.atoms):
            here = runs[match.start : match.start + match.size]
            first, last = here[0][0], here[-1][0] + 1
            many = once and len(self._lines(match)) > 1
            light = match.weight - NEXT_BONUS * match.size < APART_WEIGHT_MIN  # a command may print as much
            if many and (light or any(map(any, laid[first:last]))):
                continue
            gain = APART_GAIN_MIN if any(map(any, laid[first:last])) else 0.0
            referred = any(map(self._is_referred, range(first, last)))
            short = match.weight - NEXT_BONUS * match.size < REFERRED_WEIGHT_MAX
            if referred and short:
                continue
            referred |= short and any(
                self._unwritten[number] or number in self._referring for number in range(first, last)
            )
            if match.weight < self._value(laid[first:last]) + gain or self._is_known(first, last, laid, apart):
                continue
            name = max(apart) + 1
            for number in range(first, last):
                laid[number] = [[] for _ in texts[number - start]]
                apart[number] = name
                if many or referred or (short and self._may_refer(number)):
                    self._unsure.add(number)
            for (number, at), chosen in zip(here, zip(*match.places, strict=True), strict=True):
                laid[number][at] = sorted(set(chosen))

    def _lay_clauses(self, first: int, last: int, among: range, laid: list[list[list[int]]], apart: list[int]) -> None:
        """Lay those of the words first to last that are laid nowhere on the one text among atoms that holds their letters,
        where it is of a script without spaces (reworded): what _lay_apart does for words that are the source's."""
        for free, numbers in groupby(range(first, last), key=lambda number: not any(laid[number])):
            runs = [(number, at, run) for number in numbers for at, run in enumerate(runs_in(self._words[number].text))]
            text = "".join(run for _, _, run in runs)
            if not free or not is_unspaced(text):
                continue
            for clause in self._clauses([run for _, _, run in runs], among):
                words = {runs[at][0] for of, _ in clause.parts for at in of}
                short = 2 * clause.letters < REFERRED_WEIGHT_MAX
                if short and any(map(self._is_referred, words)):
                    continue
                name = max(apart) + 1
                for number in words:
                    if not any(laid[number]):  # a run that is left out for its many places has no place in it (_runs)
                        laid[number] = [[] for _ in runs_in(self._words[number].text)]
                for of, chosen in clause.parts:
                    for number, at, _ in (runs[each] for each in of):
                        laid[number][at] = sorted({*laid[number][at], *chosen})
                        apart[number] = name
                        if short and (self._unwritten[number] or self._may_refer(number)):
                            self._unsure.add(number)

    def _clauses(self, printed: Sequence[str], among: range) -> Iterator[_Clause]:
        """The clauses of the source, each on one line of it, whose letters are those of the runs printed: words of a
        script without spaces (reworded), and none that is a short part of the runs it is in."""
        atoms = self._order.atoms
        wording = reworded(printed, atoms, among, is_open=self._is_open)
        pairs = [
            [(atom, weight_alone(text)) for atom in atoms.where.get(text, ()) if atom in among and self._is_open(atom)]
            for text, _ in wording
        ]
        for match in word_for_word(pairs, atoms):
            texts = wording[match.start : match.start + match.size]
            letters = sum(len(text) for text, _ in texts)
            whole = 2 * letters >= sum(len(printed[at]) for at in {at for _, of in texts for at in of})
            if whole and len(self._lines(match)) == 1 and any(is_unspaced(text[1:]) for text, _ in texts):
                parts = zip((of for _, of in texts), zip(*match.places, strict=True), strict=True)
                yield _Clause(letters, list(parts))

    def _is_known(self, first: int, last: int, laid: Sequence[Sequence[Sequence[int]]], apart: Sequence[int]) -> bool:
        """Whether the words first to last are explained as they are: some of them are laid where they were read, or on a
        text of their own, and no others in a row weigh APART_WEIGHT_MIN, which a command among those may print."""
        most = here = 0.0
        known = False
        for number in range(first, last):
            if apart[number] or any(self._is_in_place(atom) for run in laid[number] for atom in run):
                known, here = True, 0.0
                continue
            here += sum(weight_of(run) + NEXT_BONUS for run in runs_in(self._words[number].text))
            most = max(most, here)
        return known and most < APART_WEIGHT_MIN

    def _is_referred(self, number: int) -> bool:
        """Whether the word of that number is explained by a reference, a citation or a date: a line that holds the same
        words was not kept for it."""
        return not self._order.atoms.refers.isdisjoint(self._unwritten[number])

    def _may_refer(self, number: int) -> bool:
        """Whether a reference stands in the window of the word of that number."""
        window = self._words[number].window
        held = self._order.atoms.between(window.first, window.last)
        return any(atom in held for atom in self._refers)

    def _lines(self, match: Match) -> set[tuple[tuple[int, int], ...]]:
        """The lines of what match found, for each place it stands at: a title is on one line, which \\maketitle prints."""
        return {self._named(path) for path in match.places}

    def _lengthen(self, laid: list[list[list[int]]], apart: list[int]) -> None:
        """Let each text laid on its own go on over the words beside it in print that stand beside it in the source too:
        one broken over two rows, and one that was laid where another word already is."""
        held = Counter(atom for runs in laid for atom in {atom for run in runs for atom in run})  # by how many words
        for step in (1, -1):
            numbers = range(len(laid)) if step > 0 else range(len(laid) - 1, -1, -1)
            left = ""  # what is still to come of the atom the word before is a part of
            for number in numbers:
                near = number - step
                if not 0 <= near < len(laid) or not apart[near] or apart[number]:
                    left = ""
                    continue
                runs, ends = runs_in(self._words[number].text), [run for run in laid[near] if run]
                mine = {atom for run in laid[number] for atom in run}
                if not runs or not ends or any(held[atom] == 1 for atom in mine):  # laid where no other word is
                    left = ""
                    continue
                at = set(ends[-1] if step > 0 else ends[0])
                found: list[list[int]] = []
                for run in runs[::step]:
                    at, left = self._next(run, at, left, step)
                    found.append(sorted(at))
                if all(found):
                    laid[number], apart[number] = found[::step], apart[near]
                    held.subtract(mine)
                    held.update({atom for run in found for atom in run})
                else:
                    left = ""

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
        """The last atom that a word may begin at and the first that it may end at, by where it is laid; None for one that is
        laid nowhere here. What stands before it is before the one, what stands after it after the other."""
        held = [run for run in runs if run]
        if not held or any(atom not in self._atoms for run in held for atom in run):
            return None
        return max(held[0]), min(held[-1])

    def _inside(self, word: PlacedWord, before: int | None, after: int | None) -> list[int]:
        """The places of word's window that it may have come from, from the atom `before` to `after`: those that print
        something in a list of the page that its row may be of and, for a number or a name no line holds, those of the
        commands that print one, which may be what prints the word beside it too. In a text the page does not give as the
        source has it (_weigh) any word is one no line holds, and may be of every place."""
        places = self._order.atoms.places
        first = word.window.first if before is None else max(word.window.first, places[before])
        last = word.window.last if after is None else min(word.window.last, places[after])
        if first > last:
            (first, last), before, after = (word.window.first, word.window.last), None, None
        runs = runs_in(word.text)
        looked_for = self._common.isdisjoint([*runs, *word.text])
        written = self._out_of_turn(word) if looked_for else []
        atoms, homes = self._order.atoms.between(first, last), self._order.atoms.homes
        lists = self._lists.get(word.line, set())
        if looked_for and runs and (written or not any(self._whole(run, self._atoms) for run in runs)):
            inner = range(
                atoms.start if before is None else max(atoms.start, before),
                atoms.stop if after is None else min(atoms.stop, after + 1),
            )
            unknown = [atom for atom in inner if not self._order.atoms.texts[atom]]
            unknown = [atom for atom in unknown if homes[atom] in lists] or unknown
            if unknown and self._is_legible:
                return sorted({*written, *(places[atom] for atom in unknown)})
        if written:
            return written
        of = dict[int, set[int]]()  # by place, the lists of what it prints
        for atom in atoms if lists else ():
            of.setdefault(places[atom], set()).add(homes[atom])
        every = [place for place in range(first, last + 1) if self._order.prints[place]] or [last]
        every = [place for place in every if place not in of or not lists.isdisjoint(of[place])] or every
        literal = self._order.literal
        return [place for place in every if not literal[place] or self._may_print(place, word.text)] or every

    def _may_print(self, place: int, text: str) -> bool:
        """Whether the line at place, which is printed as it is written, may print text: it holds each of its signs, but
        for a number that counts the lines."""
        order = self._order
        lines = order.source.files.get(order.tags[place], ())
        if text.isdigit() or not 0 < order.lines[place] <= len(lines):
            return True
        return {sign for sign in text if sign.isascii()} <= {*folded(lines[order.lines[place] - 1])}

    def _out_of_turn(self, word: PlacedWord, taken: Collection[int] = ()) -> list[int]:
        """The places of word's window where the source holds all of it, for a word that says something on its own: one the
        best way passed over was printed out of its turn. taken: atoms that other words are, which are printed once."""
        atoms = self._order.atoms.between(word.window.first, word.window.last)
        runs = runs_in(word.text)
        if sum(map(weight_of, runs)) <= LONE_WEIGHT_MAX:
            return []
        found = set(range(word.window.first, word.window.last + 1))
        for run in runs:
            found &= {
                self._order.atoms.places[atom]
                for atom, _ in (*self._whole(run, atoms), *self._parts(run, atoms))
                if atom not in taken
            }
        return sorted(found)


def _around(spans: Sequence[tuple[int, int] | None]) -> Iterator[tuple[int | None, int | None]]:
    """For each of the words that have those spans (Laying._span), the last atom that one above it may end at and the first
    that one below it may begin at, None where no word there has a span."""
    below: list[int | None] = [None]
    for span in reversed(spans[1:]):
        first = below[-1]
        below.append(first if span is None else span[0] if first is None else min(first, span[0]))
    above: int | None = None
    for span, first in zip(spans, reversed(below), strict=True):
        yield above, first
        if span is not None:
            above = span[1] if above is None else max(above, span[1])


def _is_syllable(text: str) -> bool:
    """Whether text is one Hangul syllable or Chinese letter, which a word is broken behind anywhere."""
    return len(text) == 1 and weight_of(text) >= LONE_WEIGHT_MAX


def is_number(text: str) -> bool:
    """Whether text is a number that TeX counts, as it is printed: 12, a letter, xii, and with the letters of an appendix
    or a supplement before it (D1, SI2) or that of a part behind it (3a)."""
    return text.isdigit() or len(text) == 1 or _ROMAN.issuperset(text) or _LETTERED.fullmatch(text) is not None


def _without_lone(
    weights: Sequence[float], chosen: Sequence[list[int]], homes: Sequence[int], most: float
) -> Iterator[list[int]]:
    """chosen, where each run is laid, without those that stand alone and weigh `most` or less (weights): a digit that is
    somewhere in the source, but not beside what the runs printed around it are laid on, is as likely a number that TeX
    counted. homes: the list of the page that each atom is of."""
    seen: Counter[int] = Counter()
    ranks: list[int] = []  # the number of each atom among those of its own list of the page (homes)
    for home in homes:
        ranks.append(seen[home])
        seen[home] += 1

    def follows(one: Iterable[int], other: Sequence[int]) -> bool:
        """Whether a number of other, which ascend, is at most LONE_REACH more than one of `one`."""
        return any((at := bisect_left(other, a)) < len(other) and other[at] - a <= LONE_REACH for a in one)

    def beside(one: Sequence[int], other: Sequence[int]) -> bool:
        """Whether an atom of other is at most LONE_REACH after one of `one`, in the code or in the list both are of."""
        if follows(one, other):
            return True
        by_home: dict[int, list[int]] = {}
        for atom in other:
            by_home.setdefault(homes[atom], []).append(ranks[atom])
        return any(follows((ranks[atom],), by_home.get(homes[atom], ())) for atom in one)

    group: list[int] = []  # the runs laid one beside another
    lone: set[int] = set()
    for number in [number for number, atoms in enumerate(chosen) if atoms] + [-1]:
        if number >= 0 and group and beside(chosen[group[-1]], chosen[number]):
            group.append(number)
            continue
        if sum(weights[each] for each in group) <= most:
            lone.update(group)
        group = [number]
    yield from ([] if number in lone else atoms for number, atoms in enumerate(chosen))
