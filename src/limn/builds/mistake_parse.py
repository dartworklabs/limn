"""Where in the manuscript the mistake behind an error is, from what the tools said and the sources they read.

TeX names the line it had come to when it gave up. For a brace, a dollar sign or an environment that nothing closes
that is the end of the paragraph, of the file or of the whole document; for an unknown command in a macro it is where
the macro is used; for a package it is the next line, or a line of the package. An answer that points there sends a
person to a line without a fault. So the place is moved to the mistake wherever the sources prove one, and is TeX's
own everywhere else (docs/handbook/build-sync.md §오류의 자리).
"""

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from functools import cached_property
from posixpath import basename, join, normpath, splitext
from typing import NamedTuple, final

from limn.builds.tex_log_parse import ERRORS_MAX, MESSAGE_MAX, LoggedError
from limn.builds.values import LatexError
from limn.platform.tex_code import Code, code_of, quoting


class Place(NamedTuple):
    """A file of the manuscript, by its path below the build root, and a line of it."""

    file: str
    line: int


class _Opened(NamedTuple):
    """Something a source opens: a brace (name "{") or an environment (its name), at a column of a line."""

    name: str
    line: int
    column: int


_EDGE = re.compile(r"\\(?P<way>begin|end)\s*\{(?P<name>[^{}]*)\}|\\.|(?P<sign>[{}])")
_UNMASKED = {0xE000 + ord(sign): sign for sign in "\\%{}$[]&~#^_"}  # what limn.platform.tex_code puts for a quoted sign


@final
class Manuscript:
    """The sources a build read, as its tools name them.

    files: the lines of each text file, by its path below the build root. folder: the folder the tools ran in, and root
    the build root, both as the tools spell an absolute path. main: the main file's path below the build root. made:
    the lines of files the tools themselves made in folder, by name (a .bbl)."""

    def __init__(
        self,
        files: Mapping[str, Sequence[str]],
        main: str = "",
        roots: Sequence[str] = (),
        folder: str = "",
        made: Mapping[str, Sequence[str]] | None = None,
    ) -> None:
        """roots: the spellings of the build root; folder: the folder the tools ran in, below the build root."""
        self.files = files
        self.main = main
        self.made = made or {}
        self._roots = roots
        self._folder = folder

    def named(self, name: str | None) -> str | None:
        """The path below the build root of the file a tool names so; None for one that is not the manuscript's."""
        if name is None:
            return None
        rel = normpath(join(self._folder, name))
        for root in self._roots:
            if rel.startswith(root + "/"):
                rel = rel[len(root) + 1 :]
        return rel if rel in self.files else None

    @cached_property
    def codes(self) -> Mapping[str, Code]:
        """The files TeX reads, as TeX reads them: without comments, and with what is quoted masked."""
        tex = {rel: lines for rel, lines in self.files.items() if not rel.lower().endswith(".bib")}
        how = quoting(tex.values())
        return {rel: code_of(lines, how) for rel, lines in tex.items()}

    def line(self, place: Place) -> str:
        """The code of a line, "" when there is none."""
        code = self.codes.get(place.file)
        return code.lines[place.line - 1] if code is not None and 0 < place.line <= len(code.lines) else ""

    def open_at(self, file: str, line: int, column: int = 0) -> list[_Opened]:
        """What file has opened and not closed before a column of a line (from 1), the outermost first. The line is one of
        the file's."""
        return self._opened(file, line, column)[0]

    def unclosed(self, file: str) -> list[_Opened]:
        """What file opens and closes nowhere: neither below nor before the end of what it stands in."""
        lines = self.codes[file].lines
        opened, dropped = self._opened(file, len(lines), len(lines[-1])) if lines else ([], [])
        return [*dropped, *(part for part in opened if part.name != "document")]

    def _opened(self, file: str, line: int, column: int) -> tuple[list[_Opened], list[_Opened]]:
        """What is open before a column of a line, and what stood open when something around it was closed."""
        opened: list[_Opened] = []
        dropped: list[_Opened] = []
        code = self.codes[file]
        for n, text in enumerate(code.lines[:line], 1):
            if code.literal[n - 1]:
                continue
            for edge in _EDGE.finditer(text, 0, column if n == line else len(text)):
                if edge["sign"] == "{":
                    opened.append(_Opened("{", n, edge.start()))
                elif edge["way"] == "begin":
                    opened.append(_Opened(edge["name"].strip(), n, edge.start()))
                elif edge["sign"] or edge["way"]:
                    dropped += _close(opened, edge["name"].strip() if edge["way"] else "{")
        return opened, dropped

    def places(self, pattern: re.Pattern[str], files: Iterable[str] | None = None) -> Iterator[tuple[Place, str]]:
        """Each line of the files (None: all) that pattern is found in, with its text."""
        for file in self.files if files is None else files:
            code = self.codes.get(file)
            for n, text in enumerate(code.lines if code is not None else self.files[file], 1):
                if pattern.search(text) is not None:
                    yield Place(file, n), text


