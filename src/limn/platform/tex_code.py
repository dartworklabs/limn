"""What of a LaTeX file's lines TeX reads as code: without comments, false conditions and what follows the end, and with
what is quoted - a \\verb, a listing, an environment that prints its lines as they stand - told apart.

A sign quoted in a line is no sign to TeX: a % there begins no comment, and an \\end{document} ends nothing. So the
signs of a quotation are masked, each with a letter of the private use area that no source holds: what reads the code
later sees its words and none of its commands (docs/adr/0107-lines-by-reading-order.md).
"""

import re
from bisect import bisect_left
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from limn.platform.tex_words import LITERAL, UNPRINTED

_MASKED = str.maketrans({sign: chr(0xE000 + ord(sign)) for sign in "\\%{}$[]&~#^_"})
_MASKED_IN_URL = str.maketrans({sign: chr(0xE000 + ord(sign)) for sign in "%$&~#^_"})
# An option in brackets of a command, as a pattern. A longer one is none: a bracket that nothing closes would else be read
# to the end of the text by each command that has one.
OPTION = r"\[[^\]]{0,2000}\]"
# Commands that make such an environment of the manuscript's own, by where its name stands behind them.
_OWN_LITERAL = re.compile(
    r"\\(?:Define|Recustom|Custom|New|Renew|Declare)VerbatimEnvironment(?:Copy)?\s*\{([^{}]*)\}"
    r"|\\(?:re)?lstnewenvironment\s*\{([^{}]*)\}"
    r"|\\(?:re)?newtcblisting(?:" + OPTION + r")?\s*\{([^{}]*)\}"
    r"|\\(?:New|Renew|Provide|Declare)(?:TCBListing|TotalTCBListing|PitonEnvironment)(?:"
    + OPTION
    + r")?\s*\{([^{}]*)\}"
    r"|\\newminted\s*\[([^\]]{0,2000})\]"
)
_OWN_MINTED = re.compile(r"\\newminted\s*\{([^{}]*)\}")  # whose environment is named after its language
_OWN_ENVIRONMENT = re.compile(r"\\(?:re)?newenvironment\*?\s*\{([^{}]*)\}((?:\s*" + OPTION + r")*)\s*\{")
_BEGINS_LITERAL = re.compile(r"\\(?:verbatim|VerbatimEnvironment|begin\s*\{(?:%s)\*?\})" % "|".join(LITERAL))
_OWN_SILENT = re.compile(r"\\(?:excludecomment|specialcomment|NewCollectedCode)\s*\{([^{}]*)\}")
_SHORT_VERB = re.compile(
    r"\\(?:(MakeShortVerb|DefineShortVerb|lstMakeShortInline|MakeShortInline)|(DeleteShortVerb|UndefineShortVerb|lstDeleteShortInline))"
    r"\*?\s*(?:" + OPTION + r")?\s*\{?\s*\\?([^\sA-Za-z{}])\}?"
)
# A command of one sign that the manuscript defines as a \verb with its sign: \def\|{\verb|}, then \|\end{document}|.
_OWN_VERB = re.compile(r"\\def\s*(\\[^\sA-Za-z@])\s*\{\s*\\verb\*?([^\w\s\\{}])\s*\}")
_QUOTES_BY_CLASS = {"ltxdoc": "|", "ltxguide": "|", "ltnews": "|", "l3doc": "|"}
_CLASS = re.compile(r"\\documentclass\s*(?:" + OPTION + r")?\s*\{([^{}]*)\}")
# A command that quotes what follows it, any other command, a sign, and what begins a comment.
_STEP = re.compile(
    r"\\(?P<quotes>verb|Verb|spverb|lstinline|mintinline|url|path|nolinkurl|href)(?![A-Za-z@])\*?|\\.|(?P<comment>%)|(?P<sign>[^\w\s\\])",
    re.DOTALL,
)
_OPTION = re.compile(r"\s*" + OPTION)
_LANGUAGE = re.compile(r"\s*\{[^{}]*\}")
_IN_BRACES = frozenset({"url", "path", "nolinkurl", "href"})
_BRACES = re.compile(r"\\.|[{}\[\]]", re.DOTALL)
_ENDS_FILE = re.compile(r"\\endinput(?![A-Za-z@])")
# The first two are no edge: a line break, and a command that is printed by its letters.
_ENVIRONMENT_EDGE = re.compile(r"\\\\|\\string\s*\\|\\(?:(begin)|end)\s*\{([^{}]*)\}")
# What TeX reads as an \iffalse, or passes over as the meaning that a \let gives another name.
_FALSE = re.compile(r"\\let\s*\\[A-Za-z@]+\s*=?\s*\\iffalse(?![A-Za-z@])|(?P<opens>\\iffalse)(?![A-Za-z@])")
_CONDITION = re.compile(r"\\(?:(if[A-Za-z@]*)|(fi|else))(?![A-Za-z@])")
NOT_CONDITIONS = frozenset({"ifthenelse", "iff", "ifoot", "ifempty", "ifstrempty", "ifdef@", "ifstrequal", "ifbool"})


