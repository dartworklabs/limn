"""The lines of a LaTeX manuscript in the order TeX reads them, and what each line may print.

TeX reads a file from its first line to its last, and a file named by \\input between two lines of the one that names it.
ReadingOrder lays the inputs of a build out as one row of places in that order, so that "read before" is "a smaller
place" across files. For a place it tells where the group, the formula, the environment or the call that closes there was
opened, where its paragraph starts, and the words and letters its code sets (docs/adr/0107-lines-by-reading-order.md).

What of a line is code is told by tex_code, what the manuscript defines by tex_macros, and what the code prints by
tex_reader.
"""

import re
import unicodedata
from bisect import bisect_right
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import PurePath

from limn.platform.copied_files import SourceLines
from limn.platform.tex_code import OPTION, Code, code_of, quoting
from limn.platform.tex_macros import Definition, Definitions, NotTaken, definitions
from limn.platform.tex_meanings import Meanings, Read
from limn.platform.tex_reader import KNOWN, Atoms, Lent, Part, Reader, Spent, Template, Texts, text_of
from limn.platform.tex_words import LISTS

MACRO_DEPTH = 4  # how deep a macro's text may call other macros and still be put in
MACRO_PARTS_MAX = 400  # the words of one macro's text that are put in at a call
OPTION_LINES_MAX = 6  # the lines an option in brackets may go on for: a bracket that closes later is text
NESTED_INPUTS_MAX = 40
LETTERS_PER_WORD = 5  # how the reading of a text again is counted among the words that are put in
_UNREAD = (".sty", ".cls", ".clo", ".def")  # the endings of files that only define

_INPUT = re.compile(
    r"\\(?:input|include|subfile|subfileinclude|InputIfFileExists)(?![A-Za-z@])\s*(?:\{([^{}]*)\}|([^\s{}\\]+))"
    r"|\\(?:sub)?(?:import|includefrom|inputfrom)\*?\s*\{([^{}]*)\}\s*\{([^{}]*)\}"
    r"|\\(bibliography|printbibliography)(?![A-Za-z@])(?:\s*" + OPTION + r")?(?:\s*\{[^{}]*\})?"
)
# What asks for a package or, by its first group, for a class.
_ASKS = re.compile(
    r"\\(?:usepackage|(documentclass|LoadClass(?:WithOptions)?)|RequirePackage(?:WithOptions)?)(?![A-Za-z@])\s*(?:"
    + OPTION
    + r"\s*)?\{([^{}]*)\}"
)
_LINE_END = re.compile(r"\n")


@dataclass(slots=True)
class _Layout:
    """The places while they are laid out: of each, the input, the line, its code, and whether it stands alone (not
    followed in one run by the place after it, which is another file's that nothing names). `named`: for each input that a
    line names, that line's input, the line and where in its code the name stands."""

    tags: list[int] = field(default_factory=list)
    lines: list[int] = field(default_factory=list)
    code: list[str] = field(default_factory=list)
    blank: list[bool] = field(default_factory=list)
    literal: list[bool] = field(default_factory=list)
    goes_on: list[bool] = field(default_factory=list)
    stretch: list[int] = field(default_factory=list)
    first: dict[tuple[int, int], int] = field(default_factory=dict)
    last: dict[tuple[int, int], int] = field(default_factory=dict)
    named: dict[int, tuple[int, int, int]] = field(default_factory=dict)

    def put(self, tag: int, line: int, code: str, *, blank: bool, literal: bool, goes_on: bool, stretch: int) -> None:
        """Add a place."""
        at = len(self.lines)
        self.first.setdefault((tag, line), at)
        self.last[tag, line] = at
        self.tags.append(tag)
        self.lines.append(line)
        self.code.append(code)
        self.blank.append(blank)
        self.literal.append(literal)
        self.goes_on.append(goes_on)
        self.stretch.append(stretch)


def _tail(name: str) -> tuple[str, ...]:
    """The parts of a path as inputs are compared by: without "." parts, ".tex" left off, letters composed."""
    parts = tuple(
        part for part in _composed(name).strip().strip('"').replace("\\", "/").split("/") if part not in ("", ".")
    )
    if not parts:
        return ()
    return (*parts[:-1], parts[-1].removesuffix(".tex"))