def _close(opened: list[_Opened], name: str) -> list[_Opened]:
    """Take the last thing of this name that is open, and what was opened in it, from opened; the latter is the answer.
    An \\end closes nothing around the brace it stands in: to TeX it is part of an argument there, or a mistake."""
    for k in range(len(opened) - 1, -1, -1):
        if opened[k].name == name:
            inside = opened[k + 1 :]
            del opened[k:]
            return inside
        if opened[k].name == "{":
            break
    return []


def _only(places: Iterable[Place]) -> Place | None:
    """The one place there is; None when there is none or a choice."""
    found = set(places)
    return found.pop() if len(found) == 1 else None


def mistakes(errors: Sequence[LoggedError], manuscript: Manuscript) -> list[LatexError]:
    """The errors as the build answers them: the line to look at, None when none is known, and the tool's own words. The
    words begin with the file and ": " when that is not the main file."""
    out: list[LatexError] = []
    for error in errors:
        file, line = _found(error, manuscript)
        said = error.message if file is None or file == manuscript.main else f"{file}: {error.message}"
        out.append({"line": line, "msg": said[:MESSAGE_MAX]})
    return out


def _found(error: LoggedError, manuscript: Manuscript) -> tuple[str | None, int | None]:
    """The file and the line to name for an error."""
    file = manuscript.named(error.file)
    at = _line_of(file, error.line, manuscript) if file is not None and error.line is not None else None
    if at is not None:
        at = _read_before(error, at, manuscript) or at
    for rule in _RULES:
        place = rule(error, at, manuscript)
        if place is not None:
            return place
    if at is not None and error.message.startswith("File ended"):
        return at.file, None  # the line that reads the file, or the document's last: neither has the mistake
    if at is not None or error.file is None:
        return at if at is not None else (None, error.line)
    return file or basename(error.file), None  # a line of a file that is not the manuscript's helps nobody


def _line_of(file: str, line: int, manuscript: Manuscript) -> Place | None:
    """The line a tool names of a file, the last one for a tool that had read the whole file and names the line after it.
    None for line 0, and for a line further down of a file that became shorter since the tool read it."""
    last = len(manuscript.files[file])
    return Place(file, min(line, last)) if last and 0 < line <= last + 1 else None


def _spot(shown: str, ahead: str, lines: Sequence[str], first: int, last: int) -> int | None:
    """The line, from first to last, in which TeX stopped: where the longest end of what it shows as read stands. When the
    lines have that more than once, or it is short, what TeX shows as coming next has to follow it."""
    text = _plain(shown).removeprefix("...").casefold()
    following = _plain(ahead).removesuffix("\\ETC.").removesuffix("...").casefold()[:_ALIKE]
    parts = [(n, _plain(lines[n - 1]).casefold()) for n in range(first, min(last, len(lines)) + 1)]
    source = "".join(part for _n, part in parts)
    for length in range(len(text), 0 if text else -1, -1):
        end = text[len(text) - length :]
        if end not in source:
            continue
        stops = _stops(source, end, following)
        if len(stops) != 1:
            return None
        reached = 0
        for n, part in parts:
            reached += len(part)
            if reached >= max(stops[0], 1):
                return n
    return None