@dataclass(frozen=True, slots=True)
class Quoting:
    """How the files of a manuscript quote: the environments that print their lines as they stand (`literal`), those that
    print nothing (`silent`), the signs that quote what stands between two of them as a file begins (`signs`), and the
    commands of one sign that quote what follows them up to another, by that (`verbs`)."""

    literal: frozenset[str]
    silent: frozenset[str]
    signs: frozenset[str]
    verbs: Mapping[str, str]
    _begins: re.Pattern[str]

    def opened_in(self, code: str) -> str | None:
        """The name of such an environment that code opens and does not close."""
        found = self._begins.search(code) if "\\begin" in code else None
        return None if found is None or f"\\end{{{found[1]}}}" in code else found[1]

    def without_held(self, code: str) -> str:
        """code, one line or more, without what stands in such environments. One that nothing closes takes the rest."""
        kept: list[str] = []
        at = 0
        while (found := self._begins.search(code, at)) is not None:
            kept.append(code[at : found.end()])
            at = code.find(f"\\end{{{found[1]}}}", found.end())
            if at < 0:
                return "".join(kept)
        return "".join((*kept, code[at:]))


@dataclass(frozen=True, slots=True)
class Code:
    """A file's lines as TeX reads them, by line: the code, whether the line is blank and so ends a paragraph, whether it is
    one that is printed as it stands, and whether a comment took its end, so that a word goes on in the next line."""

    lines: tuple[str, ...]
    blank: tuple[bool, ...]
    literal: tuple[bool, ...]
    goes_on: tuple[bool, ...]


class Groups:
    """Where the groups in braces and the options in brackets of a text end. The text is gone through once, when the first
    is asked for: thousands of groups that never close cost no more than one."""

    def __init__(self, text: str) -> None:
        """text: code, a line of it or a whole file."""
        self.text: str = text
        self._ends: dict[int, int] | None = None

    def end(self, start: int) -> int | None:
        """Where what opens at start ends, right behind its brace or bracket; None when it never does or nothing opens
        there. An option ends at the first bracket that no group in it holds."""
        if self._ends is None:
            self._ends = _ends_of(self.text)
        return self._ends.get(start)


def _ends_of(text: str) -> dict[int, int]:
    """For each brace and bracket of text that opens something, where that ends (Groups.end)."""
    ends: dict[int, int] = {}
    groups: list[int] = []
    options: list[list[int]] = [[]]  # the brackets open in the text itself and in each of groups
    for found in _BRACES.finditer(text):
        sign, at = found[0], found.start()
        if sign == "{":
            groups.append(at)
            options.append([])
        elif sign == "[":
            options[-1].append(at)
        elif sign == "]":
            ends.update(dict.fromkeys(options[-1], at + 1))
            options[-1].clear()
        elif sign == "}" and groups:
            ends[groups.pop()] = at + 1
            options.pop()
    return ends


