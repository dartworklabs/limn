"""Finds a text that TeX kept and printed elsewhere, word for word, in what the manuscript holds.

A title, an author's name, a heading at the top of a page, a note among the references: no node around such words tells
where they were read, so their text does (docs/adr/0107-lines-by-reading-order.md).
"""

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from limn.platform.tex_reader import Atoms
from limn.platform.unspaced_words import is_unspaced

RUN_WEIGHT_MAX = (
    8.0  # a longer word says no more about its place than one of this many letters; a Hangul syllable is two
)
CLAUSE_WEIGHT_MAX = (
    12.0  # and a clause of a script that sets no space between its words, no more than one of six letters
)
NEXT_BONUS = 1.0  # what a word right after the one before it in the source weighs more
APART_WEIGHT_MIN = 9.0  # what a text found on its own weighs at least: two words that are not common ones
PIECE_WEIGHT_MIN = 4.0  # and one that is the whole of a text the manuscript keeps: one word
Pair = tuple[int, float]  # an atom, and what it weighs that a run is that atom
_RUN = re.compile(r"[^\W_]+|[∑∏∂∇∞≤≥×±→∈≈≠∆]")


def runs_in(text: str) -> list[str]:
    """The runs of letters and digits of text, and its larger signs."""
    return [found[0] for found in _RUN.finditer(text)]


def weight_of(run: str) -> float:
    """What it weighs that a run is where its text stands: its letters, a Hangul syllable or a Chinese letter for two."""
    return min(_letters_of(run), RUN_WEIGHT_MAX)


def weight_alone(run: str) -> float:
    """The same where nothing but the text says where it stands. A clause of a script that sets no space between its words
    says as much there as several of them, so it may weigh more than one word."""
    return min(_letters_of(run), CLAUSE_WEIGHT_MAX if is_unspaced(run) else RUN_WEIGHT_MAX)


def _letters_of(run: str) -> float:
    """How many letters a run has, a Hangul syllable or a Chinese letter for two."""
    return float(sum(2 if letter >= "\u1100" else 1 for letter in run))


@dataclass(frozen=True, slots=True)
class Match:
    """Runs that stand one after the other in the source: the number of the first of them, for each place they stand at
    the atom of each run, and what they weigh."""

    start: int
    places: tuple[tuple[int, ...], ...]
    weight: float

    @property
    def size(self) -> int:
        """How many runs it holds."""
        return len(self.places[0])


# By atom what it and the runs before weigh, how many they are, and the atom of the one before it, -1 for none.
_Row = dict[int, tuple[float, int, int]]


def _row(run: Sequence[Pair], above: _Row, atoms: Atoms) -> _Row:
    """The runs that end with this one word for word, by the atom it is. above: the same of the run before it."""
    here: _Row = {}
    for atom, weight in run:
        near = max(
            (other for other in atoms.before(atom) if other in above), key=lambda each: above[each][:2], default=-1
        )
        total, size = above[near][:2] if near >= 0 else (-NEXT_BONUS, 0)
        here[atom] = total + weight + NEXT_BONUS, size + 1, near
    return here


def _paths(size: int, most: float, rows: Sequence[_Row], last: int) -> tuple[tuple[int, ...], ...]:
    """The atoms of the runs up to the number `last`, so many of them, that weigh `most`: each place they stand at."""
    out: list[tuple[int, ...]] = []
    for end, (total, each, _) in rows[last].items():
        if each != size or total <= most - 1e-6:
            continue
        path = [end]
        while (near := rows[last - len(path) + 1][path[-1]][2]) >= 0:
            path.append(near)
        out.append(tuple(reversed(path)))
    return tuple(out)


@dataclass(slots=True)
class _Stretches:
    """The runs of `pairs` as they stand word for word in the source, run by run: `rows`, and the heaviest match that ends
    with each (`tops`): how many runs it holds and what it weighs, 0 for none that may be told."""

    pairs: Sequence[Sequence[Pair]]
    atoms: Atoms
    least: float
    rows: list[_Row]
    tops: list[tuple[float, int]]

    def read(self, first: int, end: int) -> None:
        """Take the runs from the number first up to `end` as if none were before them, as far as that changes a row."""
        above: _Row = {}
        for number in range(first, end):
            here = _row(self.pairs[number], above, self.atoms)
            if number == len(self.rows):
                self.rows.append(here)
                self.tops.append((0.0, 0))
            elif here == self.rows[number]:
                return
            self.rows[number] = above = here
            self.tops[number] = self._top(number)

    def _top(self, number: int) -> tuple[float, int]:
        """The heaviest match that ends with the run of that number."""
        heaviest: dict[int, float] = {}
        for total, size, _ in self.rows[number].values():
            heaviest[size] = max(total, heaviest.get(size, 0.0))
        for most, size in sorted(((round(most, 6), size) for size, most in heaviest.items()), reverse=True):
            if self._is_telling(size, most) or (most >= PIECE_WEIGHT_MIN and self.places(number, size, most)):
                return most, size
        return 0.0, 0

    def places(self, last: int, size: int, most: float) -> tuple[tuple[int, ...], ...]:
        """Where the match stands that ends with the run `last`: a light one only where it is a text of its own."""
        found = _paths(size, most, self.rows, last)
        if self._is_telling(size, most):
            return found
        return tuple(each for each in found if self.atoms.is_piece(each[0], each[-1]))

    def _is_telling(self, size: int, most: float) -> bool:
        """Whether a match of that size and weight is told wherever it stands: two runs, or a clause of several words."""
        return most >= self.least and (size > 1 or most > RUN_WEIGHT_MAX)


def word_for_word(pairs: Sequence[Sequence[Pair]], atoms: Atoms, *, least: float = APART_WEIGHT_MIN) -> Iterator[Match]:
    """The stretches of runs that stand word for word in the source, in their order: the heaviest, and then the heaviest on
    both sides of it, and so on; each of two runs, or one clause of several words, and `least` at least, or the whole of a text of its own
    (Atoms.pieces) that weighs PIECE_WEIGHT_MIN. pairs: for each run the atoms it may be."""
    stretches = _Stretches(pairs, atoms, least, [], [])
    left: list[tuple[int, int] | Match] = [(0, len(pairs))]  # what is still to be told, the last of it first
    while left:
        match left.pop():
            case Match() as found:
                yield found
            case first, end:
                stretches.read(first, end)
                most = max((most for most, _ in stretches.tops[first:end]), default=0.0)
                if not most:
                    continue
                last = next(at for at in range(first, end) if stretches.tops[at][0] == most)
                size = stretches.tops[last][1]
                begin = last - size + 1
                left += [(last + 1, end), Match(begin, stretches.places(last, size, most), most), (first, begin)]