_SPOTTED = 6  # letters and signs that tell one spot of a paragraph or an environment from the others


def _stops(source: str, end: str, following: str) -> list[int]:
    """Where in source the text end is over and as much of following as anywhere begins; nowhere when both together are
    too short to tell."""
    for length in range(len(following), max(_SPOTTED - len(end), 0) - 1, -1):
        ahead = "(?=%s)" % re.escape(following[:length])
        if stops := [found.end() for found in re.finditer(re.escape(end) + ahead, source)]:
            return stops
    return []


def _begins(at: Place, stopped: str, manuscript: Manuscript) -> int:
    """The first line of what TeX had read as one piece when it stopped at a place: the environment that ends there, or
    the paragraph with the arguments open in it."""
    code = manuscript.codes[at.file]
    line = min(at.line, len(code.lines))
    if (end := _STOPPED_AT_END.search(stopped)) is not None:
        opened = manuscript.open_at(at.file, line, max(code.lines[line - 1].find("\\end"), 0))
        return next((part.line for part in reversed(opened) if part.name == end[1].strip()), line)
    first = line
    while first > 1 and not code.blank[first - 2]:
        first -= 1
    braces = [part.line for part in manuscript.open_at(at.file, line) if part.name == "{"]
    return min([first, *braces])


def _read_before(error: LoggedError, at: Place, manuscript: Manuscript) -> Place | None:
    """The line of what TeX shows, when it had read more than the line it names: the body of a frame, of an align or of a
    long argument, the text of a command of the manuscript's own, or an entry of the bibliography."""
    if not error.shown or at.file not in manuscript.codes:
        return None
    lines = manuscript.codes[at.file].lines
    first = _begins(at, error.stopped, manuscript)
    if (n := _spot(error.shown, error.ahead, lines, first, at.line)) is not None:
        return Place(at.file, n)
    if not error.command:  # biblatex prints the entries wherever the document asks for them
        return _only(
            Place(file, n)
            for file in _bibliographies(manuscript)
            for lines in [manuscript.files[file]]
            if (n := _spot(error.shown, error.ahead, lines, 1, len(lines))) is not None
        )
    defines = re.compile(r"(?:command\*?\s*\{?|def\s*|Command\s*\{?)\s*" + re.escape(error.command) + r"(?![A-Za-z@])")
    if (defined := _only(place for place, _text in manuscript.places(defines, manuscript.codes))) is not None:
        code = manuscript.codes[defined.file]
        last = defined.line
        while last < len(code.lines) and not code.blank[last]:
            last += 1
        n = _spot(error.shown, error.ahead, code.lines, defined.line, last)
        return Place(defined.file, n if n is not None else defined.line)
    used = re.compile(re.escape(error.command) + r"(?![A-Za-z@])")
    return _only(place for place, _text in manuscript.places(used, [at.file]) if first <= place.line <= at.line)


def _runaway(error: LoggedError, at: Place | None, manuscript: Manuscript) -> Place | None:
    """The brace of an argument that TeX read to the end of the paragraph or the file: the innermost one open there that
    is followed by the text TeX shows of the argument."""
    shown = _plain(error.runaway.removesuffix("\\ETC.").rstrip("\ufffd"))  # TeX may cut a letter in two
    to_file_end = error.message.startswith("File ended")
    if not to_file_end and not shown.startswith("{"):
        return None
    if not shown.startswith("{"):
        if error.message.endswith("use of \\frame."):  # beamer read on for the end of a frame
            return _left_open(manuscript) or _left_open(manuscript, "frame")
        begins = _only(  # an argument without braces, as a verbatim's, begins where its first words stand
            Place(file, n)
            for file, code in manuscript.codes.items()
            if (n := _spot("", shown, code.lines, 1, len(code.lines))) is not None
        )
        return begins or _left_open(manuscript)

    def begun(file: str, line: int) -> Place | None:
        lines = manuscript.codes[file].lines
        for opened in reversed(manuscript.open_at(file, line, len(lines[line - 1]) if lines else 0)):
            if opened.name == "{":
                begins = lines[opened.line - 1][opened.column : opened.column + _ARGUMENT]
                text = _plain("\n".join([begins, *lines[opened.line : opened.line + 12]])[:_ARGUMENT])
                if text[:_ALIKE].startswith(shown[:_ALIKE]) or (len(text) < _ALIKE and shown.startswith(text)):
                    return Place(file, opened.line)
        return None

    if at is not None and not to_file_end and at.file in manuscript.codes:
        return begun(at.file, min(at.line, len(manuscript.codes[at.file].lines)))
    ends = ((file, len(code.lines)) for file, code in manuscript.codes.items())
    return _only(place for file, last in ends if (place := begun(file, last)) is not None) or _left_open(manuscript)


