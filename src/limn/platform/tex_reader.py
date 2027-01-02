"""Reads the code of a LaTeX manuscript place by place, as TeX does: what is open and what closes where, and the words,
numbers and letters the code may print (docs/adr/0107-lines-by-reading-order.md).

A command of the manuscript's own puts in what its definition says, around and between its arguments. What a command
prints that no line holds is an atom without a text. No TeX is run.
"""

import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import accumulate
from typing import Protocol

from limn.platform.tex_code import OPTION, Groups
from limn.platform.tex_conditions import test_end
from limn.platform.tex_macros import GIVEN, NotTaken
from limn.platform.tex_words import (
    ACCENTS,
    DEFINES,
    ELSE_KEYS,
    ENVIRONMENT_KEYS,
    FLOATS,
    KEEPS,
    KEYS,
    KEYS_IN_OPTION,
    LETTERS,
    LISTED,
    LISTS_APART,
    NUMBERED,
    OPERATORS,
    PICTURES,
    PRINTS_ELSE,
    PRINTS_KEPT,
    PRINTS_LIST,
    SETS_APART,
    SILENT,
    SILENT_ENVIRONMENTS,
    TEXT_LETTERS,
    UNPRINTED,
    VERBATIM,
)

NEAR_MAX = 64  # how many atoms are looked through for those that may be printed right beside one
CALL_ADDS_MAX = 1_000  # how many atoms a call may print beyond what it is given, for its text to count as known
PUT_IN_MAX = 400_000  # how many atoms a whole manuscript may put in that no line writes there (Spent)
PUT_IN_DEPTH = 8  # how many environments deep the texts of environments that begin others are put in
WORD_MAX = 200  # the letters of a word that is put together of parts
ROUNDS_MAX = 8  # how many rounds of a \loop are laid out
ROUND_ATOMS_MAX = 400  # and how many atoms they put in at most
KNOWN = KEYS.keys() | PRINTS_ELSE | NUMBERED | SILENT | LISTED.keys() | PRINTS_LIST.keys() | KEEPS | PRINTS_KEPT

_HOLDS_NOTHING = KEYS.keys() | SILENT | {"\\"}  # the commands that print nothing after their last argument

# What the code is cut into. A letter with an accent command is one letter; a control word takes its star.
_TOKEN = re.compile(
    r"\\(?P<accent>[\"'`^~=.]|[Hbcdkruvt](?![A-Za-z@]))\s*(?:\{\s*\\?(?P<of>[A-Za-z])\s*\}|\\?(?P<bare>[A-Za-z])(?![A-Za-z@]*\s*\{))"
    r"|\\(?P<word>[A-Za-z@]+)\*?"
    r"|\\(?P<sign>.)"
    r"|(?P<text>[^\W_]+(?:\\-[^\W_]+)*)"
    r"|(?P<space>\s+)"
    r"|(?P<math>\$\$?)"
    r"|(?P<mark>.)",
    re.DOTALL,
)
_MATH_ENVIRONMENT = re.compile(
    r"(?:display)?math\*?|equation\*?|align(?:at|ed)?\*?|x+alignat\*?|gather(?:ed)?\*?|multline\*?|flalign\*?|"
    r"eqnarray\*?|split|cases|[pbvBV]?(?:small)?matrix\*?|array|IEEEeqnarray\*?|dmath\*?"
)
_ENVIRONMENT_NAME = re.compile(r"\s*\{([^{}]*)\}")
_SPACE = re.compile(r"\s*")
_CONTROL_SEQUENCE = re.compile(r"\\(?:[A-Za-z@]+|.)")
_QUOTES = re.compile(r"\*?([^A-Za-z*\s{}\[\]])")  # the sign behind a \verb
_WORD = re.compile(r"[^\W_]+")
_WORD_OR_GIVEN = re.compile(r"[^\W_]+|[%s-%s]" % (chr(GIVEN + 1), chr(GIVEN + 9)))
# Commands that print the name of the command right behind them, and what defines another when its name follows.
_NAMES_NEXT = frozenset({"string", "meaning", "cmd", "DescribeMacro", "cs"})
_NEXT = re.compile(r"\s*(?:\{\s*)?\\([A-Za-z@]+)")
_KEY_FOLLOWS = re.compile(r"=\s*\{")  # behind a key: city={Paris}
_NAME_FOLLOWS = re.compile(r"\*?\s*(?:$|[\\{%])")
_NAMED = re.compile(r"\s*([^\s\\{}]+?)\s*\\endcsname")
# Commands that define another, by how many groups follow its name: its text, after what its arguments are.
_DEFINING = {
    **dict.fromkeys(DEFINES, 1),
    **dict.fromkeys((f"{how}DocumentCommand" for how in ("New", "Renew", "Provide", "Declare")), 2),
}
_CONTROL = r"(?:\\[A-Za-z@]+|-?\d+)"
# What follows these commands is for TeX alone, up to where these patterns end.
_FOR_TEX = {
    "let": re.compile(r"\s*\\[A-Za-z@]+\s*(?:=\s*)?(?:\\(?:[A-Za-z@]+|.)|.)"),
    "newif": re.compile(r"\s*\\[A-Za-z@]+"),
    "input": re.compile(r"\s*[^\s{}\\]+"),  # the file \input names without braces
    "advance": re.compile(r"\s*\\[A-Za-z@]+\s*(?:by\s*)?%s" % _CONTROL),
    "cmidrule": re.compile(r"\s*(?:%s\s*)?(?:\([^()]{0,200}\)\s*)?\{[^{}]{0,200}\}" % OPTION),
}
# The commands that TeX's \fi ends; not a sign, nor one that takes its branches in braces, as those of ifthen and etoolbox.
_CONDITION = re.compile(r"(?!\\iff\b|\\if(?:un)?def(?!ined\b))\\if[A-Za-z@]*(?!\s*\{)(?![A-Za-z@])")
_FLOAT_PLACES = re.compile(r"\[[!htbpHTBcmsul]*\]")  # where a float may go, how a box stands on its line
_OVERLAY = re.compile(r"<[\w,+.|: -]*>")  # the slides of a beamer frame an item or a text is on
_OPTION_IN_MATH = frozenset({"sqrt", "\\", "xrightarrow", "xleftarrow", "begin"})

_NO_ARGUMENTS: frozenset[int] = frozenset()
_DOTLESS = str.maketrans("\u0131\u0237", "ij")  # as TeX prints them below an accent


def folded(text: str) -> str:
    """text as words are compared: compatibility forms (a ligature, a bold or script letter) as plain ones, no accent (a
    formula writes it apart from its letter), no case, and an i and a j that TeX took the dot off as those."""
    if text.isascii():
        return text.lower()
    plain = "".join(c for c in unicodedata.normalize("NFKD", text) if not "\u0300" <= c <= "\u036f")
    return unicodedata.normalize("NFKC", plain).casefold().translate(_DOTLESS)


def words_in(text: str) -> list[str]:
    """The runs of letters and digits of text."""
    return [found[0] for found in _WORD.finditer(text)]


