"""Which atom of the source each word of a text is, by the order the words are printed in.

Within their windows (read_windows) the words of a paragraph stand in the source in the order they are printed in. The
best ways to lay them on it in that order tell their atoms, and a word that two of those lay on two atoms is told both.
docs/adr/0107-lines-by-reading-order.md.
"""

import re
from bisect import bisect_left
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import TypeAlias

from limn.platform.page_nodes import WordLines
from limn.platform.read_windows import Window
from limn.platform.tex_order import ReadingOrder
from limn.platform.tex_reader import folded
from limn.platform.word_matches import (
    APART_WEIGHT_MIN,
    NEXT_BONUS,
    RUN_WEIGHT_MAX,
    Match,
    Pair,
    runs_in,
    weight_of,
    word_for_word,
)

PART_WEIGHT = 0.6  # what a part of a word weighs beside the whole: one hyphenated over two rows, a joined macro
JUMP_COST = 8.0  # what a way weighs less for each row at which it goes on with a text read before the one above
AGAIN_COST = 0.5  # what a second long word on one word of the source weighs less
# What a word weighs, whatever its length, that a command prints whose text no line holds, and one the source holds too: it
# is never laid there at the cost of a word that stands where it may have been read.
UNWRITTEN_WEIGHT, UNWRITTEN_WEIGHT_OF_HELD = 1.0, 0.5
UNWRITTEN_MAX = 200  # the commands that are looked through for one that prints a text of which the source holds no word
LONE_WEIGHT_MAX = 2.0  # what a run weighs at most that says nothing on its own: a digit, a letter, 12, of
LONE_REACH = 2  # the atoms such a run may be away from one its neighbour in print is laid on
SOLID_WEIGHT_MIN = 18.0  # what words laid right beside each other weigh at least that no text elsewhere is looked for
# What a text elsewhere weighs more at least than its words where they are laid on others that TeX kept: two pairs in a row.
APART_GAIN_MIN = 2.0
PLACES_MAX = 300  # the places of a word that are all looked at for such a text
WHOLE_PAGE = 0  # the unit of a page most words of which stand by nodes that tell nothing (Bounds.of_page)
PART_ATOMS_MAX = 6000  # the words of the source that are looked through for a part of a printed one
_PIECE = re.compile(r"[^\W\d_]+|\d+")
_HYPHENS = ("-", "\u00ad", "\u2010")
_Scored = tuple[int, float, float]  # an atom, the best that ends (or begins) there, and its own weight


@dataclass(slots=True)
class PlacedWord:
    """A word in the row of the record it is printed in (`row`): its number among the page's words, the list of text it is
    one word of (`unit`), how far down the page the row is (`baseline`), where the word stands in the record's order
    there, its window, whether it is part of the page itself, a head or a foot - then the window only ends where the page
    was put out - and the row of the unit it stands in when that begins with a box (`opens`): the space a paragraph
    begins with, or a note's number, so the row may begin another text than the one above it. 0 for any other row.
    `counts`: whether it is a number in the box its row begins with, that of a note or an item, which TeX counts: the
    same number in the text tells nothing of it."""

    index: int
    text: str
    unit: int
    row: int
    baseline: float
    order: tuple[int, float]
    window: Window
    furniture: bool = False
    opens: int = 0
    counts: bool = False


def _best(
    pairs: Sequence[Sequence[Pair]], size: int, near: Sequence[Mapping[int, Sequence[int]]], jumps: Collection[int]
) -> list[list[_Scored]]:
    """For each run and each of the atoms it may be, the weight of the best way to lay the runs down to this one on atoms
    in one order, this run on that atom. A run may be laid on the atom of the one before it: the parts of a word. near: for
    each run, by atom, the atoms of the run laid before it that this one goes right on. jumps: the numbers of the runs that
    may begin a text read before or after the one above, for JUMP_COST."""
    tree = [0.0] * (size + 1)  # a prefix maximum by atom
    out: list[list[_Scored]] = []
    row: dict[int, float] = {}
    most = above = 0.0  # the best way down to the run before, and to the one before the last that may begin a text
    for number, (run, beside) in enumerate(zip(pairs, near, strict=True)):
        scored: list[_Scored] = []
        if number in jumps:
            above = most
        for atom, weight in run:
            best, at = max(0.0, above - JUMP_COST), atom
            while at > 0:
                best = max(best, tree[at])
                at -= at & -at
            for other in beside.get(atom, ()):
                best = max(best, row[other] + NEXT_BONUS)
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
            most = max(most, *row.values())
        out.append(scored)
    return out


