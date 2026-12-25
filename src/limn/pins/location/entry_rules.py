"""Which entry of a bibliography a printed text is of (docs/adr/0099-bibliography-entries.md).

A text is weighed against every entry by the words and numbers of it the entry does not hold. The entry it is of holds
them all, so only an entry that lacks next to nothing can be the answer, and only when every other entry lacks clearly
more: a wrong entry would be worked on as if it were the right one, while no answer leaves the reader where they were.
"""

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from limn.pins.location.entry_values import (
    BiberKeys,
    Bibliography,
    BibtexKeys,
    Edges,
    Entry,
    EntryKey,
    PrintedLine,
    Times,
    Token,
    Weight,
)

ENOUGH = Weight(8)  # a text with less evidence names no entry: a year alone, a page number
SLACK = 0.1  # the share of a text's evidence its entry may lack: words a style adds, a glyph the font misnames
SLACK_MIN = Weight(3)
CLEAR = Weight(4)  # how much more than the answer every other entry has to lack: a year, a word, two short numbers
HOLDS_MOST = 0.5  # the share of an entry's words, or of a text's, that counts as most of it
OUTDENT = 0.5  # a line this many line heights left of the one above it starts an entry
LINE_REACH = 0.9  # the next line of an entry is less than this many line heights away

STUB = 4  # a style's word cut at a line end is known by as many letters of its start or end

# What styles print of their own accord, in no field and in no order: evidence for nothing.
_STYLE_WORDS = frozenset((
    "and", "the", "for", "with", "from", "doi", "org", "https", "http", "www", "url", "urls", "vol", "volume",
    "num", "number", "pages", "page", "issn", "isbn", "pmid", "arxiv", "eprint", "preprint", "available",
    "online", "accessed", "visited", "retrieved", "see", "also", "editor", "editors", "edited", "eds",
    "edition", "series", "chapter", "thesis", "dissertation", "doctoral", "masters", "master", "phd", "report",
    "tech", "technical", "proc", "proceedings", "conference", "january", "february", "march", "april", "may",
    "june", "july", "august", "september", "october", "november", "december", "jan", "feb", "mar", "apr", "jun",
    "jul", "aug", "sep", "sept", "oct", "nov", "dec",
))  # fmt: skip
_STUBS = frozenset(
    part
    for word in _STYLE_WORDS
    for at in range(2, len(word) - 1)
    for part in (word[:at], word[at:])
    if len(part) >= STUB
)


def weight(token: Token) -> Weight:
    """The evidence in one word or number: its length, none for a letter or two, a single digit or a style's own word."""
    least = 2 if token.isdigit() else 3
    return Weight(0 if len(token) < least or token in _STYLE_WORDS or token in _STUBS else len(token))


@dataclass(frozen=True)
class Evidence:
    """The words of a text that tell entries apart, each with how often it stands there."""

    counts: Mapping[Token, Times]

    @property
    def total(self) -> Weight:
        """The weight of all of it."""
        return Weight(sum(weight(token) * times for token, times in self.counts.items()))

    def missing(self, entry: Entry) -> Weight:
        """The weight of the words entry does not hold, or not as often: a name printed twice is of two entries."""
        return Weight(
            sum(weight(token) * max(0, times - entry.text.count(token)) for token, times in self.counts.items())
        )


def evidence(lines: Iterable[PrintedLine]) -> Evidence:
    """The evidence in lines of print."""
    counts = Counter(token for line in lines for token in line.tokens if weight(token))
    return Evidence({token: Times(times) for token, times in counts.items()})


def _fits(found: Evidence, entry: Entry) -> bool:
    """Whether a text may be entry's: next to nothing of it is missing there."""
    return found.missing(entry) <= max(SLACK_MIN, SLACK * found.total)


def entry_of(found: Evidence, bibliography: Bibliography) -> Entry | None:
    """The one entry a text is of, or None when that is not certain: too little evidence, no entry that holds next to all
    of it, or a second one that lacks hardly more. An entry with commands of unknown meaning may print the words it
    lacks here, so one that holds half of the text leaves it open."""
    if found.total < ENOUGH:
        return None
    best: Entry | None = None
    least = second = found.total + CLEAR
    for entry in bibliography.entries.values():
        lacks = found.missing(entry)
        if entry.macros and lacks <= HOLDS_MOST * found.total and not _fits(found, entry):
            lacks = Weight(0)
        if lacks < least:
            best, least, second = entry, lacks, least
        elif lacks < second:
            second = lacks
    return best if best is not None and _fits(found, best) and second - least >= CLEAR else None


def _apart(upper: Edges, lower: Edges) -> bool:
    """Whether lower is not the line right under upper in the same column."""
    height = min(upper[3] - upper[1], lower[3] - lower[1])
    under = -0.6 * height <= lower[1] - upper[3] <= LINE_REACH * height and lower[1] > upper[1]
    return not (under and upper[0] < lower[2] and lower[0] < upper[2])


def held(lines: Sequence[PrintedLine], box: Edges) -> list[PrintedLine]:
    """The lines box holds at their middle height: those it is drawn around, not the next one, whose edge it cuts. A
    short line it passes on the right is held when it stands under or over one it reaches: it may start an entry."""
    x0, y0, x1, y1 = box
    level = [line for line in lines if line.tokens and y0 <= (line.box[1] + line.box[3]) / 2 <= y1]
    reached = [line.box for line in level if line.box[0] < x1 and x0 < line.box[2]]
    if not reached:
        return []
    left, right = min(b[0] for b in reached), max(b[2] for b in reached)
    top, bottom = min(b[1] for b in reached), max(b[3] for b in reached)
    return [
        line
        for line in level
        if line.box[0] < right and left < line.box[2] and top <= line.box[1] and line.box[3] <= bottom
    ]