@dataclass(frozen=True, slots=True)
class Atoms:
    """The words, numbers and letters the code may print, in order: `texts`, folded, "" for a command that prints what no
    line holds or what is not known; `places`, the place at which TeX sets each, ascending; `written`, the place that
    writes it; `lent`, whether it is a macro's text, put in at the macro's call; `pieces`, those that begin a text of its
    own, such as one of several authors; `aside`, those of a group whose text may be printed elsewhere, such as a caption;
    `refers`, those of a command that prints what it refers to and no text TeX kept, such as a citation, or one of the
    manuscript's own of which the code does not tell what it prints; `pictures`, those of these that put in a picture,
    whose words stand in no row that TeX set; `counts`, those of one that prints a number of its own, such as a footnote; `homes`, the number of the float, the caption or the note each stands in, 0 for none: its
    text is a list of its own on the page, which no word around it is printed in; `labels`, by that number, the command
    that prints the caption's or the note's number in both; `where`, the atoms of each text. Which may be printed right
    beside which other: before, after."""

    texts: tuple[str, ...]
    places: tuple[int, ...]
    written: tuple[int, ...]
    lent: tuple[bool, ...]
    pieces: frozenset[int]
    aside: frozenset[int]
    refers: frozenset[int]
    pictures: frozenset[int]
    counts: frozenset[int]
    homes: tuple[int, ...]
    labels: Mapping[int, int]
    where: Mapping[str, Sequence[int]]
    _doors: Mapping[int, Sequence[int]]
    _exits: Mapping[int, Sequence[int]]
    _before: dict[int, tuple[int, ...]] = field(default_factory=dict)
    _alike: dict[tuple[bool, str], list[int]] = field(default_factory=dict)
    _holding: dict[str, list[int]] = field(default_factory=dict)

    def between(self, first: int, last: int) -> range:
        """The atoms of the places first to last."""
        return range(bisect_left(self.places, first), bisect_right(self.places, last))

    def alike(self, text: str, among: range) -> list[int]:
        """The atoms of `among` that begin or end with the two letters that text begins or ends with."""
        if not self._alike:
            for atom, written in enumerate(self.texts):
                for key in ((True, written[:2]), (False, written[-2:])) if len(written) > 1 else ():
                    self._alike.setdefault(key, []).append(atom)
        found = [self._alike.get(key, ()) for key in ((True, text[:2]), (False, text[-2:]))]
        return sorted(
            {atom for run in found for atom in run[bisect_left(run, among.start) : bisect_left(run, among.stop)]}
        )

    def holding(self, pairs: Iterable[str], among: range) -> list[int]:
        """The atoms of `among` that hold any of those pairs of letters, not both of which are ASCII."""
        if not self._holding:
            for atom, written in enumerate(self.texts):
                for pair in () if written.isascii() else {written[at : at + 2] for at in range(len(written) - 1)}:
                    self._holding.setdefault(pair, []).append(atom)
        found = (self._holding.get(pair, ()) for pair in pairs)
        return sorted(
            {atom for run in found for atom in run[bisect_left(run, among.start) : bisect_left(run, among.stop)]}
        )

    def before(self, atom: int) -> tuple[int, ...]:
        """The atoms that what is printed right before atom may be: the one before it in the code or, where a group ends
        there whose text may be printed elsewhere, or a branch of an \\if, the one before that; and the same again before
        each that has no text, which may print nothing."""
        near = self._before.get(atom)
        if near is None:
            near = self._before[atom] = tuple(self._beside(atom, -1, self._doors))
        return near

    def after(self, atom: int) -> Iterator[int]:
        """The atoms that what is printed right after atom may be."""
        return self._beside(atom, 1, self._exits)

    def is_piece(self, first: int, last: int) -> bool:
        """Whether the atoms first to last are the whole of a text of its own (`pieces`), but for what has no text."""
        while first not in self.pieces and first and not self.texts[first - 1]:
            first -= 1
        last += 1
        while last not in self.pieces and last < len(self.texts) and not self.texts[last]:
            last += 1
        return first in self.pieces and (last in self.pieces or last == len(self.texts))

    def _beside(self, atom: int, step: int, ways: Mapping[int, Sequence[int]]) -> Iterator[int]:
        """The atoms beside atom to one side, by the groups that may be passed over there."""
        seen: set[int] = set()
        waiting = [atom]
        while waiting:
            here = waiting.pop()
            for near in (here + step, *ways.get(here, ())):
                if near in seen or not 0 <= near < len(self.texts) or len(seen) >= NEAR_MAX:
                    continue
                seen.add(near)
                yield near
                if not self.texts[near]:
                    waiting.append(near)


@dataclass(frozen=True, slots=True)
class _Copy:
    """An atom apart from its place, as Atoms has it. `labels`: the list of the page whose number it is, 0 for none."""

    text: str
    written: int
    lent: bool
    home: int
    refers: bool
    pictures: bool
    counts: bool
    labels: int


