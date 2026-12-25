"""Finds a text that TeX kept and printed elsewhere, word for word, in what the manuscript holds.

A title, an author's name, a heading at the top of a page, a note among the references: no node around such words tells
where they were read, so their text does (docs/adr/0107-lines-by-reading-order.md).
"""

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from limn.platform.tex_reader import Atoms

RUN_WEIGHT_MAX = (
    8.0  # a longer word says no more about its place than one of this many letters; a Hangul syllable is two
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
    return min(float(sum(2 if letter >= "\u1100" else 1 for letter in run)), RUN_WEIGHT_MAX)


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


def _paths(
    ends: Sequence[int], rows: Sequence[dict[int, tuple[float, int, int]]], last: int
) -> tuple[tuple[int, ...], ...]:
    """The atoms of the runs up to the number `last` whose last is one of ends."""
    out: list[tuple[int, ...]] = []
    for end in ends:
        path = [end]
        while (near := rows[last - len(path) + 1][path[-1]][2]) >= 0:
            path.append(near)
        out.append(tuple(reversed(path)))
    return tuple(out)


def word_for_word(
    pairs: Sequence[Sequence[Pair]], atoms: Atoms, start: int = 0, least: float = APART_WEIGHT_MIN
) -> Iterator[Match]:
    """The stretches of runs that stand word for word in the source, the heaviest first and then those on both sides of it:
    each of two runs or more and `least` at least, or the whole of a text of its own (Atoms.pieces) that weighs
    PIECE_WEIGHT_MIN. pairs: for each run the atoms it may be; start: what the numbers of the runs begin at."""
    best = Match(0, ((),), 0.0)
    rows: list[dict[int, tuple[float, int, int]]] = []  # by atom what it and the runs before weigh, how many, the last
    for number, run in enumerate(pairs):
        above = rows[-1] if rows else {}
        here: dict[int, tuple[float, int, int]] = {}
        for atom, weight in run:
            near = max(
                (other for other in atoms.before(atom) if other in above), key=lambda each: above[each][:2], default=-1
            )
            total, size = above[near][:2] if near >= 0 else (-NEXT_BONUS, 0)
            here[atom] = total + weight + NEXT_BONUS, size + 1, near
        rows.append(here)
        for size, most in {(size, max(t for t, s, _ in here.values() if s == size)) for _, size, _ in here.values()}:
            if most <= best.weight + 1e-6:
                continue
            ends = [atom for atom, (total, each, _) in here.items() if each == size and total > most - 1e-6]
            places = _paths(ends, rows, number)
            if size < 2 or most < least:
                places = tuple(each for each in places if atoms.is_piece(each[0], each[-1]))
                if not places or most < PIECE_WEIGHT_MIN:
                    continue
            best = Match(number - size + 1, places, most)
    if not best.weight:
        return
    last = best.start + best.size
    yield from word_for_word(pairs[: best.start], atoms, start, least)
    yield Match(best.start + start, best.places, best.weight)
    yield from word_for_word(pairs[last:], atoms, start + last, least)