Beside: TypeAlias = Callable[[int, int], Iterable[int]]  # of a run's number and an atom, the atoms it may go right on


def choices(
    pairs: Sequence[Sequence[Pair]], size: int, beside: Beside, jumps: Collection[int] = ()
) -> tuple[list[list[int]], float]:
    """For each run, the atoms it is laid on in the best ways to lay all of them, none for one the best ways pass over; and
    what the best ways weigh. beside: which atoms, of any, the run of that number goes right on when it is laid on that
    atom; jumps: the runs that may begin a text of their own (_best)."""
    near: list[dict[int, list[int]]] = []
    back: list[dict[int, list[int]]] = [{} for _ in pairs]
    last, row = -1, set[int]()
    for number, run in enumerate(pairs):
        here = {atom: [other for other in beside(number, atom) if other in row] for atom, _ in run} if row else {}
        near.append(here)
        for atom, others in here.items():
            for other in others:
                back[last].setdefault(size - 1 - other, []).append(size - 1 - atom)
        if run:
            last, row = number, {atom for atom, _ in run}
    forward = _best(pairs, size, near, jumps)
    turned = [[(size - 1 - atom, weight) for atom, weight in run] for run in reversed(pairs)]
    backward = _best(turned, size, back[::-1], {len(pairs) - number for number in jumps})
    most = max((best for run in forward for _, best, _ in run), default=0.0)
    out: list[list[int]] = []
    for run, mirrored in zip(forward, reversed(backward), strict=True):
        rest = {size - 1 - atom: best for atom, best, _ in mirrored}
        out.append([atom for atom, best, weight in run if best + rest[atom] - weight > most - 1e-6])
    return out, most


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
        self.weight: float = 0.0  # what the best way to lay the words in their order weighs
        laid = self._in_order()
        # By word and run the atoms it is laid on; of a word that none but commands may print, those are apart.
        self._laid: list[list[list[int]]] = [
            [run if any(self._holds(at) for at in run) else [] for run in runs] for runs in laid
        ]
        self._unsure: set[int] = set()  # the words of a text that stands elsewhere in more places than one
        self._unwritten: list[list[int]] = [
            [] if any(kept) else [at for run in runs for at in run] for runs, kept in zip(laid, self._laid, strict=True)
        ]

    def _holds(self, atom: int) -> bool:
        """Whether the source holds the text of atom."""
        return bool(self._order.atoms.texts[atom])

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

    def _runs(self, word: PlacedWord, *, edge: bool) -> Iterator[tuple[str, list[Pair]]]:
        """The runs of letters or digits of a word, and what each may be; one the source writes in pieces (x_i, 3kg) gives
        each. edge: the word begins or ends its row, so that it may be a part even where the source holds it whole."""
        atoms = self._order.atoms.between(word.window.first, word.window.last)
        for text in runs_in(word.text):
            found = self._whole(text, atoms)
            for cut in ([piece[0] for piece in _PIECE.finditer(text)], list(text)):
                if not found and len(cut) > 1:
                    pieces = [self._whole(piece, atoms) for piece in cut]
                    if all(pieces):
                        yield from zip(cut[:-1], pieces[:-1], strict=True)
                        text, found = cut[-1], pieces[-1]
            yield text, sorted({*found, *self._parts(text, atoms)}) if edge or not found else found

    def _at_edges(self) -> Iterator[bool]:
        """For each word, whether it is the first or the last of its row."""
        rows = [None, *(word.row for word in self._words), None]
        yield from (not before == row == after for before, row, after in zip(rows, rows[1:], rows[2:], strict=False))

    def _in_order(self) -> list[list[list[int]]]:
        """The atoms that each run of each word is laid on in the best ways to lay all words in their order."""
        texts: list[str] = []
        pairs: list[list[Pair]] = []
        owner: list[int] = []  # the word of each run
        for number, (word, edge) in enumerate(zip(self._words, self._at_edges(), strict=True)):
            for text, found in self._runs(word, edge=edge):
                texts.append(text)
                pairs.append(found)
                owner.append(number)
                if word.counts:
                    pairs[-1] = [(atom, UNWRITTEN_WEIGHT) for atom, _ in found]
        broken = self._broken(texts, pairs, owner)
        self._let_commands_print(texts, pairs, owner)
        base = self._atoms.start
        atoms = self._order.atoms

        def beside(number: int, atom: int) -> Iterator[int]:
            """The atoms that a run laid on atom goes right on: none where it may begin another text."""
            word, above = self._words[owner[number]], self._words[owner[number - 1]]
            if above.counts or (word.opens and word.opens != above.opens):
                return
            yield from (other - base for other in atoms.before(atom + base))
            if not atoms.texts[atom + base] or (number, atom + base) in broken:
                yield atom

        shifted = [[(atom - base, weight) for atom, weight in run] for run in pairs]
        rows = [self._words[number].row for number in owner]
        jumps = {number for number in range(1, len(rows)) if rows[number] != rows[number - 1]}
        chosen, self.weight = choices(shifted, len(self._atoms), beside, jumps)
        sure = [[atom + base for atom in run] for run in self._sure(shifted, chosen)]
        out: list[list[list[int]]] = [[] for _ in self._words]
        for number, (text, run) in enumerate(zip(texts, sure, strict=True)):
            out[owner[number]].append([*run, *self._passed_over(number, owner, sure)] if text.isdigit() else run)
        return out

    def _passed_over(self, number: int, owner: Sequence[int], laid: Sequence[Sequence[int]]) -> set[int]:
        """The commands that print what no line holds between the atoms the run of that number is laid on and those of the
        run beside it in print, where those atoms are the edge of a group that may be printed elsewhere: a number is as
        likely what one of them prints, such as \\ref after a figure whose caption ends with the same number."""
        atoms, window = self._order.atoms, self._words[owner[number]].window
        held = atoms.between(window.first, window.last)
        out: set[int] = set()
        for near in laid[number + 1] if number + 1 < len(laid) else ():
            before = atoms.before(near)
            first = min((at for at in laid[number] if at in before), default=near)
            if min(before, default=near) < first:
                out.update(at for at in before if first < at and not atoms.texts[at])
        for near in laid[number - 1] if number else ():
            after = list(atoms.after(near))
            last = max((at for at in laid[number] if at in after), default=near)
            if max(after, default=near) > last:
                out.update(at for at in after if at < last and not atoms.texts[at])
        return {atom for atom in out if atom in held}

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

    def _let_commands_print(self, texts: Sequence[str], pairs: list[list[Pair]], owner: Sequence[int]) -> None:
        """Let each run be printed by a command whose text no line holds, too, where one stands beside what the runs before
        and after it may be: a number, a name, a word of another program's."""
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
        if not any(found):
            every = [atom for atom in atoms.where.get("", ()) if atom in self._atoms]
            found = [{*every} if len(every) <= UNWRITTEN_MAX and not run else set() for run in pairs]
        for number, (text, more) in enumerate(zip(texts, found, strict=True)):
            most = UNWRITTEN_WEIGHT if not pairs[number] or text.isdigit() else UNWRITTEN_WEIGHT_OF_HELD
            window = self._words[owner[number]].window
            held = atoms.between(window.first, window.last)
            extra = [(atom, min(weight_of(text), most)) for atom in more if atom in held]
            pairs[number] = sorted([*pairs[number], *extra])

    def lines(self) -> Iterator[WordLines]:
        """Where each word came from."""
        laid = self._laid
        apart = [0] * len(self._words)  # the number of the text a word is of that was laid on its own, 0 for none
        loose = list(self._loose(laid))
        texts = [
            [found for _, found in self._runs(word, edge=edge)]
            for word, edge in zip(self._words, self._at_edges(), strict=True)
        ]
        for first, last in loose:
            self._lay_apart(first, texts[first:last], laid, apart, once=False)
        # What TeX kept is found in what it had read by then; the entry of a list, in what the build before this one read,
        # and a text of a file that a macro reads again, in that file as it was read first.
        if self._words[0].unit != WHOLE_PAGE:
            for among in (self._read, range(len(self._order.atoms.texts))):
                for first, last in loose:
                    self._lay_apart(first, self._everywhere(first, last, among), laid, apart, once=True)
        self._lengthen(laid, apart)
        atoms = self._order.atoms
        for number, runs in enumerate(laid):
            held = [atom for run in runs for atom in run]
            if number in self._unsure or (held and self._words[number].counts):
                at = {self._order.atoms.written[atom] for atom in held}.union(
                    self._inside(self._words[number], None, None)
                )
                yield WordLines(self._order.named(sorted(at)), "between")
            elif held:
                at = self._named(held)
                lent = all(atoms.lent[atom] for atom in held)
                unsure = len(at) > 1 and not all(map(self._holds, held))  # as likely a command's as a text's
                yield WordLines(at, "between" if unsure else "called" if lent else "written")
            elif self._unwritten[number]:
                # by the command that may print it, or where the source holds it out of its turn
                written = self._order.atoms.written
                at = {written[atom] for atom in self._unwritten[number]}.union(self._out_of_turn(self._words[number]))
                yield WordLines(self._order.named(sorted(at)), "between")
            else:
                yield WordLines(self._order.named(self._open(number, laid, apart)), "between")

    def _named(self, atoms: Iterable[int]) -> tuple[tuple[int, int], ...]:
        """The input and the line that each of atoms is written on, each once."""
        written = self._order.atoms.written
        return self._order.named(sorted({written[atom] for atom in atoms}))

    def _sure(self, pairs: Sequence[Sequence[Pair]], chosen: Sequence[list[int]]) -> Iterator[list[int]]:
        """chosen, where each run is laid, without those that say nothing on their own. Of words less than half of which the
        source holds, another program's or a class's, that is each that stands alone: a long word too is somewhere in a
        long text."""
        printed = sum(weight_of(run) for word in self._words for run in runs_in(word.text))
        held = sum(max(weight for _, weight in run) for run, atoms in zip(pairs, chosen, strict=True) if atoms)
        return _without_lone(pairs, chosen, LONE_WEIGHT_MAX if 2 * held >= printed else RUN_WEIGHT_MAX)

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
                    more = {at for atom, _ in beside for at in near(atom) if atoms.texts[at] == runs[number]}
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
            if many and (any(map(any, laid[first:last])) or match.weight - NEXT_BONUS * match.size < APART_WEIGHT_MIN):
                continue
            gain = APART_GAIN_MIN if any(map(any, laid[first:last])) else 0.0
            if match.weight < self._value(laid[first:last]) + gain or self._is_known(first, last, laid, apart):
                continue
            name = max(apart) + 1
            for number in range(first, last):
                laid[number] = [[] for _ in texts[number - start]]
                apart[number] = name
                if many:
                    self._unsure.add(number)
            for (number, at), chosen in zip(here, zip(*match.places, strict=True), strict=True):
                laid[number][at] = sorted(set(chosen))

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

    def _lines(self, match: Match) -> set[tuple[tuple[int, int], ...]]:
        """The lines of what match found, for each place it stands at: a title is on one line, which \\maketitle prints."""
        return {self._named(path) for path in match.places}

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
        """The last atom that a word may begin at and the first that it may end at, by where it is laid; None for one that is
        laid nowhere here. What stands before it is before the one, what stands after it after the other."""
        held = [run for run in runs if run]
        if not held or any(atom not in self._atoms for run in held for atom in run):
            return None
        return max(held[0]), min(held[-1])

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
        every = [place for place in range(first, last + 1) if self._order.prints[place]] or [last]
        return [place for place in every if self._may_print(place, word.text)] or every

    def _may_print(self, place: int, text: str) -> bool:
        """Whether the line at place may print text: one that is printed as it is written holds each of its signs, but for
        a number that counts the lines."""
        order = self._order
        lines = order.source.files.get(order.tags[place], ()) if order.literal[place] else ()
        if text.isdigit() or not 0 < order.lines[place] <= len(lines):
            return True
        return {sign for sign in text if sign.isascii()} <= {*folded(lines[order.lines[place] - 1])}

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