@dataclass(slots=True)
class Texts:
    """Atoms while they are read. `doors`: for an atom, the atoms before the groups that end right before it; `turns`: those
    before the text right before it that TeX may pass over, a branch of an \\if. `labels`: for an atom that is the number
    of a list of the page, that list."""

    texts: list[str] = field(default_factory=list)
    places: list[int] = field(default_factory=list)
    written: list[int] = field(default_factory=list)
    lent: list[bool] = field(default_factory=list)
    pieces: set[int] = field(default_factory=set)
    refers: set[int] = field(default_factory=set)
    pictures: set[int] = field(default_factory=set)
    counts: set[int] = field(default_factory=set)
    homes: list[int] = field(default_factory=list)
    labels: dict[int, int] = field(default_factory=dict)
    doors: dict[int, set[int]] = field(default_factory=dict)
    turns: dict[int, set[int]] = field(default_factory=dict)
    joins: bool = False  # whether a letter right here goes on the word before it

    def put(
        self,
        place: int,
        text: str,
        *,
        written: int | None = None,
        lent: bool = False,
        joined: bool = False,
        home: int = 0,
    ) -> None:
        """Add what is printed at place. written: the place that writes it, when that is another. home: as Atoms has it.
        joined: letters, which go on the word right before them and may be gone on. A word that a comment cuts at the end of
        its line is on both. One longer than WORD_MAX is none, and goes on as another."""
        if joined and self.joins and self.places and len(self.texts[-1]) < WORD_MAX and self.homes[-1] == home:
            self.texts[-1] += text
            if self.places[-1] == place:
                return
            text = self.texts[-1]
            self.doors.setdefault(len(self.texts), set()).update(
                {len(self.texts) - 2, *self.doors.get(len(self.texts) - 1, ())} - {-1}
            )
            self.doors[len(self.texts) + 1] = {len(self.texts) - 1}
        self.texts.append(text)
        self.places.append(place)
        self.written.append(place if written is None else written)
        self.lent.append(lent)
        self.homes.append(home)
        self.joins = joined

    def way_in(self) -> frozenset[int]:
        """The atoms that may be printed right before what comes now."""
        here = len(self.texts)
        return frozenset(({here - 1} | self.doors.get(here, set()) | self.turns.get(here, set())) - {-1})

    def way_out(self, around: Iterable[int]) -> None:
        """Let what comes now stand right behind what stood before a group that ends here (way_in, as it was opened). Of
        many such groups in a row the nearest are kept, as many as are looked through (Atoms)."""
        self._let_in(self.doors, around)

    def turn(self, around: Iterable[int]) -> None:
        """Let what comes now stand right behind any of around: those before a branch that ends here, or at its own end."""
        self._let_in(self.turns, around)

    def _let_in(self, ways: dict[int, set[int]], around: Iterable[int]) -> None:
        """Add around, those of them that are left, to what may stand right before what comes now."""
        here = len(self.texts)
        doors = {*ways.get(here, ()), *(atom for atom in around if atom < here)}
        ways[here] = doors if len(doors) <= NEAR_MAX else {*sorted(doors)[-NEAR_MAX:]}

    def pass_over(self) -> None:
        """Let what comes now stand right behind what stood before the last atom, a key, which may print nothing."""
        last = len(self.texts) - 1
        if last > 0:
            self.way_out({last - 1, *self.doors.get(last, ())})

    def cut(self, start: int) -> None:
        """Take the atoms from the number start on away. A text that began with the first of them still begins there."""
        for atom in range(start + 1, len(self.texts) + 2):
            self.pieces.discard(atom)
            self.doors.pop(atom, None)
            self.turns.pop(atom, None)
        for atom in range(start, len(self.texts)):
            self.refers.discard(atom)
            self.pictures.discard(atom)
            self.counts.discard(atom)
            self.labels.pop(atom, None)
        del self.texts[start:], self.places[start:], self.written[start:], self.lent[start:], self.homes[start:]
        self.joins = False

    def copied(self, atoms: Iterable[int]) -> list[_Copy]:
        """These atoms, to be put elsewhere too."""
        return [
            _Copy(
                self.texts[atom],
                self.written[atom],
                self.lent[atom],
                self.homes[atom],
                atom in self.refers,
                atom in self.pictures,
                atom in self.counts,
                self.labels.get(atom, 0),
            )
            for atom in atoms
        ]

    def atoms(self) -> Atoms:
        """Them as they are looked up."""
        where: dict[str, list[int]] = {}
        for atom, text in enumerate(self.texts):
            where.setdefault(text, []).append(atom)
        exits: dict[int, list[int]] = {}
        opened: dict[int, int] = {}  # by atom, how many groups begin with it, less those that end before it
        ways = {atom: {*doors} for atom, doors in self.doors.items()}
        for atom, turns in self.turns.items():
            ways.setdefault(atom, set()).update(turns)
        for atom, doors in ways.items():
            for door in doors:
                exits.setdefault(door, []).append(atom)
        for atom, doors in self.doors.items():
            opened[min(doors, default=atom - 1) + 1] = opened.get(min(doors, default=atom - 1) + 1, 0) + 1
            opened[atom] = opened.get(atom, 0) - 1
        depths = accumulate(opened.get(atom, 0) for atom in range(len(self.texts)))
        return Atoms(
            tuple(self.texts),
            tuple(self.places),
            tuple(self.written),
            tuple(self.lent),
            frozenset(self.pieces),
            frozenset(atom for atom, depth in enumerate(depths) if depth > 0),
            frozenset(self.refers),
            frozenset(self.pictures),
            frozenset(self.counts),
            tuple(self.homes),
            {home: atom for atom, home in self.labels.items()},
            where,
            {atom: sorted(doors, reverse=True) for atom, doors in ways.items()},
            exits,
        )


@dataclass(frozen=True, slots=True)
class Lent:
    """A word of a definition's own, "" for what a command in it prints that no line holds."""

    text: str


@dataclass(frozen=True, slots=True)
class Given:
    """The place in a definition's text where the argument of that number is printed, the first 1."""

    number: int


@dataclass(frozen=True, slots=True)
class Begins:
    """The begin of an environment that a definition leaves open. is_told: whether what the environment prints there is
    among the parts before; it is not where the environment's own arguments are still to come."""

    name: str
    is_told: bool


@dataclass(frozen=True, slots=True)
class Ends:
    """The end of an environment that a definition did not open. What it prints is among the parts before."""

    name: str


Part = Lent | Given | Begins | Ends


def _argument_of(part: Part) -> int | None:
    """The number of the argument that part stands for, None for any other part."""
    match part:
        case Given(number):
            return number
        case Lent() | Begins() | Ends():
            return None


def text_of(part: Part) -> str | None:
    """The word of the definition's own that part is, None for any other part."""
    match part:
        case Lent(text):
            return text
        case Given() | Begins() | Ends():
            return None


@dataclass(frozen=True, slots=True)
class Template:
    """What a call of a manuscript's own command or environment puts in, in order; what the \\end of the environment does;
    the arguments it takes (Definition); whether a heading or a caption is made of them; and what stands for an argument
    in brackets that a call does not give, by its number."""

    parts: tuple[Part, ...]
    ends: tuple[Part, ...] = ()
    takes: str = ""
    heads: bool = False
    defaults: Mapping[int, tuple[Part, ...]] = field(default_factory=dict[int, tuple[Part, ...]])
    _printed: tuple[int, ...] = field(init=False)
    is_in_turn: bool = field(init=False)  # whether it prints its arguments once each at most, in the order given

    def __post_init__(self) -> None:
        """Note which arguments it prints: it is asked for each part that a call puts in."""
        numbers = tuple(number for part in self.parts if (number := _argument_of(part)) is not None)
        object.__setattr__(self, "is_in_turn", numbers == tuple(sorted(set(numbers))))
        object.__setattr__(self, "_printed", tuple(sorted(set(numbers))))

    def prints(self, number: int) -> bool:
        """Whether the argument of that number is printed."""
        return number in self._printed


@dataclass(slots=True)
class Spent:
    """How much a manuscript puts in that is not written where it is printed: the texts of its macros, a title at every
    \\maketitle, the rounds of a \\loop. A few lines may ask for more than any machine holds. Past PUT_IN_MAX the reading
    ends, and as nobody knows then what the rest prints, no word is given a line by it (ReadingOrder.is_whole)."""

    left: int = PUT_IN_MAX

    @property
    def is_over(self) -> bool:
        """Whether more was put in than is read."""
        return self.left < 0

    def takes(self, count: int) -> bool:
        """Count what is to be put in; whether it still may be."""
        self.left -= count
        return self.left >= 0


class Templates(Protocol):
    """What the reader asks of the manuscript's definitions."""

    def command(self, name: str) -> tuple[str, Template | NotTaken | None]:
        """The command that \\name is, itself or the one that \\let made it the same as, and what a call of it puts in at the
        place that is read; None for one the manuscript does not define, NotTaken for one whose definition is not known."""
        ...

    def environment(self, name: str) -> Template | NotTaken | None:
        """What an environment puts in there, as a command does."""
        ...