@dataclass(frozen=True, slots=True)
class ReadingOrder:
    """The places of a build's inputs in the order TeX read them (reading_order). A place is a number; what no place is
    known for is None. `opened[p]` is the first place of what closes on p, `starts[p]` the first place a text can stand at
    that is in one paragraph with p's, `stretch[p]` the run of places p is in: two places compare only within one.
    `prints[p]` tells whether p's code may print anything, a sign or a mark too. `listed` are the words of its headings
    and captions, which a table of contents or a list of figures prints again, `moved` those and what else TeX keeps and
    prints elsewhere, in a title or in the heads of the pages, and `lists` the places of the commands that print a list, by the ending of the file TeX reads it
    from. `begins`: where the text begins, None when no \\begin{document} was read. `literal[p]`: whether p's
    line is printed as it is written, each in a row of its own. `source`: the files as they are written. `is_whole`: False
    for a manuscript that puts in more than is read (tex_reader.Spent), whose words are not told."""

    tags: tuple[int, ...]
    lines: tuple[int, ...]
    stretch: tuple[int, ...]
    opened: tuple[int, ...]
    starts: tuple[int, ...]
    prints: tuple[bool, ...]
    atoms: Atoms
    listed: Atoms
    moved: Atoms
    begins: int | None
    literal: tuple[bool, ...]
    lists: Mapping[str, Sequence[int]]
    source: SourceLines
    _first: Mapping[tuple[int, int], int]
    _last: Mapping[tuple[int, int], int]
    is_whole: bool = True

    def first(self, tag: int, line: int) -> int | None:
        """The place where input tag's line starts to be read."""
        return self._first.get((tag, line))

    def last(self, tag: int, line: int) -> int | None:
        """The place where it is read to its end: after the files it names."""
        return self._last.get((tag, line))

    def named(self, places: Iterable[int]) -> tuple[tuple[int, int], ...]:
        """The input and the line of each place, each once."""
        return tuple(dict.fromkeys((self.tags[place], self.lines[place]) for place in places))

    def reader(self, tag: int, inner: int) -> int | None:
        """The line of input tag at which it read the input inner, itself or through another; None when it did not."""
        read = next((place for place, one in enumerate(self.tags) if one == inner), None)
        if read is None:
            return None
        named = next((place for place in range(read, -1, -1) if self.tags[place] == tag), None)
        if named is None or (last := self.last(tag, self.lines[named])) is None or last < read:
            return None
        return self.lines[named]


def _laid_out(codes: Mapping[int, Code], names: Mapping[int, str]) -> _Layout:
    """The places of the inputs codes holds: the first of them and the files its lines name, each at the line that names
    it, then every input no line was found to name, a stretch of its own. A file read twice is two inputs, taken in the
    order TeX opened them."""
    layout = _Layout()
    waiting = sorted(codes)
    stretch = 0

    def named(argument: str) -> int | None:
        """The next input not laid out yet that argument names."""
        tail = _tail(argument)
        return next((tag for tag in waiting if tail and _tail(names[tag])[-len(tail) :] == tail), None)

    def put(tag: int, depth: int) -> None:
        code = codes[tag]
        lines = zip(code.lines, code.blank, code.literal, code.goes_on, strict=True)
        for number, (text, blank, literal, goes_on) in enumerate(lines, 1):
            at = 0
            for call in () if literal or depth >= NESTED_INPUTS_MAX or "\\" not in text else _INPUT.finditer(text):
                if call[5]:
                    child = next((tag for tag in waiting if names[tag].endswith(".bbl")), None)
                else:
                    child = named(f"{call[3]}/{call[4]}" if call[3] is not None else call[1] or call[2] or "")
                if child is None:
                    continue
                waiting.remove(child)
                layout.named[child] = tag, number, call.start()
                layout.put(
                    tag, number, text[at : call.end()], blank=False, literal=False, goes_on=False, stretch=stretch
                )
                put(child, depth + 1)
                at = call.end()
            layout.put(
                tag, number, text[at:], blank=blank and not at, literal=literal, goes_on=goes_on, stretch=stretch
            )

    while waiting:
        put(waiting.pop(0), 0)
        stretch += 1
    _read_whole(layout)
    return layout


def _read_whole(layout: _Layout) -> None:
    """Let the line that opens a literal environment be read to that environment's end: TeX may set all of it with the
    line it began at."""
    for place, literal in enumerate(layout.literal):
        if literal and not layout.literal[place - 1]:
            end = place
            while end < len(layout.lines) and layout.literal[end]:
                end += 1
            layout.last[layout.tags[place - 1], layout.lines[place - 1]] = min(end, len(layout.lines) - 1)


