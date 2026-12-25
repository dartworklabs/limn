"""Which atom of the source each word of a text is, by the order the words are printed in.

Within their windows (read_windows) the words of a paragraph stand in the source in the order they are printed in. The
best ways to lay them on it in that order tell their atoms, and a word that two of those lay on two atoms is told both.
docs/adr/0107-lines-by-reading-order.md.
"""

import re
from bisect import bisect_left
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass

from limn.platform.page_nodes import WordLines
from limn.platform.read_windows import Window
from limn.platform.tex_order import ReadingOrder

RUN_WEIGHT_MAX = (
    8.0  # a longer word says no more about its place than one of this many letters; a Hangul syllable is two
)
PART_WEIGHT = 0.6  # what a part of a word weighs beside the whole: one hyphenated over two rows, a joined macro
NEXT_BONUS = 1.0  # what a word right after the one before it in the source weighs more
AGAIN_COST = 0.5  # what a second long word on one word of the source weighs less
LONE_WEIGHT_MAX = 2.0  # what a run weighs at most that says nothing on its own: a digit, a letter, 12, of
LONE_REACH = 2  # the atoms such a run may be away from one its neighbour in print is laid on
APART_WEIGHT_MIN = 9.0  # what a text laid on its own weighs at least: two words that are not common ones
WHOLE_PAGE = 0  # the unit of a page most words of which stand by nodes that tell nothing (Bounds.of_page)
PART_ATOMS_MAX = 6000  # the words of the source that are looked through for a part of a printed one
_RUN = re.compile(r"[^\W_]+|[∑∏∂∇∞≤≥×±→∈≈≠∆]")
_PIECE = re.compile(r"[^\W\d_]+|\d+")
Pair = tuple[int, float]  # an atom, and what it weighs that a run is that atom
_Scored = tuple[int, float, float]  # an atom, the best that ends (or begins) there, and its own weight


@dataclass(slots=True)
class PlacedWord:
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
    window: Window
    furniture: bool = False


def runs_in(text: str) -> list[str]:
    """The runs of letters and digits of text, and its larger signs."""
    return [found[0] for found in _RUN.finditer(text)]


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


def choices(pairs: Sequence[Sequence[Pair]], size: int) -> list[list[int]]:
    """For each run, the atoms it is laid on in the best ways to lay all of them, none for one the best ways pass over."""
    forward = _best(pairs, size)
    backward = _best([[(size - 1 - atom, weight) for atom, weight in run] for run in reversed(pairs)], size)
    most = max((best for run in forward for _, best, _ in run), default=0.0)
    out: list[list[int]] = []
    for run, mirrored in zip(forward, reversed(backward), strict=True):
        rest = {size - 1 - atom: best for atom, best, _ in mirrored}
        out.append([atom for atom, best, weight in run if best + rest[atom] - weight > most - 1e-6])
    return out


def weight_of(run: str) -> float:
    """What it weighs that a run is where its text stands: its letters, a Hangul syllable or a Chinese letter for two."""
    return min(float(sum(2 if letter >= "\u1100" else 1 for letter in run)), RUN_WEIGHT_MAX)


class Laying:
    """Lays the words of one unit on the atoms of the source between their windows."""

    def __init__(self, order: ReadingOrder, words: Sequence[PlacedWord]) -> None:
        """words: those of one unit and one group, at least one, in the order they are printed in."""
        self._order: ReadingOrder = order
        self._words: Sequence[PlacedWord] = words
        first, last = min(word.window.first for word in words), max(word.window.last for word in words)
        self._atoms: range = order.atoms.between(first, last)
        began = bisect_left(order.stretch, order.stretch[last])
        self._read: range = order.atoms.between(began, last)  # all that was read by then

    def _whole(self, text: str, atoms: range) -> list[Pair]:
        """The atoms that are text."""
        hits = self._order.atoms.where.get(text, ())
        weight = weight_of(text)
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

    def _runs(self, word: PlacedWord, *, edge: bool) -> Iterator[list[Pair]]:
        """What each run of letters or digits of a word may be; one the source writes in pieces (x_i, 3kg) gives each. edge:
        the word begins or ends its row, so that it may be a part even where the source holds it whole."""
        atoms = self._order.atoms.between(word.window.first, word.window.last)
        for text in runs_in(word.text):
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
            chosen = iter(self._sure(pairs, choices(pairs, len(self._atoms))))
            laid = [[[atom + base for atom in next(chosen)] for _ in runs] for runs in texts]
            self._lay_apart(texts, laid, apart, once=False)
        if self._words[0].unit != WHOLE_PAGE:
            self._lay_apart(
                [[self._whole(run, self._read) for run in runs_in(word.text)] for word in self._words],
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
                yield WordLines(self._order.named(places), "called" if lent else "written")
            elif furniture:
                yield WordLines((), "page")
            else:
                yield WordLines(self._order.named(self._open(number, laid, apart)), "between")

    def _sure(self, pairs: Sequence[Sequence[Pair]], chosen: Sequence[list[int]]) -> Iterator[list[int]]:
        """chosen, where each run is laid, without those that say nothing on their own. Of words less than half of which the
        source holds, another program's or a class's, that is each that stands alone: a long word too is somewhere in a
        long text."""
        printed = sum(weight_of(run) for word in self._words for run in runs_in(word.text))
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
            for start, atoms in word_for_word([texts[number][at] for number, at in runs]):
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
                runs, ends = runs_in(self._words[number].text), [run for run in laid[near] if run]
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

    def _inside(self, word: PlacedWord, before: int | None, after: int | None) -> list[int]:
        """The places of word's window that it may have come from, after the atom `before` and before `after`."""
        places = self._order.atoms.places
        first = word.window.first if before is None else max(word.window.first, places[before])
        last = word.window.last if after is None else min(word.window.last, places[after])
        if first > last:
            (first, last), before, after = (word.window.first, word.window.last), None, None
        if written := self._out_of_turn(word):
            return written
        if (runs := runs_in(word.text)) and not any(self._whole(run, self._atoms) for run in runs):
            atoms, texts = self._order.atoms.between(first, last), self._order.atoms.texts
            inner = range(
                atoms.start if before is None else max(atoms.start, before + 1),
                atoms.stop if after is None else min(atoms.stop, after),
            )
            if unknown := [atom for atom in inner if not texts[atom]]:
                return sorted({places[atom] for atom in unknown})
        return [place for place in range(first, last + 1) if self._order.prints[place]] or [last]

    def _out_of_turn(self, word: PlacedWord) -> list[int]:
        """The places of word's window where the source holds all of it, for a word that says something on its own: one the
        best way passed over was printed out of its turn."""
        atoms = self._order.atoms.between(word.window.first, word.window.last)
        runs = runs_in(word.text)
        if sum(map(weight_of, runs)) <= LONE_WEIGHT_MAX:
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


def word_for_word(pairs: Sequence[Sequence[Pair]]) -> Iterator[tuple[int, list[list[int]]]]:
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
    yield from word_for_word(pairs[:first])
    yield first, [[atom - last + number for atom in found] for number in range(first, last + 1)]
    yield from ((last + 1 + number, atoms) for number, atoms in word_for_word(pairs[last + 1 :]))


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