@dataclass(slots=True)
class _Expansion:
    """A call of one of the manuscript's own while its arguments are read: its place, the number of the first atom printed
    since the call, how many parts of its template were put in, how many of its arguments were read, and of each argument
    that was given the atoms it printed."""

    template: Template
    place: int
    start: int
    done: int = 0
    taken: int = 0
    given: dict[int, range] = field(default_factory=dict)


@dataclass(slots=True)
class _Call:
    """A command whose arguments may still follow: its place and name, how many of its next arguments are no text, whether
    it had one, and, for a command that defines another, how many groups are still to come with the last its text
    (`defines`, 0 for any other command) and whether its name is still to come. A definition prints nothing. `groups`: how
    many arguments in braces it had; `number`: the atom of the number it prints; `own`: the manuscript's own text it puts
    in."""

    place: int
    name: str
    owed: int = 0
    argued: bool = False
    defines: int = 0
    names: bool = False
    groups: int = 0
    number: int | None = None
    own: _Expansion | None = None

    @property
    def holds(self) -> bool:
        """Whether it may print something after its last argument: a number, its label, what it was given."""
        return not self.defines and (self.own is not None or self.name in NUMBERED or self.name not in _HOLDS_NOTHING)

    @property
    def is_label(self) -> bool:
        """Whether what it prints may be kept until the next paragraph begins: a heading that runs into its text, the label
        of an item, the name of a theorem."""
        return self.name in ("item", "bibitem", "begin") or (self.name in LISTED and self.name != "caption")

    @property
    def goes_elsewhere(self) -> bool:
        """Whether the text it is given may be printed away from the text the call stands in, or not at all."""
        return self.name in NUMBERED or self.name in KEEPS or self.name not in SILENT


@dataclass(slots=True)
class _Open:
    """Something the code opened and has not closed: what closes it ("}", "]", "$", "$$", ")", "\\]", or an environment's
    name after "e:"), the place where it, or the call it is an argument of, began, whether it holds no text, whether it
    is set as mathematics, that call, where its text goes besides the page, for one whose text may be printed elsewhere
    what stood before it, for the argument of an own command its number and the number of its first atom, the home of what
    it holds (Atoms), and for an environment what the manuscript's definition of it puts in."""

    closes: str
    place: int
    mute: bool
    math: bool
    call: _Call | None = None
    also: tuple[Texts, ...] = ()
    around: frozenset[int] | None = None
    argument: int = 0
    first: int = 0
    home: int = 0
    own: _Expansion | None = None


@dataclass(slots=True)
class _Condition:
    """An \\if that is not closed: what stood before it, whether it is told where its test ends, and what each of its
    branches ended with, those that are over."""

    around: frozenset[int]
    is_told: bool
    ends: set[int] = field(default_factory=set)
    turned: bool = False  # whether it has an \\else


class _Stack:
    """What the code opened and has not closed, the innermost last. What a sign closes is found by what each entry closes
    with, so that thousands of groups that stay open cost nothing."""

    def __init__(self) -> None:
        """Nothing is open."""
        self._entries: list[_Open | None] = []  # None where a blank line ended a formula
        self._where: dict[str, list[int]] = {}  # by what closes them, the numbers of the entries, and of all the
        # environments by "e:"

    @property
    def top(self) -> _Open | None:
        """The innermost."""
        return self._entries[-1] if self._entries else None

    def push(self, entry: _Open) -> None:
        """Open entry."""
        for key in _keys_of(entry):
            self._where.setdefault(key, []).append(len(self._entries))
        self._entries.append(entry)

    def close(self, closes: str, walls: Iterable[str]) -> _Open | None:
        """Take the innermost entry that `closes` closes, and all it holds, away; None when there is none this side of
        walls, "e:" for any environment."""
        at = self._last(closes)
        if at < 0 or any(self._last(wall) > at for wall in walls):
            return None
        closed = self._entries[at]
        for entry in reversed(self._entries[at:]):
            for key in () if entry is None else _keys_of(entry):
                self._where[key].pop()
        del self._entries[at:]
        self._strip()
        return closed

    def end_formulas(self) -> None:
        """End the formulas in the text and on display; what was opened in them stays open."""
        for mark in ("$", "$$"):
            for at in self._where.pop(mark, ()):
                self._entries[at] = None
        self._strip()

    def clear(self) -> None:
        """Forget all that is open."""
        self._entries.clear()
        self._where.clear()

    def environments(self) -> Iterator[_Open]:
        """The environments that are open, but for those of an argument."""
        for at in self._where.get("e:", ()):
            if (entry := self._entries[at]) is not None and not entry.argument:
                yield entry

    def _last(self, key: str) -> int:
        """The number of the innermost entry of key, -1 when there is none."""
        found = self._where.get(key)
        return found[-1] if found else -1

    def _strip(self) -> None:
        """Let the last entry be one that is open."""
        while self._entries and self._entries[-1] is None:
            self._entries.pop()


def _keys_of(entry: _Open) -> tuple[str, ...]:
    """What entry is looked for by: what closes it, and for an environment that it is one."""
    return (entry.closes, "e:") if entry.closes.startswith("e:") else (entry.closes,)


@dataclass(frozen=True, slots=True)
class _Stored:
    """The place of a call whose text TeX may not have printed yet when it reads on, and whether a blank line leaves it
    so."""

    place: int
    lasts: bool