class _Source:
    """Where TeX reads the code of a manuscript's files: those that are laid out, and those that only define, each at the
    line that asks for it."""

    def __init__(self, codes: Mapping[int, Code], names: Mapping[int, str], layout: _Layout) -> None:
        """codes: the files by the number of the input; names: how the build called them."""
        self._layout: _Layout = layout
        self._names: Mapping[int, str] = names
        self._texts: Mapping[int, str] = {
            tag: "\n".join("" if literal else line for line, literal in zip(code.lines, code.literal, strict=True))
            for tag, code in codes.items()
        }
        self._defined: Mapping[int, Definitions] = {tag: definitions(text) for tag, text in self._texts.items()}
        self._begins: Mapping[int, Sequence[int]] = {
            tag: [0, *(found.end() for found in _LINE_END.finditer(text))] for tag, text in self._texts.items()
        }
        self._places: dict[tuple[int, int], list[int]] = {}  # by input and line
        for place, line in enumerate(zip(layout.tags, layout.lines, strict=True)):
            self._places.setdefault(line, []).append(place)
        # By input what asks for it: another input and where in its code. What nothing asks for may be read anywhere.
        self._asked: dict[int, tuple[int, int]] = {
            tag: (by, self._begins[by][line - 1] + at) for tag, (by, line, at) in layout.named.items()
        }
        laid_out = [tag for tag in sorted(codes) if (tag, 1) in layout.first]
        self._ask(laid_out, {tag: names[tag] for tag in sorted(codes) if (tag, 1) not in layout.first})

    def _ask(self, asking: list[int], waiting: dict[int, str]) -> None:
        """Find what of asking, and of the files these ask for, asks for each of the files waiting, by its name."""
        for by in asking:
            for found in _ASKS.finditer(self._texts[by]) if waiting else ():
                for asked in found[2].split(","):
                    tail = _tail(asked.strip() + (".cls" if found[1] else ".sty"))
                    tag = next((tag for tag, name in waiting.items() if _tail(name)[-len(tail) :] == tail), None)
                    if tag is not None:
                        del waiting[tag]
                        self._asked[tag] = by, found.start()
                        asking.append(tag)

    def _place(self, tag: int, at: int) -> int:
        """The place where the sign at `at` of an input's code is read: of one that only defines, that of the line that
        asks for it."""
        while (tag, 1) not in self._layout.first:
            tag, at = self._asked[tag]
        line = bisect_right(self._begins[tag], at)
        pieces = self._places[tag, line]
        column = at - self._begins[tag][line - 1]
        for place in pieces[:-1]:
            column -= len(self._layout.code[place])
            if column < 0:
                return place
        return pieces[-1]

    def files(self) -> Iterator[tuple[Definitions, Read]]:
        """What each file defines and where it is read, in the order TeX opened them. One that no line asks for may be
        read anywhere, and one asked for in a group or a condition not at all. A file that is opened again, and no line
        asks for that, is one that a listing prints."""
        root = min((tag for tag in self._defined if (tag, 1) in self._layout.first), default=None)
        opened = set[str]()
        for tag, defined in sorted(self._defined.items()):
            if self._names[tag] in opened and tag not in self._asked:
                continue
            opened.add(self._names[tag])
            is_loose, by = False, tag
            while by in self._asked:
                by, at = self._asked[by]
                is_loose = is_loose or self._defined[by].is_loose(at)
            if by == root:
                yield defined, Read(partial(self._place, tag), is_loose)
            else:
                yield defined, Read(lambda _: -1, is_loose=True)