def _left_open(manuscript: Manuscript, name: str = "{") -> Place | None:
    """The one brace of the manuscript, or the one environment of this name, that nothing closes."""
    return _only(
        Place(file, opened.line)
        for file in manuscript.codes
        for opened in manuscript.unclosed(file)
        if opened.name == name
    )


_ALIKE = 24  # letters and signs that a text and an argument TeX shows have in common when they are the same
_ARGUMENT = 1000  # letters, signs and spaces of a source that surely hold that many
_SPACED = re.compile(r"\\par(?![A-Za-z@])|\s+")


def _plain(text: str) -> str:
    """text without spaces and paragraph ends, which TeX shows in a way of its own."""
    return _SPACED.sub("", text.translate(_UNMASKED)).replace("##", "#")


_ENDED_BY = re.compile(r"LaTeX Error: \\begin\{(.+?)\} on input line (\d+) ended by \\end\{(.+?)\}")


def _environment(error: LoggedError, at: Place | None, manuscript: Manuscript) -> Place | None:
    """The \\begin of an environment that nothing closes before the \\end of one around it. An \\end that ends nothing is
    the mistake itself, and stays the place."""
    said = _ENDED_BY.match(error.message)
    if said is None or at is None:
        return None
    name, line, outer = said[1], int(said[2]), said[3]
    begins = re.compile(r"\\begin\s*\{\s*%s\s*\}" % re.escape(name))
    here = [file for file in manuscript.codes if begins.search(manuscript.line(Place(file, line)))]
    left = [Place(f, part.line) for f in manuscript.codes for part in manuscript.unclosed(f) if part.name == name]
    if not here:  # a frame is read whole before the line is counted: the number is that of its end
        first = _begins(at, error.stopped, manuscript) if at.file in manuscript.codes else at.line
        return _only(place for place in left if place.file == at.file and first <= place.line <= at.line)
    if outer == "document" and (place := _only(place for place in left if place.line == line)) is not None:
        return place
    if at.file in here:
        around = {opened.name for opened in manuscript.open_at(at.file, line)}
        return Place(at.file, line) if outer == "document" or outer in around else None
    return _only(Place(file, line) for file in here)


_STOPPED_AT_END = re.compile(r"\\end\s*\{([^{}]*)\}\s*$")


def _brace(error: LoggedError, at: Place | None, manuscript: Manuscript) -> Place | None:
    """The brace that an environment opens and has not closed at its own \\end, where TeX stops."""
    end = _STOPPED_AT_END.search(error.stopped)
    if end is None or at is None or at.file not in manuscript.codes or error.message.startswith(_UNDEFINED):
        return None
    column = manuscript.line(at).find("\\end")
    if column < 0:
        return None
    opened = manuscript.open_at(at.file, at.line, column)
    inner = next((k for k in range(len(opened) - 1, -1, -1) if opened[k].name == end[1].strip()), None)
    braces = [part for part in opened[inner:] if part.name == "{"] if inner is not None else []
    return Place(at.file, braces[-1].line) if braces else None


_MATH = re.compile(
    r"\\(?:label|(?:eq|page|auto|c|C|name)?ref|cite\w*|includegraphics|input|include|url|href|bibliography)\*?"
    r"(?:\s*\[[^\]]{0,999}\])*\s*\{[^{}]*\}|(?P<opens>\\[(\[]|\\begin\s*\{(?:%s)\*?\})|(?P<closes>\\[)\]]|\\end\s*\{(?:%s)\*?\})"
    r"|\\.|(?P<both>\$\$?)|(?P<raised>[_^])"
    % (("math|displaymath|equation|align|alignat|flalign|gather|multline|eqnarray|dmath|IEEEeqnarray",) * 2)
)