def quoting(files: Iterable[Sequence[str]]) -> Quoting:
    """How a manuscript quotes, by the lines of its files, those that define its commands among them."""
    literal, silent, signs, verbs = {*LITERAL}, {*UNPRINTED}, set[str](), dict[str, str]()
    for lines in files:
        text = "\n".join(lines)
        if "\\" not in text:
            continue
        for found in _OWN_LITERAL.finditer(text):
            literal.update(name.strip() for name in found.groups() if name)
        literal.update(f"{found[1].strip()}code" for found in _OWN_MINTED.finditer(text))
        silent.update(found[1].strip() for found in _OWN_SILENT.finditer(text))
        verbs.update((found[1], found[2]) for found in _OWN_VERB.finditer(text))
        groups, literals = Groups(text), [found.span() for found in _BEGINS_LITERAL.finditer(text)]
        for found in _OWN_ENVIRONMENT.finditer(text) if literals else ():
            end = groups.end(found.end() - 1)
            first = bisect_left(literals, (found.end(), 0))
            if end is not None and first < len(literals) and literals[first][1] <= end:
                literal.add(found[1].strip())
        for found in _CLASS.finditer(text):
            signs.update(_QUOTES_BY_CLASS.get(found[1].strip(), ""))
    literal -= silent | {""}
    literal |= {f"{name}*" for name in literal if not name.endswith("*")}
    silent = (silent | {f"{name}*" for name in silent if not name.endswith("*")}) - {""}
    names = "|".join(re.escape(name) for name in sorted(literal | silent, key=lambda name: (-len(name), name)))
    # A class may have more of them, all but always named after the first of all: smallverbatim, codeverbatim.
    begins = re.compile(r"\\begin\s*\{(%s|[A-Za-z]*[vV]erbatim[A-Za-z]*\*?)\}" % names)
    return Quoting(frozenset(literal), frozenset(silent), frozenset(signs), verbs, begins)


def _quoted(groups: Groups, start: int, command: str) -> tuple[int, int] | None:
    """From where to where what a command quotes stands in the line that groups are of, whose name ends at start; None
    when it quotes nothing there: its name alone is given, or it goes on in the next line."""
    line = groups.text
    if command in ("lstinline", "mintinline", "Verb") and (option := _OPTION.match(line, start)) is not None:
        start = option.end()
    if command == "mintinline":
        language = _LANGUAGE.match(line, start)
        if language is None:
            return None
        start = language.end()
    sign = line[start : start + 1]
    if not sign or sign.isalpha() or sign in " }]":
        return None
    if sign == "{" and command not in ("verb", "spverb"):
        end = groups.end(start)
        return None if end is None else (start + 1, end - 1)
    end = line.find(sign, start + 1)
    return None if end < 0 or command in _IN_BRACES and sign in "[,.;:)" else (start + 1, end)


class _Lines:
    """Takes the lines of a file one by one without their comments and with their quotations masked. `signs`: those that
    quote what stands between two of them, which a file may declare and undo; `verbs`: as Quoting has them."""

    def __init__(self, signs: frozenset[str], verbs: Mapping[str, str]) -> None:
        """signs: those that hold where the file begins."""
        self.signs: set[str] = set(signs)
        self.verbs: Mapping[str, str] = verbs

    def code(self, line: str) -> str:
        """line as TeX reads it."""
        if "\\" not in line and "%" not in line and not any(sign in line for sign in self.signs):
            return line
        out: list[str] = []
        done = at = 0
        groups = Groups(line)
        while (step := _STEP.search(line, at)) is not None:
            at = step.end()
            if step["comment"]:
                return "".join((*out, line[done : step.start()]))
            if step["quotes"]:
                held, table = _quoted(groups, at, step["quotes"]), _MASKED
                if step["quotes"] in _IN_BRACES:
                    table = _MASKED_IN_URL
            elif step["sign"] in self.signs:
                end = line.find(step["sign"], at)
                held, table = (None if end < 0 else (at, end)), _MASKED
            elif step[0] in self.verbs:
                end = line.find(self.verbs[step[0]], at)
                held, table = (None if end < 0 else (at, end)), _MASKED
            else:
                continue
            if held is not None:
                out += (line[done : held[0]], line[held[0] : held[1]].translate(table))
                done = held[1]
                at = done + 1
        code = "".join((*out, line[done:]))
        for found in _SHORT_VERB.finditer(code) if "Short" in code else ():
            (self.signs.add if found[1] else self.signs.discard)(found[3])
        return code


