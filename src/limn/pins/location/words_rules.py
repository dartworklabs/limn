"""Where the words of a range of lines are after an edit that the line diff cannot follow (docs/adr/0110-follow-by-sure-words.md).

A line diff knows a line only whole. An edit that touches every line of a pin, or both lines beside it, leaves it nothing
to go by, though the text is still there. Here the stretch between two lines that are certainly the same in both
versions is read as words, and a word counts only when it is sure: every longest common subsequence of the two word
sequences puts it at the same place (sure_words). Words that a neighbour repeats, a block that was copied, two rows that
differ in one cell have several such subsequences and are sure of nothing, so they never carry a pin.

Pure: lines in, line numbers out.
"""

import re
from collections import Counter
from collections.abc import Iterable, Sequence, Set
from dataclasses import dataclass
from functools import cached_property
from typing import NewType, final

from limn.platform.tex_code import OPTION
from limn.platform.text import SourceLine

LineText = NewType("LineText", str)  # one line of a file, without its line end
WordText = NewType("WordText", str)  # one word, sign or command as a line writes it
WordPlace = NewType("WordPlace", int)  # where a word stands in a sequence of them, from 0
Comparisons = NewType("Comparisons", int)  # what a search costs, in pairs of equal words looked at

# The most one stretch may cost: about a tenth of a second.
SURE_CELLS = Comparisons(400_000)
# So many pairs of words of which nothing but their number is known cost as much, in time and memory, as one equal pair.
UNEQUAL = 50
# How much of what a range says must be sure, of what it and its answer say together (SureStretch._reworded).
KEPT = 0.5
# A text cut short or written out at length is its old self too: the shorter of the two keeps this share of its words in the
# longer, and is no less than CUT_LEAST of its size (likeness.py compares lines by the same two numbers).
CUT_WORDS = 0.75
CUT_LEAST = 0.2
# The words a text needs before a share of them says anything; a text of fewer words must keep nearly all it says.
ENOUGH = 3.0
FEW_KEPT = 2 / 3
# A line beside the answer that holds this share of what a lost end line said may be that line.
ECHO = 0.25
# How many lines away from a line that says nothing (\end{proof}) a line may stand that vouches for it.
REACH = 2

_HAN = "\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff"
_TOKEN_RE = re.compile(rf"\\[A-Za-z@]+|\\.|\d+(?:\.\d+)?|[{_HAN}]|[^\W\d_{_HAN}]+|[^\w\s]|_")
_HANGUL_RE = re.compile(r"[가-힣]{2,}")
_HAN_RE = re.compile(f"[{_HAN}]")
# What a line is built with and does not say: an environment's ends, options, the names of files and labels, HTML's tags.
_BUILT_RE = re.compile(
    r"\\(?:begin|end)\s*\{[^{}]*\}|\\(?:includegraphics|input|include|label|bibliography)\*?\s*"
    rf"(?:{OPTION})?\s*\{{[^{{}}]*\}}|(?<=[\w}}*]){OPTION}|<[A-Za-z]+ [^<>=]*=[^<>]*>"
)
_BUILDERS = frozenset(
    [
        r"\part",
        r"\chapter",
        r"\section",
        r"\subsection",
        r"\subsubsection",
        r"\paragraph",
        r"\subparagraph",
        r"\item",
        r"\caption",
        r"\centering",
        r"\hline",
        r"\cline",
        r"\toprule",
        r"\midrule",
        r"\bottomrule",
        r"\small",
        r"\footnotesize",
        r"\noindent",
        r"\newline",
        r"\par",
        r"\\",
    ]
)

_NO_SPAN = (0, 0)  # after the last part a line is built with


