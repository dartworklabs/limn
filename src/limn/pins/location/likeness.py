"""How alike two versions of a line are: the share of words they hold in common, the pieces that tell whose rewording a
new line is (Likeness), and the part of a replaced stretch that keeps a range's text (text_kept)."""

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence, Set
from dataclasses import dataclass
from typing import final

from limn.pins.location.words_rules import CUT_LEAST, CUT_WORDS
from limn.platform.script_words import is_unspaced, script_pieces, script_words, words_say
from limn.platform.tex_code import OPTION

#
# While the server runs, the lines a file had when its pins were last matched are kept in memory (SyncedCopies). A line
# diff against that copy follows a range through any edit that keeps one of its own lines - an answer the diff vouches
# for. A repeated anchor line cannot fool it: each line is paired with its own old self (ADR-0064 D1, D2).

# How alike an edited line must stay to its old self: the share of words the two hold in common, of those either holds.
SIMILAR_WORDS = 0.5
# An old line needs this many words before its likeness says anything.
SIMILAR_MIN_WORDS = 3
# How a line starts that a source keeps as a comment: LaTeX, Typst, and a Python script or a Markdown heading.
COMMENT_STARTS = ("%", "//", "#")
# What a run of pieces that one replaced line holds says of that line; one that n lines hold says an nth of it (Likeness).
# A whole number that divides by every n up to 16, so that two lines that share as much are exactly as near.
RUN_WEIGHT = 720_720
_OPTION_RE = re.compile(OPTION)
_COMMAND_RE = re.compile(r"\\[A-Za-z@]+")
# Stands before the first piece of a line: the word a row starts with names it, and says less further on.
_LINE_START = "^"


def starts_comment(line: str) -> bool:
    """Whether line starts as a comment does in one of the sources a pin can be on (COMMENT_STARTS)."""
    return line.lstrip().startswith(COMMENT_STARTS)


@dataclass(frozen=True)
class _Said:
    """What a line says (Likeness): pieces, its start and every word and number, where a script has no spaces each two
    neighbouring letters; and runs, what it is told by - its words and its runs of two and three neighbouring pieces."""

    pieces: Set[str]
    runs: Set[tuple[str, ...]]