def _outside_math(error: LoggedError, at: Place | None, manuscript: Manuscript) -> Place | None:
    """The one subscript or superscript sign outside a formula in an environment at whose end TeX missed a dollar sign."""
    if not error.message.startswith("Missing $ inserted") or at is None or at.file not in manuscript.codes:
        return None
    if _STOPPED_AT_END.search(error.stopped) is None or "\\end" not in manuscript.line(at):
        return None
    lines = manuscript.codes[at.file].lines
    found: list[int] = []
    formula = False
    for n in range(_begins(at, error.stopped, manuscript), at.line + 1):
        for sign in _MATH.finditer(lines[n - 1]):
            formula = (
                (formula or bool(sign["opens"]))
                and not sign["closes"]
                and not (formula and sign["both"])
                or (not formula and bool(sign["both"]))
            )
            if sign["raised"] and not formula:
                found.append(n)
    return Place(at.file, found[0]) if len(found) == 1 and not formula else None


_TABLE = re.compile(r"\\(begin|end)\s*\{(?:tabular[*xy]?|tabulary|longtable|array)\}")
_CELLS = re.compile(r"(\\\\|\\tabularnewline(?![A-Za-z@]))|&")


def _widest_row(error: LoggedError, at: Place | None, manuscript: Manuscript) -> Place | None:
    """The one row of a frame's only table that has more cells than any other, when a row has too many."""
    if not error.message.startswith("Extra alignment tab") or at is None or at.file not in manuscript.codes:
        return None
    if _STOPPED_AT_END.search(error.stopped) is None or _TABLE.search(manuscript.line(at)) is not None:
        return None
    lines = manuscript.codes[at.file].lines
    tables, cells, rows = 0, 0, list[tuple[int, int]]()
    for n in range(_begins(at, error.stopped, manuscript), at.line + 1):
        tables += sum(found[1] == "begin" for found in _TABLE.finditer(lines[n - 1]))
        for sign in _CELLS.finditer(lines[n - 1]):
            cells = 0 if sign[1] else cells + 1
            rows.append((cells, n))
    most = max(rows, default=(0, 0))[0]
    widest = [n for count, n in rows if count == most]
    return Place(at.file, widest[0]) if tables == 1 and len(widest) == 1 else None


_PARAGRAPH_ENDS = re.compile(r"\s*(?:\\(?:end|begin|item|par|section|subsection|paragraph)(?![A-Za-z@]).*)?")
_DOLLAR = re.compile(r"\\.|(\$)")


def _dollar(error: LoggedError, at: Place | None, manuscript: Manuscript) -> Place | None:
    """The one dollar sign of a paragraph at whose end TeX still was in a formula. Of more, any may be the one too many."""
    if not error.message.startswith("Missing $ inserted") or at is None or at.file not in manuscript.codes:
        return None
    inside = error.shown.rstrip().endswith("\\par")  # the paragraph is one of a frame TeX had read whole
    if not inside and _PARAGRAPH_ENDS.fullmatch(error.stopped) is None:
        return None
    code = manuscript.codes[at.file]
    found: list[int] = []
    for n in range(min(at.line, len(code.lines) + 1) - (0 if inside else 1), 0, -1):
        if code.blank[n - 1]:
            break
        found += [n for sign in _DOLLAR.finditer(code.lines[n - 1]) if sign[1]]
    return Place(at.file, found[0]) if len(found) == 1 else None


_OF_PACKAGE = re.compile(
    r"LaTeX Error: (?:(?:Option clash|Unknown option .*) for package [`']?([\w.-]+?)'?\.|File `([^']+)\.(?:sty|cls)' not found)"
)
_LOADS = re.compile(
    r"\\(?:usepackage|RequirePackage|documentclass|LoadClass|use(?:color|font|inner|outer)?theme)"
    r"\s*(?:\[[^\]]{0,1999}\])?\s*\{([^{}]*)\}"
)
_THEME = re.compile(r"^beamer(?:color|font|inner|outer)?theme")


