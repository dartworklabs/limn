"""Where the words of a file came from that TeX wrote while it read the manuscript and then read back: the code of an
example that is printed beside its result, an exercise printed again at the end, a file the manuscript holds whole
(docs/adr/0107-lines-by-reading-order.md).

Such a file holds lines of the manuscript as they are, one after the other, so that its line n is the manuscript's line
m + n with one number m for all of them. The words read from it that stand on the line which an m says tell that m."""

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property

from limn.platform.tex_reader import folded, words_in

COPIED_SHARE = 0.8  # of the letters of a file that TeX read back, how many must stand where the manuscript has them
LETTERS_MIN = 6  # letters that must stand so at least
UNPRINTED_MAX = 2.5  # the lines a file is copied from hold at most as many times the letters that are printed of it
COPIES_MAX = 4  # the places a file may have been copied from that are all told

Line = tuple[int, int]  # an input's number and a line of it


@dataclass(frozen=True, slots=True)
class ReadWord:
    """A word that was read from a file: its number on the page, its text, folded, the row it is printed in, and the lines of
    that file it may be on by the nodes beside it, the likeliest first."""

    index: int
    text: str
    row: int
    lines: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class _Told:
    """What the files' lines hold: the lines by each run in them, and the letters and digits of each line that has any."""

    holds: Mapping[str, Sequence[Line]]
    letters: Mapping[Line, str]


@dataclass(frozen=True)
class SourceLines:
    """The lines of the manuscript's files as they are written, by the number of the input. again: the inputs that are a
    file read once more, under the number of its later reading. A line that is looked up by what it holds is told once, by
    the number of the first."""

    files: Mapping[int, Sequence[str]]
    again: frozenset[int] = frozenset()

    def holding(self, run: str) -> Sequence[Line]:
        """The lines that hold run, a run of letters or digits, folded."""
        return self._told.holds.get(run, ())

    def letters(self) -> Mapping[Line, str]:
        """The letters and digits of each line that has any, folded and in one."""
        return self._told.letters

    @cached_property
    def _told(self) -> _Told:
        """The files looked through. Several threads ask at once: each is answered with the whole, and at worst two of
        them look the files through."""
        holds: dict[str, list[Line]] = {}
        letters: dict[Line, str] = {}
        for tag, lines in self.files.items():
            for number, line in enumerate(() if tag in self.again else lines, 1):
                runs = words_in(folded(line))
                if runs:
                    letters[tag, number] = "".join(runs)
                for run in dict.fromkeys(runs):
                    holds.setdefault(run, []).append((tag, number))
        return _Told(holds, letters)


def _by_words(words: Iterable[ReadWord], source: SourceLines) -> dict[Line, int]:
    """For every place the file may be copied from - the input and the line before its first - how many letters of words
    stand there on the line they were read at."""
    found: dict[Line, int] = {}
    for word in words:
        runs = words_in(word.text)
        for begin in _begins(word, runs, source):
            found[begin] = found.get(begin, 0) + sum(map(len, runs))
    return found


def _begins(word: ReadWord, runs: Sequence[str], source: SourceLines) -> set[Line]:
    """The places the file may be copied from by word, all of whose runs stand on the line it was read at."""
    return {(tag, line - read) for tag, line in _holding_all(runs, source) for read in word.lines}


def _holding_all(runs: Sequence[str], source: SourceLines) -> set[Line]:
    """The lines of the manuscript that hold all of runs, none for no run."""
    holding = [set(source.holding(run)) for run in runs]
    return set[Line]().union(*holding[:1]).intersection(*holding[1:])


def _by_lines(words: Iterable[ReadWord], source: SourceLines) -> dict[Line, int]:
    """The same, of the letters of each line in one: code may be printed letter by letter."""
    lines: dict[int, str] = {}
    for word in words:
        lines[word.lines[0]] = lines.get(word.lines[0], "") + "".join(words_in(word.text))
    found: dict[Line, int] = {}
    for read, letters in lines.items():
        for (tag, line), written in source.letters().items() if letters else ():
            if letters in written:
                found[tag, line - read] = found.get((tag, line - read), 0) + len(letters)
    return found


def copied(words: Sequence[ReadWord], source: SourceLines) -> Iterator[tuple[int, tuple[Line, ...], bool]]:
    """For each of the words read from one file, when that is a copy: its number, the lines it is written on, and whether
    that is sure. Nothing for a file that is none, or that may be a copy of many places."""
    telling = [word for word in words if any(not run.isdigit() for run in words_in(word.text))]  # no item's number
    for count, among in ((_by_words, telling), (_by_lines, words)):
        letters = sum(len(run) for word in among for run in words_in(word.text))
        found = count(among, source) if letters >= LETTERS_MIN else {}
        most = max(found.values(), default=0)
        if not found or most < COPIED_SHARE * letters:
            continue
        begins = sorted(begin for begin, held in found.items() if held == most)
        if len(begins) > COPIES_MAX:
            return
        places = [_lines_of(words, begin, source) for begin in begins]
        printed = [{line for word in telling for line in told[word.index]} for told in places]
        if (
            max(sum(len(source.letters().get(line, "")) for line in lines) for lines in printed)
            > UNPRINTED_MAX * letters
        ):
            return
        for word in words:  # two places a line apart may tell a word the same line
            at = tuple(sorted({line for told in places for line in told[word.index]}))
            yield word.index, at, len(at) == 1
        return


def _lines_of(words: Sequence[ReadWord], place: Line, source: SourceLines) -> dict[int, set[Line]]:
    """The lines each of words may be on, by its number, where the file they were read from is copied from what stands behind place. A row
    all of whose words one line holds is that line printed as it is; a word of no letters, such as a bracket, is on the
    line of the word beside it in its row when it may be."""
    tag, begin = place
    out: dict[int, set[Line]] = {}
    rows: dict[int, list[ReadWord]] = {}
    for word in words:
        rows.setdefault(word.row, []).append(word)
    known: dict[int, set[int]] = {}  # by a word's number the lines of the file it may be on by what it holds
    for row in rows.values():
        held = {word.index: _held(word, tag, begin, source) for word in row if words_in(word.text)}
        first, last = _ends(row)
        shared = {read for read in _shared(held.values()) if first <= read <= last}
        whole = shared.intersection(*(word.lines for word in row if word.index in held))
        for word in row:
            own = held.get(word.index, set()).intersection(word.lines)
            if reads := whole or (shared | own if word.index in held else shared or own):
                known[word.index] = reads
    for number, word in enumerate(words):
        beside = [*words[number + 1 : number + 2], *words[max(0, number - 1) : number]]
        near = [word, *(each for each in beside if each.row == word.row)]
        told = (known.get(each.index, set()) & {*word.lines} or known.get(each.index) for each in near)
        out[word.index] = {(tag, begin + read) for read in next(filter(None, told), word.lines)}
    return out


def _shared(held: Iterable[set[int]]) -> set[int]:
    """The lines that are in each of held, none when there is none of them."""
    first, *others = [*held] or [set[int]()]
    return first.intersection(*others)


def _ends(row: Sequence[ReadWord]) -> tuple[int, int]:
    """The first and the last line the words of row may be on."""
    lines = [read for word in row for read in word.lines]
    return min(lines), max(lines)


def _held(word: ReadWord, tag: int, begin: int, source: SourceLines) -> set[int]:
    """The lines of the file read back which hold word, where it is a copy of what stands behind the line begin."""
    return {line - begin for number, line in _holding_all(words_in(word.text), source) if number == tag}
