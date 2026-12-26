"""Finds a text whose script writes no spaces in the words of the source, whose clauses are one word each.

Japanese and Chinese are written without spaces, so a word of the source is what stands between two signs, and a line of
the file ends anywhere within a clause. A page parts the same letters elsewhere: a row ends in a clause, a justified row
is given letter by letter, and a word in another font stands apart. So neither is a part of the other, and what is
compared is the letters alone (docs/adr/0107-lines-by-reading-order.md).
"""

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from limn.platform.tex_reader import Atoms

SHARED_MIN = (
    2  # the letters at an end of a text that a word of the source begins or ends with, too few of which say nothing
)
WITHIN_MIN = 4  # and those of a text that stands within a longer word, at neither of its ends
# Kana and the letters that Chinese writing shares, which have no space between their words; no Hangul, which has one.
_UNSPACED = re.compile(
    "[\u2e80-\u2fdf\u3005-\u3007\u3040-\u30ff\u31f0-\u31ff\u3400-\u9fff\uf900-\ufaff\U00020000-\U0003ffff]"
)
_HANGUL = re.compile("[\u1100-\u11ff\u3130-\u318f\ua960-\ua97f\uac00-\ud7ff]")


def is_unspaced(text: str) -> bool:
    """Whether text holds a letter of a script that writes no spaces."""
    return _UNSPACED.search(text) is not None


def may_adjoin(above: str, here: str) -> bool:
    """Whether the source may write two texts, neither empty, as one word that a page prints one after the other: one of
    the letters that meet is of a script without spaces, and none is Hangul."""
    ends = above[-1] + here[0]
    return is_unspaced(ends) and _HANGUL.search(ends) is None


@dataclass(frozen=True, slots=True, order=True)
class Piece:
    """Letters of a text, from the number `start` up to `stop`, that are in the source's atom of that number. `whole`:
    whether they are all of it."""

    start: int
    stop: int
    atom: int
    whole: bool


def _shared(text: str, written: str) -> Iterator[tuple[int, int]]:
    """The letters of text, by their first number and the one behind the last, that are the word `written` or as much of it
    as text has: it stands in the text, the text stands in it, or the end of one is the beginning of the other."""
    if len(written) <= len(text):
        at = text.find(written)
        while at >= 0:
            yield at, at + len(written)
            at = text.find(written, at + 1)
    elif text in written:
        if len(text) >= WITHIN_MIN or written.startswith(text) or written.endswith(text):
            yield 0, len(text)
        return
    most = min(len(text), len(written)) - 1
    for size in range(most, SHARED_MIN - 1, -1):
        if text.startswith(written[-size:]):
            yield 0, size
            break
    for size in range(most, SHARED_MIN - 1, -1):
        if text.endswith(written[:size]):
            yield len(text) - size, len(text)
            break


def _beside(text: str, piece: Piece, atoms: Atoms) -> Iterator[Piece]:
    """The words that stand right beside a piece of text both there and in the source, however short: the last letter of a
    line of the file. None beyond a command, which may print that letter too."""
    rest, above = text[piece.stop :], text[: piece.start]
    below = atoms.texts[piece.atom + 1] if rest and piece.atom + 1 < len(atoms.texts) else ""
    if below and (rest.startswith(below) or below.startswith(rest)):
        stop = min(piece.stop + len(below), len(text))
        yield Piece(piece.stop, stop, piece.atom + 1, len(below) <= len(rest))
    before = atoms.texts[piece.atom - 1] if above and piece.atom else ""
    if before and (above.endswith(before) or before.endswith(above)):
        yield Piece(max(piece.start - len(before), 0), piece.start, piece.atom - 1, len(before) <= len(above))


def pieces(text: str, atoms: Atoms, among: range) -> list[Piece]:
    """What of text, printed without a sign in it, each of the atoms `among` may be, in the order of the text."""
    pairs = {text[at : at + 2] for at in range(len(text) - 1)}
    waiting = [
        Piece(start, stop, atom, stop - start == len(atoms.texts[atom]))
        for atom in atoms.holding(filter(is_unspaced, pairs), among)
        for start, stop in _shared(text, atoms.texts[atom])
    ]
    found = {*waiting}
    while waiting:
        more = {piece for piece in _beside(text, waiting.pop(), atoms) if piece.atom in among} - found
        found |= more
        waiting += more
    return sorted(found)


def cuts(found: Iterable[Piece], atoms: Atoms) -> set[int]:
    """The numbers of the letters of a text (pieces) before which one word of the source ends and the next one begins."""
    ending: dict[int, set[int]] = {}
    beginning: dict[int, set[int]] = {}
    for piece in found:
        ending.setdefault(piece.stop, set()).add(piece.atom)
        beginning.setdefault(piece.start, set()).add(piece.atom)
    return {
        at
        for at, above in ending.items()
        if any(not above.isdisjoint(atoms.before(atom)) for atom in beginning.get(at, ()))
    }