def _stands_out(line: PrintedLine, left: float) -> bool:
    """Whether line starts to the left of an edge, by more than print varies."""
    return line.box[0] < left - OUTDENT * (line.box[3] - line.box[1])


def _starts_below(line: PrintedLine, own: Sequence[PrintedLine]) -> bool:
    """Whether line starts an entry below another line of own: it stands out to the left of the row right above it, by
    its label or because the other lines of an entry are indented. A row set wide is in several pieces."""
    middle = (line.box[1] + line.box[3]) / 2
    above = [other.box for other in own if other.box[3] <= middle and other.box[0] < line.box[2]]
    if not above:
        return False
    lowest = max(box[3] for box in above)
    height = line.box[3] - line.box[1]
    return _stands_out(line, min(box[0] for box in above if lowest - box[3] < height / 2))


def _starts_above(line: PrintedLine, lines: Sequence[PrintedLine]) -> bool:
    """Whether line starts an entry of more than one line: the row right under it is indented. An entry of one line
    above it starts at the same edge, and only this tells the two apart."""
    under = [other.box[0] for other in lines if other.tokens and not _apart(line.box, other.box)]
    level = [other.box[0] for other in lines if other.tokens and _level(line.box, other.box)]
    return bool(under) and min(level) == line.box[0] and _stands_out(line, min(under))


def _level(one: Edges, other: Edges) -> bool:
    """Whether two boxes are pieces of one row: each holds the other's middle height."""
    return one[1] <= (other[1] + other[3]) / 2 <= one[3] and other[1] <= (one[1] + one[3]) / 2 <= other[3]


def _in_a_list(own: Sequence[PrintedLine], lines: Sequence[PrintedLine], entry: Entry) -> bool:
    """Whether own, lines said to be entry's, stand where entry is printed and not where its words are printed for
    another reason: the running title of a paper that cites itself. Two lines in a row, a line of entry right above or
    below, or most of entry's words."""
    beside = [
        line
        for line in lines
        if line not in own and any(not _apart(line.box, o.box) or not _apart(o.box, line.box) for o in own)
    ]
    if len(own) > 1 or any(_lies_in(line, entry) for line in beside):
        return True
    return sum(len(token) for token in own[0].tokens) >= HOLDS_MOST * len(entry.text)


def _lies_in(line: PrintedLine, entry: Entry) -> bool:
    """Whether line has evidence and entry holds it."""
    found = evidence([line])
    return found.total > 0 and _fits(found, entry)


def picked_entry(lines: Sequence[PrintedLine], box: Edges, bibliography: Bibliography) -> Entry | None:
    """The entry box is drawn on, on a page printing lines, or None when that is not certain.

    The whole of every line it touches is weighed, not the words inside it alone: a line is of one entry, and its other
    words tell which. A line that starts another entry, or that is not of the answer by itself, leaves it open: a box
    over two entries, or over the heading of the list and an entry."""
    own = held(lines, box)
    told = [line for line in own if evidence([line]).total]  # a page number beside an entry tells nothing
    first = told[:1]
    if any(
        _starts_below(line, told) or (_starts_above(line, lines) and not _level(line.box, first[0].box))
        for line in told
    ):
        return None
    entry = entry_of(evidence(own), bibliography)
    if entry is None or not all(_fits(evidence([line]), entry) for line in told):
        return None
    return entry if _in_a_list(told, lines, entry) else None


def keyed_entry(bibliography: Bibliography, key: EntryKey) -> Entry | None:
    """The entry a .bib's key names, compared as the program that made the bibliography compares keys."""
    match bibliography.keys:
        case BiberKeys():
            return bibliography.entries.get(key)
        case BibtexKeys():
            named = [entry for entry in bibliography.entries.values() if entry.key.lower() == key.lower()]
            return named[0] if len(named) == 1 else None


def printed_places(lines: Sequence[PrintedLine], entry: Entry, bibliography: Bibliography) -> list[Edges]:
    """Where on a page printing lines the entry stands: a box for each run of its lines in a column.

    A run grows from a line that is entry's beyond doubt, up and down over the lines entry holds, to the line that
    starts an entry; it counts when all of it together is entry's and stands in a list."""
    printed = [line for line in lines if line.tokens]
    taken: list[PrintedLine] = []
    places: list[Edges] = []
    for sure in printed:
        if sure in taken or not _is_of(evidence([sure]), entry, bibliography):
            continue
        run = [sure]
        while (above := _next_to(run[0], printed, entry, below=False)) is not None:
            run.insert(0, above)
        while (under := _next_to(run[-1], printed, entry, below=True)) is not None:
            run.append(under)
        taken += run
        if _is_of(evidence(run), entry, bibliography) and _in_a_list(run, lines, entry):
            places.append(
                (
                    min(line.box[0] for line in run),
                    run[0].box[1],
                    max(line.box[2] for line in run),
                    run[-1].box[3],
                )
            )
    return places


def _is_of(found: Evidence, entry: Entry, bibliography: Bibliography) -> bool:
    """Whether a text is entry's and no other's. Asked of entry first: most lines of a document hold other words."""
    return found.total >= ENOUGH and _fits(found, entry) and entry_of(found, bibliography) is entry


def _next_to(line: PrintedLine, lines: Sequence[PrintedLine], entry: Entry, *, below: bool) -> PrintedLine | None:
    """The line of entry right below line, or right above it; None at the end of the entry."""
    for other in lines:
        upper, lower = (line, other) if below else (other, line)
        if other is line or _apart(upper.box, lower.box) or _starts_below(lower, (upper, lower)):
            continue
        found = evidence([other])
        if _fits(found, entry):
            return other
    return None