def sure_words(old: Sequence[WordText], new: Sequence[WordText]) -> list[WordPlace | None]:
    """For each word of old the place in new where every longest common subsequence of the two puts it, or None: some of
    them leave it out, or put it elsewhere.

    A longest one has L pairs of equal words, and the pair (i, j) can be in one only when what is common before both and
    after both makes up the other L - 1. Then it can stand at one rank alone, the number of common words before it, and
    each longest one has exactly one pair at each rank. So a word is sure when its pair is the only one at its rank, and
    looking at each pair of equal words once tells it (equal_pairs)."""
    size = len(new)
    ahead, behind = _common(old, new), _common(old[::-1], new[::-1])
    most = ahead[-1].bit_count()
    places: dict[WordText, list[int]] = {}
    for j, word in enumerate(new):
        places.setdefault(word, []).append(j)
    alone: dict[int, tuple[int, int] | None] = {}  # the pair at each rank, None for several
    for i, word in enumerate(old):
        before, after = ahead[i], behind[len(old) - i - 1]
        for j in places.get(word, ()):
            rank = (before & ((1 << j) - 1)).bit_count()
            if rank + 1 + (after & ((1 << (size - j - 1)) - 1)).bit_count() == most:
                alone[rank] = None if rank in alone else (i, j)
    sure: list[WordPlace | None] = [None] * len(old)
    for pair in alone.values():
        if pair is not None:
            sure[pair[0]] = WordPlace(pair[1])
    return sure


def equal_pairs(old: Sequence[WordText], new: Sequence[WordText]) -> Comparisons:
    """How many pairs of equal words sure_words looks at: a word that stands a times in one and b in the other has a * b."""
    there = Counter(new)
    return Comparisons(sum(times * there[word] for word, times in Counter(old).items()))


def _common(old: Sequence[WordText], new: Sequence[WordText]) -> list[int]:
    """For each i the lengths of the longest common subsequences of old[:i] and new[:j], for every j at once: a number
    whose lowest j bits hold as many ones as that length (the bit-vector algorithm of Hyyrö, 2004)."""
    full = (1 << len(new)) - 1
    spots: dict[WordText, int] = {}
    for j, word in enumerate(new):
        spots[word] = spots.get(word, 0) | 1 << j
    rest = full
    rows = [0]
    for word in old:
        met = rest & spots.get(word, 0)
        rest = ((rest + met) | (rest - met)) & full
        rows.append(full ^ rest)
    return rows


@dataclass(frozen=True, slots=True)
class _Word:
    """One word or mark of a line: its text (a word that has a weight in lower case, a word that is no
    text behind a mark, so that a label is not the title it repeats), the 0-based line it stands on, how much it says by itself (weight; a word of
    a letter or two and a command's name say nothing by themselves), and whether it is text at all and not what the line
    is built with (said)."""

    text: WordText
    line: int
    weight: float
    said: bool


def _words_of(line: LineText, number: int) -> list[_Word]:
    """The words and marks of line, which stands at number."""
    built = (m.span() for m in _BUILT_RE.finditer(line))  # one after another, as the words are
    start, stop = next(built, _NO_SPAN)
    words: list[_Word] = []
    for m in _TOKEN_RE.finditer(line):
        while start != stop and stop <= m.start():
            start, stop = next(built, _NO_SPAN)
        text = m.group()
        said = (
            (text[-1].isalnum() or text[0] == "\\" and len(text) > 2)
            and text not in _BUILDERS
            and not start <= m.start() < stop
        )
        weight = 0.0
        if said and _HAN_RE.match(text):
            weight = 0.5
        elif said and (_HANGUL_RE.match(text) or "." in text or (text.isalpha() and len(text) >= 4)):
            weight = 1.0
        text = text.lower() if weight else text if said or not text[-1].isalnum() else "=" + text
        words.append(_Word(WordText(text), number, weight, said))
    return words