def _package(error: LoggedError, at: Place | None, manuscript: Manuscript) -> Place | None:
    """The line that loads a package, for what TeX notices only at the next command or inside the package."""
    said = _OF_PACKAGE.match(error.message)
    outside = at is None and (error.file or "").endswith((".sty", ".cls"))
    if said is None and not outside:
        return None
    package = said[1] or said[2] if said is not None else _THEME.sub("", splitext(basename(error.file or ""))[0])
    loads = [
        Place(file, text.count("\n", 0, found.start()) + 1)
        for file, code in manuscript.codes.items()
        for text in ["\n".join(code.lines)]
        for found in _LOADS.finditer(text)
        if package in (name.strip() for name in found[1].split(","))
    ]
    if at is None:
        return _only(loads)
    return max((load for load in loads if load.file == at.file and load.line <= at.line), default=None)


_SIGNS = (
    (re.compile(r"LaTeX Error: There's no line here to end"), r"\\\\|\\newline(?![A-Za-z@])"),
    (re.compile(r"LaTeX Error: \\caption outside"), r"\\caption(?![A-Za-z@])"),
    (re.compile(r"LaTeX Error: Lonely \\item"), r"\\item(?![A-Za-z@])"),
    (re.compile(r"LaTeX Error: Environment (?P<name>\S+) undefined"), r"\\begin\s*\{\s*%s\s*\}"),
    (re.compile(r"LaTeX Error: Unicode character (?P<name>\S)"), r"%s"),
    (re.compile(r"Illegal parameter number"), r"#"),
    (re.compile(r"Missing \\right\. inserted"), r"\\left(?![A-Za-z@])"),
)


def _sign(error: LoggedError, at: Place | None, manuscript: Manuscript) -> Place | None:
    """The line of the sign or the command an error is about, when the line TeX names has none: TeX looks at what follows
    a command before it acts, and reads a frame whole."""
    if at is None or at.file not in manuscript.codes:
        return None
    for message, sign in _SIGNS:
        if (said := message.match(error.message)) is not None:
            of = re.compile(sign % re.escape(said["name"]) if "name" in message.groupindex else sign)
            if of.search(manuscript.line(at)) is not None:
                return None
            first = _begins(at, error.stopped, manuscript)
            around = [place for place, _text in manuscript.places(of, [at.file]) if place.line <= at.line]
            if _STOPPED_AT_END.search(error.stopped) is None:
                return around[-1] if around and at.line - around[-1].line <= _FOLLOWS else None
            return _only(place for place in around if first <= place.line)
    return None


_FOLLOWS = 2  # lines below a command to which TeX may look for what follows it


_UNDEFINED = "Undefined control sequence. "
_DEFINES = r"(?<!command)(?<!command\*)(?<!command\{)(?<!command\*\{)(?<!def)(?<!let)"


def _undefined(error: LoggedError, at: Place | None, manuscript: Manuscript) -> Place | None:
    """The one line that holds an unknown command, when the line TeX stopped at does not: a macro's own text, or a
    heading, a caption or a bibliography entry that TeX reads again from a file it made."""
    if not error.message.startswith(_UNDEFINED):
        return None
    command = error.message.removeprefix(_UNDEFINED)
    holds = re.compile(_DEFINES + re.escape(command) + (r"(?![A-Za-z@])" if command[-1].isalpha() else ""))
    if at is not None and holds.search(manuscript.line(at)) is not None:
        return None
    return _only(place for place, _text in manuscript.places(holds))


_ITEM = re.compile(r"\\bibitem\s*(?:\[.*\])?\s*\{([^{}]+)\}|\\entry\{([^{}]+)\}|^\s*\{([^{}\s]+)\}\s*$")