@final
class Likeness:
    """How near the lines a save brought are to the lines it replaced.

    A line is read as its words and numbers in order (script_pieces, short words and command names too), behind a mark for its start. Two lines are as near as what both
    say weighs: each word, and each two and three neighbouring pieces, weighing the less the more of the previous lines
    say it. What all rows of a table say tells none of them from another; the name one of them starts with does. A
    number says something only beside a word or the line's start, and nothing when the save drew its kind (_kinds) anew:
    the replaced lines hold a number of that kind that the new ones do not, and the new ones one that the replaced do
    not. So are the values of a table run again, of which some fall on a neighbour's old ones, and not the numbers that
    name its rows."""

    def __init__(self, prev: Sequence[str], replaced: Set[int], new: Mapping[int, str]) -> None:
        """The previous lines, which of them the save replaced, and the lines it brought by their place (0-based)."""
        rows = [script_pieces(line) for line in prev]
        self._new = {j: script_pieces(line) for j, line in new.items()}
        self._read_new: dict[int, _Said] = {}
        before, after = _numbers(rows[k] for k in replaced), _numbers(self._new.values())
        kinds = before.keys() & after.keys()
        self._anew = {kind for kind in kinds if before[kind] - after[kind] and after[kind] - before[kind]}
        self._old = {k: self._read(rows[k]) for k in replaced}
        self._sayers: dict[tuple[str, ...], list[int]] = {}
        for k, said in self._old.items():
            for run in said.runs:
                self._sayers.setdefault(run, []).append(k)
        count = {run: len(sayers) for run, sayers in self._sayers.items()}
        for k, row in enumerate(rows):
            if k not in replaced:
                for run in self._read(row).runs & count.keys():
                    count[run] += 1
        self._weight = {run: RUN_WEIGHT // n for run, n in count.items()}

    def _read(self, row: Sequence[str]) -> _Said:
        """What a line of these pieces says. A number drawn anew parts what stands on its two sides."""
        parts = [[_LINE_START]]
        for piece, kind in _kinds(row):
            if kind in self._anew:
                parts.append([])
            else:
                parts[-1].append(piece)
        pieces = {_LINE_START, *row}
        words = {piece for piece in pieces if not piece[0].isdigit()}
        runs: set[tuple[str, ...]] = set()
        for part in parts:
            runs.update(zip(part, part[1:], strict=False))
            runs.update(zip(part, part[1:], part[2:], strict=False))
        runs = {run for run in runs if not words.isdisjoint(run)}
        runs.update((word,) for word in words - {_LINE_START})
        return _Said(_paired(row), runs)

    def _said(self, j: int) -> _Said:
        """What new line j says, read when first asked."""
        if j not in self._read_new:
            self._read_new[j] = self._read(self._new[j])
        return self._read_new[j]

    def steps(self, j: int) -> int:
        """How many steps near(j) takes: for each thing new line j says, the replaced lines that say it."""
        return sum(len(self._sayers.get(run, ())) for run in self._said(j).runs)

    def near(self, j: int) -> dict[int, int]:
        """How near new line j each replaced line is that says something it does."""
        near: dict[int, int] = {}
        for run in self._said(j).runs & self._sayers.keys():
            weight = self._weight[run]
            for k in self._sayers[run]:
                near[k] = near.get(k, 0) + weight
        return near

    def half(self, k: int, j: int) -> bool:
        """Whether replaced line k and new line j share SIMILAR_WORDS of the pieces they hold. A number that only one of
        them holds is not counted: a value that was measured again makes no other line of a short row."""
        old, new = self._old[k].pieces, self._said(j).pieces
        both = words_say(old & new)
        words_apart = words_say(piece for piece in old ^ new if not piece[0].isdigit())
        return both >= SIMILAR_WORDS * (both + words_apart)

    def keeps(self, mine: int, k: int, j: int) -> bool:
        """Whether new line j still says SIMILAR_WORDS, by weight, of what line mine says and line k does not."""
        own = {run: self._weight[run] for run in self._old[mine].runs - self._old[k].runs}
        kept = [weight for run, weight in own.items() if run in self._said(j).runs]
        return bool(kept) and sum(kept) >= SIMILAR_WORDS * sum(own.values())


def _paired(row: Sequence[str]) -> set[str]:
    """The pieces of a line with the mark for its start, and for the letters of a script without spaces each two that
    stand beside each other: two sentences of one alphabet hold much the same letters."""
    pieces = {_LINE_START}
    for before, piece, after in zip((_LINE_START, *row), row, (*row[1:], _LINE_START), strict=False):
        if not is_unspaced(piece):
            pieces.add(piece)
        elif is_unspaced(after):
            pieces.add(piece + after)
        elif not is_unspaced(before):
            pieces.add(piece)
    return pieces


def _kinds(row: Sequence[str]) -> Iterator[tuple[str, tuple[str, int] | None]]:
    """Each piece of a line with the kind of number it is, None for a word. A kind is the word last before the number, or
    the mark for the line's start, and how many numbers have come since: the numbers that name the rows of a table stand
    behind the word they all start with, and are not drawn anew by a year changed in a sentence elsewhere."""
    word, since = _LINE_START, 0
    for piece in row:
        if piece[0].isdigit():
            since += 1
            yield piece, (word, since)
        else:
            word, since = piece, 0
            yield piece, None


def _numbers(rows: Iterable[Sequence[str]]) -> dict[tuple[str, int], set[str]]:
    """The numbers of the lines by their kind (_kinds)."""
    numbers: dict[tuple[str, int], set[str]] = {}
    for row in rows:
        for piece, kind in _kinds(row):
            if kind is not None:
                numbers.setdefault(kind, set()).add(piece)
    return numbers


def text_kept(old: Sequence[str], new: Sequence[str]) -> tuple[int, int] | None:
    """The first and last of the new lines (0-based) that hold the old lines' text between them, or None when words do
    not tell.

    One line is the old text reworded: the one that shares the most words with it. A further line holds some of that text
    too when most of what it says beyond the lines already taken is the old text's: the rest of a paragraph that was
    split says what the first part left out, while a sentence of the same kind that arrived beside it repeats what the
    reworded one says and adds words of its own. The lines taken keep mostly the old text's words between them, as one
    reworded line must (is_similar). Two lines equally like the old text, neither with more of it than the other, may
    each be it reworded. A comment is no text of the range - the old wording is often left as one above the new -
    unless the range held one."""
    said = set[str]().union(*map(words_of_line, old))
    held_comment = any(line.lstrip().startswith(COMMENT_STARTS) for line in old)
    words = {
        j: found
        for j, line in enumerate(new)
        if (found := words_of_line(line)) and (held_comment or not line.lstrip().startswith(COMMENT_STARTS))
    }
    if not words:
        return None
    alike = {j: words_say(found & said) / words_say(found | said) for j, found in words.items()}
    best, *others = sorted(words, key=lambda j: (-alike[j], j))
    held, taken = set(words[best]), [best]
    for j in others:
        beyond = words[j] - held
        if 2 * words_say(beyond & said) > words_say(beyond):
            taken.append(j)
            held |= words[j]
    if not _alike(said, held):
        return None
    if any(alike[j] == alike[best] and j not in taken for j in others):
        return None
    return min(taken), max(taken)


def words_of_line(line: str) -> set[str]:
    """The words of a line (script_words) outside command names and [...] options."""
    return script_words(_COMMAND_RE.sub(" ", _OPTION_RE.sub(" ", line)))


def is_similar(old: str, new: str) -> bool:
    """Whether new keeps mostly old's words (_alike). By words, not characters: two image paths that differ in a name
    and a number are alike character by character, and a figure replaced in place would be followed."""
    return _alike(words_of_line(old), words_of_line(new))


def _alike(old: Set[str], new: Set[str]) -> bool:
    """Whether the words new are the words old reworded, for an old line of SIMILAR_MIN_WORDS words or more, each word
    counted by what it says (words_say): at least SIMILAR_WORDS of the words either holds are in both; or, when one of
    the two is much shorter, CUT_WORDS of the shorter one's words are in the longer and it is at least CUT_LEAST of its
    size - a paragraph asked to be shorter says a third of what it said, in its own words, while another paragraph of the
    document has words of its own."""
    if len(old) < SIMILAR_MIN_WORDS:
        return False
    both, (short, long) = words_say(old & new), sorted((words_say(old), words_say(new)))
    cut = len(new) >= SIMILAR_MIN_WORDS and short >= CUT_LEAST * long and both >= CUT_WORDS * short
    return cut or both >= SIMILAR_WORDS * words_say(old | new)