@final
class SureStretch:
    """The lines of two versions of a file between the same two certain lines, or the ends of the file, compared word by
    word. Lines are counted from 0 from the first line of the stretch in either version."""

    def __init__(self, old: Sequence[LineText], new: Sequence[LineText]) -> None:
        """The stretch's lines in the version before and in the one after."""
        self._sizes = len(old), len(new)
        self._old = [word for n, line in enumerate(old) for word in _words_of(line, n)]
        self._new = [word for n, line in enumerate(new) for word in _words_of(line, n)]

    @property
    def cells(self) -> Comparisons:
        """What carried() costs the first time."""
        old, new = [word.text for word in self._old], [word.text for word in self._new]
        return Comparisons(equal_pairs(old, new) + len(old) * len(new) // UNEQUAL)

    @cached_property
    def _to(self) -> list[WordPlace | None]:
        """For each word before, the word after that it is sure to be (sure_words)."""
        return sure_words([word.text for word in self._old], [word.text for word in self._new])

    @cached_property
    def _from(self) -> dict[int, int]:
        """The same read the other way: for each word after that is sure, the word before."""
        return {j: i for i, j in enumerate(self._to) if j is not None}

    @cached_property
    def _before(self) -> dict[int, list[int]]:
        """The words before by the line they stand on; a blank line has none."""
        return _by_line(self._old)

    @cached_property
    def _after(self) -> dict[int, list[int]]:
        """The words after by the line they stand on."""
        return _by_line(self._new)

    @cached_property
    def _holders(self) -> dict[WordText, int]:
        """On how many lines each word stands, in the version that has more of them."""
        counts: dict[WordText, int] = {}
        for words in (self._old, self._new):
            for text, n in Counter(text for text, _ in {(word.text, word.line) for word in words}).items():
                counts[text] = max(n, counts.get(text, 0))
        return counts

    def carried(self, first: SourceLine, last: SourceLine) -> tuple[SourceLine, SourceLine] | None:
        """Where the lines first..last of the version before are in the one after, or None when their words do not tell.

        The lines after that hold mostly this range's sure words are its lines, and its two ends are found from them
        (_end). The words kept must be most of what the two texts say (_reworded). What few words tell needs a line
        beside the range that vouches for it, on both sides when other lines hold those words too."""
        mine = [i for line in range(first, last + 1) for i in self._before.get(line, ())]
        if not any(self._old[i].said for i in mine):
            return self._built(first, last, mine)
        kept = {i: self._new[j].line for i in mine if self._old[i].said and (j := self._to[i]) is not None}
        own = {line for line in kept.values() if self._is_mostly(line, set(mine))}
        if not own:
            return None
        top, bottom = min(own), max(own)
        kept = {i: line for i, line in kept.items() if top <= line <= bottom}
        lo = self._end(first, self._old[min(kept)].line, top, -1)
        hi = self._end(last, self._old[max(kept)].line, bottom, 1)
        if lo is None or hi is None or any(self._is_doubled(line, own) for line in range(first, last + 1)):
            return None
        if not self._reworded(mine, [j for line in range(lo, hi + 1) for j in self._after.get(line, ())], list(kept)):
            return None
        if sum(self._old[i].weight for i in kept) < ENOUGH:
            vouched = self._is_vouched(first, lo, -1), self._is_vouched(last, hi, 1)
            is_alone = any(self._holders[self._old[i].text] == 1 for i in kept)
            if not (any(vouched) if is_alone else all(vouched)):
                return None
        return SourceLine(lo), SourceLine(hi)

    def _is_doubled(self, before: int, own: Set[int]) -> bool:
        """Whether two of the lines own after both hold a word that a line before says once, and each keeps some of its
        sure words: the line was not split over them, one of them is a neighbour written alike that arrived."""
        words = self._before.get(before, ())
        there = {self._new[j].line for i in words if self._old[i].said and (j := self._to[i]) is not None} & own
        if len(there) < 2:
            return False
        texts = [{self._new[j].text for j in self._after[line]} for line in there]
        return any(
            self._old[i].weight and self._to[i] is None and sum(self._old[i].text in text for text in texts) > 1
            for i in words
        )

    def _is_mostly(self, line: int, mine: Set[int]) -> bool:
        """Whether at least half of the sure words of a line after are among mine."""
        came = [self._from[j] in mine for j in self._after[line] if j in self._from]
        return 2 * sum(came) >= len(came)

    def _end(self, end: int, nearest: int, at: int, way: int) -> int | None:
        """The line after that an end of the range is on. end is that line before; nearest is the first (way -1) or last
        (way 1) line before with a sure word, which stands at the line `at` after.

        An end that says nothing (\\begin{figure}) is on the line outward with the same words, the second one when the
        range held two up to there. One that said something and was written anew is on the last new line outward, up to a
        blank line or one that came from elsewhere. When the line beside the answer repeats some of what a line lost at
        this end said, it may be that line, or a neighbour written alike: None. With no neighbour between the range and
        the certain line beyond it, it is that line."""
        if end == nearest:
            return at
        lost = range(end, nearest, -way)
        beyond = end + way
        if beyond in (-1, self._sizes[0]):  # no line of this stretch is outside the range here
            far = range(at + way * (2 * len(lost) + REACH), at, -way)
            echo = next((new for new in far if any(self._is_echoed(line, new) for line in lost)), None)
            if echo is not None:
                return echo
        elif any(self._is_echoed(line, at + way) for line in lost):
            return None
        if any(self._old[i].said for i in self._before.get(end, ())):
            line = at + way
            while line in self._after and not any(j in self._from for j in self._after[line]):
                line += way
            return line - way
        text = self._texts_before(end)
        missing = sum(1 for line in lost if self._texts_before(line) == text)
        for line in range(at + way, at + way * (len(lost) + REACH + 1), way):
            if not 0 <= line < self._sizes[1]:
                break
            words = [self._new[j] for j in self._after.get(line, ())]
            if any(word.said and j in self._from for word, j in zip(words, self._after.get(line, ()), strict=True)):
                break
            missing -= [word.text for word in words] == text
            if not missing:
                return line
        return at

    def _texts_before(self, line: int) -> list[WordText]:
        """The words and marks of a line before."""
        return [self._old[i].text for i in self._before.get(line, ())]

    def _is_echoed(self, before: int, after: int) -> bool:
        """Whether a line after holds at least ECHO of what a line before says, wherever its words came from."""
        there = {self._new[j].text for j in self._after.get(after, ())}
        said = [self._old[i].text for i in self._before.get(before, ()) if self._old[i].said]
        return bool(said) and self._share(text for text in said if text in there) >= ECHO * self._share(said)

    def _share(self, texts: Iterable[WordText]) -> float:
        """How much the words say between them: each the less, the more lines hold it."""
        return sum(1 / self._holders[text] for text in texts)

    def _reworded(self, old: Sequence[int], new: Sequence[int], kept: Sequence[int]) -> bool:
        """Whether the words new after are the words old before written anew, by those of them that are sure to have been
        kept: they are KEPT of what either says, or, where one is much shorter, CUT_WORDS of that one. Of a text of fewer than
        ENOUGH words FEW_KEPT must be kept, its short words and numbers counted too, or all it said."""
        was = [word for i in old if (word := self._old[i]).said]
        now = [word for j in new if (word := self._new[j]).said]
        both = [self._old[i] for i in kept]
        if not both:
            return False
        if sum(word.weight for word in was) < ENOUGH:
            before, after, stay = (self._share(word.text for word in words) for words in (was, now, both))
            return stay >= FEW_KEPT * (before + after - stay) or len(both) == len(was)
        before, after, stay = (
            sum(word.weight / self._holders[word.text] for word in words) for words in (was, now, both)
        )
        short, long = sorted((before, after))
        is_cut = short >= CUT_LEAST * long and stay >= CUT_WORDS * short and sum(word.weight for word in both) >= ENOUGH
        return is_cut or stay >= KEPT * (before + after - stay)

    def _built(self, first: int, last: int, mine: Sequence[int]) -> tuple[SourceLine, SourceLine] | None:
        """carried() for lines that say nothing (\\end{proof}): every word is sure and a line beside them vouches."""
        places = [j for i in mine if (j := self._to[i]) is not None]
        if not mine or len(places) < len(mine):
            return None
        lo, hi = self._new[places[0]].line, self._new[places[-1]].line
        if hi - lo != last - first or not (self._is_vouched(first, lo, -1) or self._is_vouched(last, hi, 1)):
            return None
        return SourceLine(lo), SourceLine(hi)

    def _is_vouched(self, before: int, after: int, way: int) -> bool:
        """Whether the first line that says something above (way -1) or below (way 1) a line before is, within REACH lines
        of it, as far from the line after, the same or reworded. The certain lines around the stretch vouch as well."""
        edge = (-1, -1) if way < 0 else self._sizes
        for d in range(1, REACH + 1):
            a, b = before + way * d, after + way * d
            if a == edge[0] or b == edge[1]:
                return (a, b) == edge
            words = self._before.get(a, [])
            if any(self._old[i].said for i in words):
                there = set(self._after.get(b, ()))
                kept = [i for i in words if self._old[i].said and self._to[i] in there]
                return self._reworded(words, sorted(there), kept)
        return False


def _by_line(words: Sequence[_Word]) -> dict[int, list[int]]:
    """The places of the words by the line they stand on."""
    lines: dict[int, list[int]] = {}
    for n, word in enumerate(words):
        lines.setdefault(word.line, []).append(n)
    return lines