def _entry(error: LoggedError, at: Place | None, manuscript: Manuscript) -> Place | None:
    """The line of a .bib for an error in the .bbl that BibTeX or biber made of it: the line of the entry that holds what
    TeX stopped at, else the entry's first line."""
    made = manuscript.made.get(normpath(error.file)) if at is None and error.file is not None else None
    if made is None or error.line is None:
        return None
    key = next(
        (
            next(filter(None, m.groups()))
            for n in range(min(error.line, len(made)), 0, -1)
            if (m := _ITEM.search(made[n - 1]))
        ),
        None,
    )
    if key is None:
        return None
    begins = re.compile(r"@\w+\s*[{(]\s*%s\s*(?:,|$)" % re.escape(key))
    first = _only(place for place, _text in manuscript.places(begins, _bibliographies(manuscript)))
    if first is None:
        return None
    lines = manuscript.files[first.file]
    last = first.line
    while last < len(lines) and not lines[last].lstrip().startswith("@"):
        last += 1
    return Place(first.file, _spot(error.shown or error.stopped, error.ahead, lines, first.line, last) or first.line)


def _bibliographies(manuscript: Manuscript) -> list[str]:
    """The manuscript's .bib files."""
    return [file for file in manuscript.files if file.lower().endswith(".bib")]


_FIELD = re.compile(r"\s*[\w-]+\s*=")


def _broken_entry(_error: LoggedError, at: Place | None, manuscript: Manuscript) -> Place | None:
    """The line of a .bib that lacks a comma or a brace, which BibTeX and biber notice at a later one."""
    if at is None or at.file not in _bibliographies(manuscript):
        return None
    lines = manuscript.files[at.file]
    rest = [n for n in range(1, min(at.line, len(lines)) + 1) if lines[n - 1].strip()]
    for n, following in reversed(list(zip(rest, rest[1:], strict=False))):
        text, after = lines[n - 1], lines[following - 1]
        if (
            _FIELD.match(text)
            and text.count("{") > text.count("}")
            and (_FIELD.match(after) or after.strip()[0] in "}@")
        ):
            return Place(at.file, n)
    if len(rest) > 1 and rest[-1] == at.line and _FIELD.match(lines[at.line - 1]):
        before = lines[rest[-2] - 1].rstrip()
        if not before.endswith(","):
            return Place(at.file, rest[-2])
    return None


_MISSING = re.compile(r"I couldn't open (database|style) file (.+?)(?:\.bib|\.bst)?$")
_ASKS = {"database": r"\\(?:bibliography|addbibresource)", "style": r"\\bibliographystyle"}


def _asked(error: LoggedError, _at: Place | None, manuscript: Manuscript) -> Place | None:
    """The line that asks for a bibliography or its style that is not there."""
    said = _MISSING.match(error.message)
    if said is None:
        return None
    asks = re.compile(
        _ASKS[said[1]] + r"\s*(?:\[[^\]]*\])?\s*\{(?:[^{}]*,)?\s*%s(?:\.bib)?\s*[,}]" % re.escape(said[2])
    )
    return _only(place for place, _text in manuscript.places(asks, manuscript.codes))


def _no_end(error: LoggedError, at: Place | None, manuscript: Manuscript) -> Place | None:
    """The last line of a main file that never ends its document, or the one thing left open that hides its end."""
    if at is not None or "no legal \\end found" not in error.message or manuscript.main not in manuscript.codes:
        return None
    lines = manuscript.codes[manuscript.main].lines
    if any("\\end{document}" in line for line in lines):
        return _only(Place(file, part.line) for file in manuscript.codes for part in manuscript.unclosed(file))
    return Place(manuscript.main, max((n for n, line in enumerate(lines, 1) if line.strip()), default=1))


_RULES = (
    _runaway,
    _environment,
    _undefined,
    _sign,
    _brace,
    _dollar,
    _outside_math,
    _widest_row,
    _package,
    _entry,
    _broken_entry,
    _asked,
    _no_end,
)


def bibliography_first(tex: Sequence[LoggedError], bibliography: Sequence[LoggedError]) -> list[LoggedError]:
    """The errors of TeX and of the bibliography's tool, ERRORS_MAX at most: what TeX says of the .bbl follows what the
    tool that made it said."""
    made = [error for error in tex if (error.file or "").endswith(".bbl")]
    return [*(error for error in tex if error not in made), *bibliography, *made][:ERRORS_MAX]