class _Own:
    """The manuscript's own commands and environments by name, and what a call of each puts in (tex_reader.Template) at the
    place that is read, worked out when first asked."""

    def __init__(self, files: Sequence[tuple[Definitions, Read]], spent: Spent) -> None:
        """files: what the files define and where they are read. spent: how much of their texts was put in."""
        self._spent: Spent = spent
        self._means: Meanings = Meanings(files)
        self._known: dict[tuple[Definition, tuple[int, int] | None], Template | None] = {}
        self._varies: bool = False  # whether the text that is read holds a name that means something else elsewhere
        self._depth: int = 0

    def move_to(self, place: int) -> None:
        """Go to the place that is read."""
        self._means.move_to(place)

    def command(self, name: str) -> tuple[str, Template | NotTaken | None]:
        """The command that \\name is here, itself or the one that \\let made it the same as, and what a call of it puts in;
        None when the manuscript does not define it or it calls others too deep."""
        self._varies = self._varies or self._means.varies(name, is_environment=False)
        called, definition = self._means.command(name)
        match definition:
            case Definition(code=code):  # a heading made by LaTeX's own means is LaTeX's
                return called, None if called in KNOWN and "\\@" in code else self._read(definition)
            case NotTaken() | None:
                return called, definition

    def environment(self, name: str) -> Template | NotTaken | None:
        """The same of an environment."""
        self._varies = self._varies or self._means.varies(name, is_environment=True)
        definition = self._means.environment(name)
        match definition:
            case Definition():
                return self._read(definition)
            case NotTaken() | None:
                return definition

    def _read(self, definition: Definition) -> Template | None:
        """definition as a call puts it in. A text that holds a name of several meanings is read anew where one of them
        changes."""
        for key in ((definition, None), (definition, self._means.now)):
            if key in self._known:
                self._varies = self._varies or key[1] is not None
                return self._known[key]
        if self._depth >= MACRO_DEPTH:
            return None
        key = definition, self._means.now
        self._known[key] = None  # one that calls itself puts in nothing more
        around, self._varies = self._varies, False
        self._depth += 1
        begins, heads = self._parts(definition.code)
        ends, _ = self._parts(definition.ends)
        defaults = {number: self._parts(code)[0] for number, code in definition.defaults}
        self._depth -= 1
        known = Template(begins, ends, definition.takes, heads, defaults)
        del self._known[key]
        if self._varies:
            self._known[key] = known
            self._spent.takes(1 + len(definition.code) // LETTERS_PER_WORD)
        else:
            self._known[definition, None] = known
        self._varies = self._varies or around
        return known

    def _parts(self, code: str) -> tuple[tuple[Part, ...], bool]:
        """What the text of a definition puts in, and whether it makes a heading."""
        reader = Reader(self, self._spent)
        reader.read(code)
        parts = reader.template()
        if len(parts) > MACRO_PARTS_MAX:
            parts = Lent(""), *(part for part in parts if text_of(part) is None)
        return parts, reader.heads


def _starts(layout: _Layout, opened: Sequence[int]) -> list[int]:
    """For each place, the first place a text can stand at that is in one paragraph with a text there: up to the blank
    line above, passing over what closes on the way whole. For a blank line, which ends a paragraph, that paragraph's."""
    starts: list[int] = []
    for place, blank in enumerate(layout.blank):
        above = place > 0 and layout.stretch[place - 1] == layout.stretch[place]
        if opened[place] < place:
            starts.append(starts[opened[place]])
        elif above and (blank or not layout.blank[place - 1]):
            starts.append(starts[place - 1])
        else:
            starts.append(place)
    return starts


def _composed(text: str) -> str:
    """text with a letter and the marks typed behind it as one letter (NFC): a word would end at each mark, which is how a
    Mac writes what is copied from a PDF or a file's name."""
    return unicodedata.normalize("NFC", text)


def reading_order(names: Mapping[int, str], read: Callable[[str], Sequence[str] | None]) -> ReadingOrder:
    """The reading order of a build whose inputs, by the number TeX gave each as it opened them, are names; read answers a
    file's lines as that build read them, None for a file that is not the manuscript's own (a class, a font). The file of a
    table of contents or another list is never one, also where the manuscript's folder holds it: every build writes it."""
    texts = {
        tag: [_composed(line) for line in lines]
        for tag, name in names.items()
        if PurePath(name).suffix not in LISTS and (lines := read(name)) is not None
    }
    how = quoting(texts[tag] for tag in sorted(texts))
    files = {tag: code_of(texts[tag], how) for tag in sorted(texts)}
    layout = _laid_out({tag: code for tag, code in files.items() if not names[tag].endswith(_UNREAD)}, names)
    spent = Spent()
    own = _Own([*_Source(files, names, layout).files()], spent)
    reader = Reader(own, spent)
    for place, code in enumerate(layout.code):
        own.move_to(place)
        below = layout.code[place + 1 : place + OPTION_LINES_MAX]
        blank, literal, cut = layout.blank[place], layout.literal[place], layout.goes_on[place]
        reader.read(code, blank=blank, literal=literal, cut=cut, below=below)
    atoms, listed, moved = (
        (Texts() if spent.is_over else texts).atoms() for texts in (reader.printed, reader.listed, reader.moved)
    )
    return ReadingOrder(
        tags=tuple(layout.tags),
        lines=tuple(layout.lines),
        stretch=tuple(layout.stretch),
        opened=tuple(reader.opened),
        starts=tuple(_starts(layout, reader.opened)),
        prints=tuple(reader.prints),
        atoms=atoms,
        listed=listed,
        moved=moved,
        begins=next((place for place, code in enumerate(layout.code) if "\\begin{document}" in code), None),
        literal=tuple(layout.literal),
        lists=reader.lists,
        source=SourceLines(
            {tag: texts[tag] for tag in sorted(texts)},
            again=frozenset(texts) - {*{names[tag]: tag for tag in sorted(texts, reverse=True)}.values()},
        ),
        _first=layout.first,
        _last=layout.last,
        is_whole=not spent.is_over,
    )