class Reader:
    """Reads code place by place and keeps what is open: `opened`, for each place, the first place of what closes there,
    and the atoms the code prints; `listed` are those of its headings and captions, `kept` those of what TeX prints under
    \\maketitle, and `moved` both, which the heads of the pages print too."""

    def __init__(self, templates: Templates, spent: Spent) -> None:
        """templates: what the manuscript's own commands and environments put in. spent: how much of it was, in all."""
        self.opened: list[int] = []
        self.printed: Texts = Texts()
        self.listed: Texts = Texts()
        self.kept: Texts = Texts()
        self.moved: Texts = Texts()
        self.lists: dict[str, list[int]] = {}
        self.heads: bool = False  # whether a command that writes to a list was read
        self.prints: list[bool] = []
        self.parts: list[tuple[int, Part]] = []  # of a definition: what stands before the atom of that number
        self._templates: Templates = templates
        self._spent: Spent = spent
        self._depth: int = 0  # how many environments deep the text is that is put in
        self._stack: _Stack = _Stack()
        self._call: _Call | None = None
        self._stored: _Stored | None = None
        self._loops: list[tuple[int, int]] = []
        self._conditions: list[_Condition] = []
        self._homes: int = 0  # how many lists of their own were opened (Atoms.homes)
        self._cut: bool = False  # whether the line before ends within a word
        # Where each sign, None until that is asked, and a closing bracket stand last in the code of the place that is read.
        self._last: dict[str, int] | None = None
        self._last_bracket: int = -1
        self._begun: bool = False  # whether the text has begun: a second \\begin{document} is a quoted one

    def template(self) -> tuple[Part, ...]:
        """What was read, one definition's text, as the parts a call puts in."""
        opened = list(self._stack.environments())
        waits = self._waiting()
        if waits is None:
            self._over()
        else:
            self.printed.cut(waits.start)
            while opened[-1].own is not waits:
                opened.pop()
        out: list[Part] = []
        parts = iter([*self.parts, (len(self.printed.texts) + 1, Lent(""))])
        at, part = next(parts)
        for number, text in enumerate([*self.printed.texts, None]):
            while at <= number:
                out.append(part)
                at, part = next(parts)
            if text is not None:
                out.append(Lent(text))
        for entry in opened:
            out.append(Begins(entry.closes[2:], is_told=waits is None or entry is not opened[-1]))
        return tuple(out)

    def _waiting(self) -> _Expansion | None:
        """What the environment puts in that the text of a definition ends with the \\begin of, where it takes arguments: a
        call of what is defined gives them. None when it ends otherwise."""
        own = None if self._call is None or self._call.name != "begin" else self._call.own
        if own is None or own.taken or not own.template.takes or (self.parts and self.parts[-1][0] >= own.start):
            return None
        return own

    def read(
        self, code: str, *, blank: bool = False, literal: bool = False, cut: bool = False, below: Sequence[str] = ()
    ) -> None:
        """Take the next place. blank: a blank line, which ends every formula and call; literal: a line printed as it is
        written; cut: its last word goes on in the next; below: the code of the next lines, looked at for the end of an
        option."""
        place = len(self.opened)
        # What a call left to print, TeX may print as it reads this place.
        self.opened.append(place if self._stored is None else min(place, self._stored.place))
        self.prints.append(False)
        code, was_cut, self._cut = code.lstrip() if self._cut else code, self._cut, cut
        if not was_cut:
            self._part()
        if literal:
            for word in words_in(code):
                self._print(place, folded(word))
                self._part()
            self._mark_printed(place, prints=bool(code.strip()))
            return
        if blank:
            self._over()
            self._stack.end_formulas()
            if self._stored is not None and not self._stored.lasts:
                self._stored = None
            return
        at = 0
        code = exponents_first(code)
        self._last, self._last_bracket = None, code.rfind("]")
        while not self._spent.is_over and (token := _TOKEN.match(code, at)) is not None:
            at = self._take(token, code, place, below)

    def _take(self, token: re.Match[str], code: str, place: int, below: Sequence[str]) -> int:
        """Take one token; where reading goes on."""
        kind = token.lastgroup
        if kind == "space":
            self._part()
            return token.end()
        if kind == "word":
            return self._command(token["word"], code, token.end(), place)
        if kind == "text":
            self._end_call()
            self._print(place, folded(token["text"].replace("\\-", "")), joined=True)
        elif kind in ("of", "bare", "accent"):
            self._end_call()
            letter = (token["of"] or token["bare"]) + ACCENTS[token["accent"]]
            self._print(place, folded(letter), joined=True)
        elif kind == "math":
            self._dollar(token["math"], place)
        elif kind == "sign":
            self._sign(token["sign"], place)
        elif self._call is not None and (overlay := _OVERLAY.match(code, token.start())) is not None:
            return overlay.end()
        else:
            self._mark(token["mark"], code, token.start(), place, below)
        return token.end()

    def _part(self) -> None:
        """Let a letter right here begin a word of its own."""
        self.printed.joins = self.listed.joins = self.kept.joins = self.moved.joins = False

    def _is_mute(self) -> bool:
        """Whether what is read is no text."""
        return (top := self._stack.top) is not None and top.mute

    def _is_math(self) -> bool:
        """Whether what is read is set as mathematics."""
        return (top := self._stack.top) is not None and top.math

    def _is_defining(self) -> bool:
        """Whether what is read is a definition."""
        return self._call is not None and self._call.defines > 0

    def _end_call(self) -> None:
        """What comes now is no argument: the call before it is over, but for \\def, whose text is still to come."""
        if not self._is_defining():
            self._over()

    def _over(self) -> None:
        """End the call before what comes now, and put in what is left of its text."""
        call, self._call = self._call, None
        if call is not None and call.own is not None:
            self._finish(call.own)

    def _store(self, call: _Call) -> None:
        """Note that call may print what it was given only as TeX reads on."""
        if self._is_mute():
            return
        if call.holds and (self._stored is None or call.place < self._stored.place or call.is_label):
            place = call.place if self._stored is None else min(call.place, self._stored.place)
            self._stored = _Stored(place, call.is_label)

    def _mark_printed(self, place: int, *, prints: bool = True) -> None:
        """Note whether something is printed at place: then what was still to be printed is."""
        if prints:
            self.prints[place] = True
            self._stored = None

    def _print(
        self,
        place: int,
        text: str,
        *,
        written: int | None = None,
        lent: bool = False,
        joined: bool = False,
        home: int | None = None,
    ) -> None:
        """Note what is printed at place (Texts.put). home: that of what is open when None."""
        if self._is_defining():
            return
        top = self._stack.top
        for also in top.also if text and top is not None else ():
            also.put(place, text, lent=lent, joined=joined)
        if top is None or not top.mute:
            self._mark_printed(place)
            home = (0 if top is None else top.home) if home is None else home
            self.printed.put(place, text, written=written, lent=lent, joined=joined, home=home)

    def _print_number(self, place: int, among: set[int]) -> int | None:
        """Note that a command prints at place a number, or a text, that no line holds; its atom, None when it prints
        nothing there. among: those it is one of, Texts.refers or Texts.counts."""
        atom = len(self.printed.texts)
        self._print(place, "")
        if len(self.printed.texts) == atom:
            return None
        among.add(atom)
        return atom

    def _open(
        self,
        closes: str,
        place: int,
        *,
        mute: bool = False,
        math: bool | None = None,
        call: _Call | None = None,
        elsewhere: bool = False,
    ) -> _Open:
        """Open something; math as around it when None. mute: it holds no text, wherever the text around it is printed too.
        elsewhere: what it holds may be printed elsewhere, or not."""
        above = self._stack.top
        entry = _Open(
            closes,
            place,
            mute or (above is not None and above.mute),
            (above is not None and above.math) if math is None else math,
            call,
            () if above is None or mute else above.also,
            self.printed.way_in() if elsewhere else None,
            first=len(self.printed.texts),
            home=0 if above is None else above.home,
        )
        self._stack.push(entry)
        return entry

    def _set_apart(self, entry: _Open, number: int | None = None, *, is_note: bool = False) -> None:
        """Let what entry holds be a list of its own on the page. number: the atom of the number it is printed with, that of
        a note in the text around it too."""
        self._homes += 1
        entry.home = self._homes
        if number is not None:
            self.printed.labels[number] = self._homes
            if not is_note:
                self.printed.homes[number] = self._homes

    def _close(self, closes: str, place: int, walls: tuple[str, ...] = ()) -> _Open | None:
        """Close the innermost thing that `closes` closes, and all it holds; None when there is none this side of walls."""
        entry = self._stack.close(closes, walls)
        if entry is not None:
            self.opened[place] = min(self.opened[place], entry.place)
            if entry.around is not None:
                self.printed.way_out(entry.around)
        return entry

    def _command(self, name: str, code: str, end: int, place: int) -> int:
        """Take a control word, whose name ends at end in code; where reading goes on."""
        if self._call is not None and self._call.defines:
            self._call.names = False
            return end
        if name in _NAMES_NEXT and (named := _NEXT.match(code, end)) is not None:
            self._end_call()
            self._print(place, folded(named[1]))
            return named.end()
        if name in _DEFINING and _NAME_FOLLOWS.match(code, end) is None:
            return end
        if name in _FOR_TEX and (given := _FOR_TEX[name].match(code, end)) is not None:
            return given.end()
        if name == "csname" and (named := _NAMED.match(code, end)) is not None:
            name, end = named[1], named.end()
        called, own = self._templates.command(name)
        if name.startswith("if") and _CONDITION.match(code, end - len(name) - 1) is not None:
            match own:
                case None | NotTaken():
                    return self._condition(called, code, end, place)
                case Template():
                    pass  # a command of the manuscript's whose name only begins like that of a condition
        if name in KNOWN and called != name:
            own = None
        else:
            name = called
        if name in TEXT_LETTERS and not self._is_math():
            self._end_call()
            self._print(place, folded(LETTERS[name]), joined=True)
            while code.startswith(" ", end):
                end += 1
            return end
        self._part()
        if name in ("begin", "end"):
            named = _ENVIRONMENT_NAME.match(code, end)
            if named is not None:
                self._over()
                self._environment(name == "begin", named[1].strip(), place)
                return named.end()
        self._over()
        if name in LETTERS or name in OPERATORS:
            self._print(place, folded(LETTERS.get(name, name)))
            return end
        if name in VERBATIM and (quoted := self._quoted(code, end)) is not None:
            for found in _WORD_OR_GIVEN.finditer(code, *quoted):
                word = found[0]
                if GIVEN < ord(word[0]) <= GIVEN + 9:
                    self._mark(word, code, end, place, ())
                else:
                    self._print(place, folded(word))
            self._mark_printed(place)
            return quoted[1] + 1
        self._begin_call(name, place, own)
        self._branch(name)
        return end

    def _condition(self, name: str, code: str, end: int, place: int) -> int:
        """Take an \\if, whose name ends at end in code; where reading goes on: behind its test, where that is told."""
        self._part()
        self._over()
        tested = test_end(name, code, end)
        self._conditions.append(_Condition(self.printed.way_in(), is_told=tested is not None))
        if tested is None:
            self._begin_call(name, place, None)
        return end if tested is None else tested

    def _branch(self, name: str) -> None:
        """Take the \\else or the end of a condition: TeX reads one of the branches between them, so that what stands behind
        one may be printed right behind what stood before it. Which TeX read is not known. Where the test of the \\if is
        not told, words of it may stand before the first branch: then no other is told to follow what stood before."""
        printed = self.printed
        if name in ("else", "or") and self._conditions:
            here = self._conditions[-1]
            here.ends |= printed.way_in()
            here.turned = here.turned or name == "else"
            printed.turn(here.around if here.is_told else ())
        elif name in ("fi", "repeat") and self._conditions:
            here = self._conditions.pop()
            printed.turn(here.ends if here.turned else here.ends | here.around)

    def _quoted(self, code: str, at: int) -> tuple[int, int] | None:
        """From where to where what a \\verb quotes stands in code, whose name ends at `at`; None when the sign behind it
        does not stand there again."""
        quotes = _QUOTES.match(code, at)
        if quotes is None:
            return None
        if self._last is None:
            self._last = {sign: number for number, sign in enumerate(code)}
        begins = quotes.end()
        return (begins, code.index(quotes[1], begins)) if self._last[quotes[1]] >= begins else None

    def _begin_call(self, name: str, place: int, own: Template | NotTaken | None) -> None:
        """Begin the call of a command, by what the tables of tex_words or its own definition say that it prints."""
        call = _Call(place, name, KEYS.get(name, 0))
        is_loose = False
        match own:
            case NotTaken():
                own, is_loose = None, True
                if name in KNOWN:
                    self._print(place, "")  # a command of LaTeX's that the manuscript may have made anew
            case Template() | None:
                pass
        if name in PRINTS_LIST:
            self.lists.setdefault(PRINTS_LIST[name], []).append(place)
        if name in KNOWN and own is not None:
            for part in own.parts:  # a command of LaTeX's that the manuscript made anew
                if text := text_of(part):
                    self._print(place, text, lent=True)
        if name == "loop":
            self._loops.append((place, len(self.printed.texts)))
        elif name == "repeat" and self._loops:
            self._again(*self._loops.pop(), place)
        elif name in _DEFINING:
            call.defines, call.names = _DEFINING[name], True
        elif name in PRINTS_ELSE:
            atom = self._print_number(place, self.printed.refers)
            if atom is not None and name in PICTURES and own is None and not is_loose:
                self.printed.pictures.add(atom)
            call.owed = ELSE_KEYS.get(name, 1)
        elif name in PRINTS_KEPT:
            self._print_kept(place)
        elif name in KNOWN:
            self.heads = self.heads or name in LISTED
            if name in KEEPS:
                self._print(place, "")
            elif name in NUMBERED:
                call.number = self._print_number(place, self.printed.counts)
        elif own is None or not (own.parts or own.takes):
            self._print_number(place, self.printed.refers if is_loose else set())
        else:
            self.heads = self.heads or own.heads
            call.own = _Expansion(own, place, len(self.printed.texts))
            self._go_on(call.own, place)
        if name in SETS_APART:
            for texts in (self.listed, self.kept, self.moved):
                texts.pieces.add(len(texts.texts))
        self._call = call
        self._store(call)

    def _print_kept(self, place: int) -> None:
        """Print here what was kept so far: the title, the authors. Within a text that is kept itself nothing is known of
        it."""
        self._print(place, "")
        top = self._stack.top
        if (top is not None and self.kept in top.also) or not self._spent.takes(len(self.kept.texts)):
            return
        for atom, text in enumerate(self.kept.texts):
            if atom in self.kept.pieces:
                self.printed.pieces.add(len(self.printed.texts))
                self._print(place, "")
            self._print(place, text, written=self.kept.written[atom], lent=self.kept.lent[atom])
        self.printed.pieces.add(len(self.printed.texts))
        self._print(place, "")

    def _again(self, begun: int, start: int, place: int) -> None:
        """Read the text of a \\loop, which began at the place begun and whose first atom has the number start, once more
        for each round that may follow."""
        self.opened[place] = min(self.opened[place], begun)
        end = len(self.printed.texts)
        top = self._stack.top
        copied = self.printed.copied(range(start, end))
        homes = {home for atom in copied for home in (atom.home, atom.labels)} - {0, 0 if top is None else top.home}
        for _ in range(min(ROUNDS_MAX, ROUND_ATOMS_MAX // max(1, end - start))):
            if not self._spent.takes(end - start):
                return
            fresh = dict[int, int]()  # by its number in the first round, that of each float and note in this one
            for home in homes:
                self._homes += 1
                fresh[home] = self._homes
            self._put_again(place, copied, fresh)

    def _put_again(self, place: int, copied: Iterable[_Copy], homes: Mapping[int, int]) -> None:
        """Print at place atoms that were printed elsewhere. homes: by their number there, the numbers that the lists of the
        page they are of have here, where that is another."""
        texts = self.printed
        for each in copied:
            atom = len(texts.texts)
            self._print(place, each.text, written=each.written, lent=each.lent, home=homes.get(each.home, each.home))
            if len(texts.texts) == atom:
                continue
            for held, among in (
                (each.refers, texts.refers),
                (each.pictures, texts.pictures),
                (each.counts, texts.counts),
            ):
                if held:
                    among.add(atom)
            if each.labels:
                texts.labels[atom] = homes.get(each.labels, each.labels)

    def _go_on(self, own: _Expansion, place: int) -> None:
        """Put in the parts of own's text that come before the next argument which is still to be read. A text that prints
        its arguments in another order waits for them all."""
        parts = own.template.parts
        while own.template.is_in_turn and own.done < len(parts):
            part = parts[own.done]
            if (_argument_of(part) or 0) > own.taken:
                return
            own.done += 1
            self._put_in(own, part, place)

    def _finish(self, own: _Expansion) -> None:
        """Put in what is left of own's text: no more arguments come."""
        place = len(self.opened) - 1
        parts = own.template.parts
        if own.template.is_in_turn:
            for part in parts[own.done :]:
                self._put_in(own, part, place)
            own.done = len(parts)
            return
        texts = self.printed
        if own.done or (self.parts and self.parts[-1][0] >= own.start):  # a definition's, whose arguments are to come
            return
        held = {number: texts.copied(atoms) for number, atoms in own.given.items()}
        texts.cut(own.start)
        count = sum(len(held.get(_argument_of(part) or 0, ())) for part in parts)
        if count - sum(map(len, held.values())) > CALL_ADDS_MAX:
            parts = (Lent(""),)
        for part in parts if self._spent.takes(count) else ():
            self._put_again(place, held.get(_argument_of(part) or 0, ()), {})
            self._put_in(own, part, place)
        own.done = len(parts)

    def _put_in(self, own: _Expansion, part: Part, place: int, within: frozenset[int] = _NO_ARGUMENTS) -> None:
        """Put in at place a part of the text of own that its arguments do not hold: what the definition prints itself, by
        the call, on whose first line it is asked for, or what stands for an argument that was not given. within: the
        arguments for which such a text is being put in; one that stands for itself is left out."""
        if not self._spent.takes(1):
            return
        match part:
            case Lent(text):
                self._print(place, text, written=own.place, lent=True)
            case Begins(name, is_told):
                self._put_in_begin(name, place, is_told)
            case Ends(name):
                self._end_told(name, place)
            case Given(number) if number > len(own.template.takes):
                self._print(place, "")  # an argument of the definition whose text this one stands in
            case Given(number):
                known = number in own.given or number in within
                for default in () if known else own.template.defaults.get(number, ()):
                    self._put_in(own, default, place, within | {number})
        self._part()

    def _environment(self, begins: bool, name: str, place: int) -> None:
        """Take the \\begin or the \\end of an environment that the text itself has."""
        own = None if name in SILENT_ENVIRONMENTS else self._templates.environment(name)
        if begins:
            self._begin(name, place, own)
        else:
            self._end(name, place, own)

    def _put_in_begin(self, name: str, place: int, is_told: bool) -> None:
        """Begin at a call an environment that the definition leaves open. is_told: as in Begins."""
        own = None
        if not is_told and self._depth < PUT_IN_DEPTH:
            own = self._templates.environment(name)
        self._depth += 1
        self._begin(name, place, own, is_told=is_told)
        self._depth -= 1

    def _begin(self, name: str, place: int, own: Template | NotTaken | None, *, is_told: bool = False) -> None:
        """Take the \\begin of an environment. own: what the manuscript's definition of it puts in. is_told: whether what it
        prints is told already."""
        match own:
            case NotTaken():
                own = None  # and it prints something, as one that is not the manuscript's does
            case Template() | None:
                pass
        math = _MATH_ENVIRONMENT.fullmatch(name) is not None
        bare = name.rstrip("*")
        if name == "document" and not self._begun:
            self._stack.clear()  # no group holds it: one still open is of a sign the preamble gave another meaning
            self._begun = True
        silent = bare in SILENT_ENVIRONMENTS or bare in UNPRINTED
        if not (math or silent or own or is_told):
            self._print(place, "")  # a theorem's name and number
        entry = self._open(
            f"e:{name}", place, mute=bare in UNPRINTED, math=True if math else None, elsewhere=bare in FLOATS
        )
        if bare in FLOATS:
            self._set_apart(entry)
        call = _Call(place, "begin", ENVIRONMENT_KEYS.get(name, 0))
        self._call = None
        if own is not None:
            call.own = entry.own = _Expansion(own, place, len(self.printed.texts))
            self._go_on(call.own, place)
            if self._call is not None and not own.takes:
                call = self._call  # what follows is for the environment the text ends with the \begin of
        if not silent and not math:
            self._stored = _Stored(place if self._stored is None else min(place, self._stored.place), lasts=True)
        self._call = call

    def _end(self, name: str, place: int, own: Template | NotTaken | None) -> None:
        """Take the \\end of an environment. own: what the manuscript's definition of it puts in."""
        match own:
            case NotTaken():
                self._print(place, "")
            case Template(ends=ends):
                ended = _Expansion(own, place, len(self.printed.texts))
                for part in ends:
                    self._put_in(ended, part, place)
            case None:
                pass
        if _MATH_ENVIRONMENT.fullmatch(name) and name.rstrip("*") not in SILENT_ENVIRONMENTS:
            self._print_number(place, self.printed.counts)  # an equation's
        self._end_told(name, place)

    def _end_told(self, name: str, place: int) -> None:
        """Close an environment, of which everything it prints is told."""
        if self._close(f"e:{name}", place) is None:
            self.parts.append((len(self.printed.texts), Ends(name)))

    def _dollar(self, mark: str, place: int) -> None:
        """Take the mark of a formula in the text, $, or on display, $$. Two in a row in a text's formula end it and begin
        the next."""
        self._end_call()
        self._part()
        walls = ("}", "e:")
        if mark == "$$" and self._close("$", place, walls) is not None:
            self._open("$", place, math=True)
        elif self._close(mark, place, walls) is None:
            self._open(mark, place, math=True)

    def _sign(self, sign: str, place: int) -> None:
        """Take a control symbol."""
        if sign == "/":
            return
        self._part()
        self._over()
        if sign == "\\":
            self._call = _Call(place, "\\")
            for texts in (self.listed, self.kept, self.moved):
                texts.pieces.add(len(texts.texts))
        if sign in ("(", "["):
            self._open(")" if sign == "(" else "\\]", place, math=True)
        elif sign in (")", "]"):
            self._close(")" if sign == ")" else "\\]", place)
        elif sign == "\\" and self._is_math():
            self._print_number(place, self.printed.counts)  # that of the row it ends
        elif sign not in "\\ ,;:!-":
            self._mark_printed(place)

    def _mark(self, mark: str, code: str, at: int, place: int, below: Sequence[str]) -> None:
        """Take a brace, a bracket, or any other character that is no letter."""
        call = self._call
        if mark == "{":
            self._begin_group(call, place)
            return
        if mark == "}":
            if call is not None and call.own is not None:
                self._over()
            group = self._close("}", place, ("e:",))
            self._call = None
            if group is not None and group.call is not None:
                self._end_group(group, group.call, place)
            return
        if GIVEN < ord(mark) <= GIVEN + 9:
            self._end_call()
            if not self._is_mute():
                self.parts.append((len(self.printed.texts), Given(ord(mark) - GIVEN)))
            self._part()
            return
        self._part()
        if mark == "[" and call is not None and self._is_option(call, at, below):
            self._begin_option(call, _is_silent_option(call.name, code, at))
        elif mark == "]" and (option := self._close("]", place, ("}", "e:"))) is not None:
            if option.call is not None:
                self._end_group(option, option.call, place)
        else:
            self._end_call()
            if (
                mark == "="
                and (top := self._stack.top) is not None
                and not top.math
                and _KEY_FOLLOWS.match(code, at) is not None
            ):
                self.printed.pass_over()
            if mark not in "&~#":
                self._mark_printed(place, prints=not self._is_mute())

    def _begin_group(self, call: _Call | None, place: int) -> None:
        """Open a group in braces, the next argument of call when there is one."""
        if call is None:
            self._open("}", place)
            return
        if call.argued:
            self._part()
        own, argument = call.own, 0
        if own is not None:
            takes = own.template.takes
            while own.taken < len(takes) and takes[own.taken] == "o":
                own.taken += 1  # an argument in brackets that was not given
                self._go_on(own, place)
            if own.taken >= len(takes):  # all were given: a group of the text's own
                self._over()
                self._open("}", place)
                return
            own.taken += 1
            argument = own.taken
        silent = call.defines > 0 or call.owed > 0 or (own is not None and not own.template.prints(argument))
        entry = self._open("}", call.place, mute=silent, call=call, elsewhere=call.goes_elsewhere)
        entry.argument = argument
        if call.name in LISTS_APART and call.groups == LISTED.get(call.name, 0):
            self._set_apart(entry, call.number, is_note=call.name.startswith("footnote"))
        self._send(entry, call, listed=call.groups == LISTED.get(call.name))
        call.owed, call.argued, call.groups = max(0, call.owed - 1), True, call.groups + 1
        self._call = None

    def _begin_option(self, call: _Call, silent: bool) -> None:
        """Open the option in brackets of call."""
        own, argument = call.own, 0
        if own is not None:
            own.taken += 1
            argument = own.taken
            silent = not own.template.prints(argument)
        silent = silent or call.defines > 0
        if call.name in KEYS_IN_OPTION:
            call.owed = 0
        entry = self._open("]", call.place, mute=silent, call=call, elsewhere=call.goes_elsewhere)
        entry.argument = argument
        self._send(entry, call, listed=call.name in LISTED)
        self._call = None

    def _send(self, entry: _Open, call: _Call, *, listed: bool) -> None:
        """Let what the argument entry of call holds go where TeX keeps it too."""
        listed = listed or (call.own is not None and call.own.template.heads)
        also = [
            texts
            for texts, goes in (
                (self.listed, listed),
                (self.kept, call.name in KEEPS),
                (self.moved, listed or call.name in KEEPS),
            )
            if goes and not any(texts is known for known in entry.also)
        ]
        for texts in also:
            texts.pieces.add(len(texts.texts))
        entry.also = (*entry.also, *also)

    def _end_group(self, group: _Open, call: _Call, place: int) -> None:
        """Go on with call, whose argument group ends here."""
        self._call = call
        if call.defines and group.closes == "}":
            if call.names:
                call.names = False
            elif call.defines == 1:
                self._call = None
            else:
                call.defines -= 1
            return
        if call.own is not None:
            call.own.given[group.argument] = range(group.first, len(self.printed.texts))
            self._go_on(call.own, place)
            if call.own.taken >= len(call.own.template.takes):
                self._over()
        self._store(call)

    def _is_option(self, call: _Call, at: int, below: Sequence[str]) -> bool:
        """Whether the bracket at `at` in the code that is read opens an option of call: one that closes before a blank line and within
        the lines below, in a formula only after a command that takes one, and after one of the manuscript's own only
        where its definition has one."""
        if call.own is not None:
            takes = call.own.template.takes
            return takes[call.own.taken : call.own.taken + 1] == "o"
        if self._is_math() and call.name not in _OPTION_IN_MATH:
            return False
        if at < self._last_bracket:
            return True
        for line in below:
            if "]" in line:
                return True
            if not line.strip():
                return False
        return False


def _is_silent_option(name: str, code: str, at: int) -> bool:
    """Whether the option in brackets at `at` in code, of the command \\name, prints nothing for sure: a class's, a short
    title, an image's size or where a float may go. A theorem's name, an axis's labels and a citation's note may print."""
    if name in PRINTS_ELSE:
        return "cite" not in name.lower()
    known = name != "item" and name != "begin" and (name in KNOWN or name == "\\")
    return known or _FLOAT_PLACES.match(code, at) is not None


def _argument_end(groups: Groups, at: int) -> int | None:
    """Where the argument that begins at `at` in the code of groups ends: a group, a command or one character; None when it
    does not end there."""
    code = groups.text
    at = _past_space(code, at)
    if at >= len(code):
        return None
    if code[at] == "{":
        return groups.end(at)
    command = _CONTROL_SEQUENCE.match(code, at)
    return at + 1 if command is None else command.end()


def _past_space(code: str, at: int) -> int:
    """Where the space that may stand at `at` in code ends."""
    space = _SPACE.match(code, at)
    return at if space is None else space.end()


def exponents_first(code: str) -> str:
    """code with the exponent of a letter before its index: TeX prints them in this order, whichever is written first. What
    stands behind an index that does not end in code is left as it is."""
    if "^" not in code or "_" not in code:
        return code
    groups = Groups(code)
    out: list[str] = []
    waiting = [
        (0, len(code), 0)
    ]  # stretches of code, the next one last, and where the next index is looked for in each
    while waiting:
        start, end, since = waiting.pop()
        at = code.find("_", since, end)
        index_end = _argument_end(groups, at + 1) if at >= 0 else None
        if index_end is None:
            out.append(code[start:end])
            if at >= 0:
                out += (code[first:last] for first, last, _ in reversed(waiting))
                break
            continue
        powers: list[tuple[int, int]] = []
        done = index_end
        while (power := _past_space(code, done)) < end and code[power] == "^":
            power_end = _argument_end(groups, power + 1)
            if power_end is None or power_end > end:
                break
            powers.append((power, power_end))
            done = power_end
        if not powers:
            waiting.append((start, end, at + 1))
            continue
        out.append(code[start:at])
        waiting += (done, end, done), (at, index_end, at + 1)
        waiting += ((first, last, first + 1) for first, last in reversed(powers))
    return "".join(out)