class _DocumentEnd:
    """Where TeX stops reading a file: right behind the first \\end{document} that no other environment is open around.
    One within an environment would be an error, so it is shown there as it is written. When a command of the
    manuscript's opens or closes environments, each \\end{document} may look to be in one: then it is the last."""

    def __init__(self) -> None:
        """No line was read yet."""
        self._open: Counter[str] = Counter()  # the environments that are open, but for those begun above the document
        self._begun: bool = False
        self._is_first: bool = False
        self.line: int = 0
        self.column: int = 0  # 0 where there was no end yet

    def read(self, line: int, code: str) -> None:
        """Take the code of the file's next line, whose number is line, 0 the first."""
        for edge in () if self._is_first else _ENVIRONMENT_EDGE.finditer(code):
            if edge[2] is None:
                continue
            name = edge[2].strip()
            if edge[1]:
                if name == "document" and not self._begun:
                    self._open.clear()
                    self._begun = True
                else:
                    self._open[name] += 1
                continue
            if name == "document":
                self.line, self.column = line, edge.end()
                if not self._open:
                    self._is_first = True
                    return
            if self._open[name] > 1:
                self._open[name] -= 1
            else:
                del self._open[name]


def code_of(lines: Sequence[str], how: Quoting) -> Code:
    """The code of a file whose manuscript quotes so."""
    out: list[str] = []
    blank: list[bool] = []
    literal: list[bool] = []
    goes_on: list[bool] = []
    reader = _Lines(how.signs, how.verbs)
    inside = ""  # the literal environment a line is in
    false = 0  # how many conditions deep a false one is
    ended = False
    end = _DocumentEnd()
    for line in lines:
        if inside:
            closes = "\\end{%s}" % inside in line
            out.append(line if closes or inside not in how.silent else "")
            blank.append(False)
            literal.append(not closes)
            goes_on.append(False)
            inside = "" if closes else inside
            continue
        code = "" if ended else reader.code(line)
        if false or _FALSE.search(code):
            code, false = _without_false(code, false)
        inside = how.opened_in(code) or ""
        if (stop := _ENDS_FILE.search(code)) is not None:
            code, ended = code[: stop.end()], True
        end.read(len(out), code)
        out.append(code)
        blank.append(not ended and not line.strip())
        literal.append(False)
        goes_on.append(code[-1:].isalpha() and line.startswith(f"{code}%"))
    if end.column:
        last, more = end.line, len(lines) - end.line - 1
        out[last:] = [out[last][: end.column], *[""] * more]
        for kept in (blank, literal, goes_on):
            kept[last:] = [False] * (more + 1)
    if lines and not lines[-1]:
        blank[-1] = False  # what follows the file's last line break is no line, and ends no paragraph
    return Code(tuple(out), tuple(blank), tuple(literal), tuple(goes_on))


def _without_false(code: str, depth: int) -> tuple[str, int]:
    """code without what an \\iffalse keeps from being read, and how many conditions deep the line ends in one."""
    kept: list[str] = []
    at = 0
    while True:
        if not depth:
            opens = next((found for found in _FALSE.finditer(code, at) if found["opens"]), None)
            if opens is None:
                kept.append(code[at:])
                return "".join(kept), 0
            kept.append(code[at : opens.start("opens")])
            depth, at = 1, opens.end()
        step = _CONDITION.search(code, at)
        if step is None:
            return "".join(kept), depth
        at = step.end()
        if step[1]:
            depth += step[1] not in NOT_CONDITIONS
        elif step[2] == "fi" or depth == 1:
            depth -= 1
