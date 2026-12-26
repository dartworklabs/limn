"""What a LaTeX manuscript defines: its commands, environments and theorems, each with the code a call of it runs and the
arguments it takes. The definitions are found in the code as it is written; TeX is not run."""

import re
from bisect import bisect_right
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import TypeAlias

from limn.platform.tex_code import NOT_CONDITIONS, Groups

NESTED_MAX = 8  # how many definitions deep one may stand in the texts of others and still be taken
ARGUMENTS_MAX = 9  # TeX has no more
GIVEN = 0xF000  # the letter that stands for the first argument in a definition's code (Definition), less one
_DEFINER = re.compile(
    r"\\(?:(?P<latex>(?:re)?newcommandx?|providecommand|DeclareRobustCommand|DeclareMathOperator)"
    r"|(?P<xparse>(?:New|Renew|Provide|Declare)(?:Expandable)?DocumentCommand)"
    r"|(?P<plain>[egx]?def)"
    r"|(?P<named>@namedef)"
    r"|(?P<environment>(?:re)?newenvironment)"
    r"|(?P<xenvironment>(?:New|Renew|Provide|Declare)DocumentEnvironment)"
    r"|(?P<theorem>(?:sp)?newtheorem)"
    r"|(?P<let>let))(?![A-Za-z@])\*?"
)
_NAME = re.compile(
    r"\s*(?:\{\s*\\([A-Za-z@]+)\s*\}|(?:\\expandafter\s*)?\\csname\s*([^\s\\{}]+?)\s*\\endcsname|\\([A-Za-z@]+))"
)
_NAME_IN_BRACES = re.compile(r"\s*\{([^{}\\]*)\}")
_OTHER = re.compile(r"\s*(?:=\s*)?\\([A-Za-z@]+)")
_SPACE = re.compile(r"(?:\s|%)*")
_PARAMETER = re.compile(r"[#\ue023]+(\d)")  # the other is the sign as tex_code masks it in a quotation
_SPECIFIER = re.compile(r"[a-zA-Z]")
# What opens or closes a group, an environment or a condition; the first of a control sequence's letters is enough to pass
# over any other. A name that \newif, \let, \ifx or \ifdefined takes opens and closes nothing, whatever it is.
_EDGE = re.compile(
    r"[{}]|\\(?:(?P<edge>begin|end)\s*\{(?P<name>[^{}]*)\}"
    r"|(?:(?P<names>newif\s*\\[A-Za-z@]+|let\s*\\[A-Za-z@]+\s*(?:=\s*)?(?:\\[A-Za-z@]+)?)"
    r"|(?P<opens>begingroup|bgroup)|(?P<closes>endgroup|egroup|fi)"
    r"|(?P<condition>ifx\s*\\[A-Za-z@]+\s*(?:\\[A-Za-z@]+)?|ifdefined\s*\\[A-Za-z@]+|if[A-Za-z@]*))(?![A-Za-z@])|.)",
    re.DOTALL,
)
_FIRST = ("\\new", "\\New", "\\spnew")  # how the definitions begin that TeX takes for a new name alone
_COUNT = re.compile(r"\s*0*([1-9])\s*")
_IN_TURN = tuple(range(1, ARGUMENTS_MAX + 1))  # each parameter is the argument of its number


@dataclass(frozen=True, slots=True)
class Definition:
    """A command or an environment that the manuscript defines: the code its call runs, that its \\end runs, and the
    arguments it takes in order, "m" for one in braces and "o" for one in brackets. In the code the letter chr(GIVEN + n)
    stands for the nth argument. defaults: the code that stands for an argument in brackets that a call does not give, by
    its number, the first 1."""

    code: str
    ends: str = ""
    takes: str = ""
    defaults: tuple[tuple[int, str], ...] = ()


@dataclass(frozen=True, slots=True)
class SameAs:
    """What \\let gives a name: what another command means where the \\let stands."""

    name: str


@dataclass(frozen=True, slots=True)
class NotTaken:
    """A definition that is not looked into: what its command prints is not known."""


Meaning: TypeAlias = Definition | SameAs | NotTaken


@dataclass(frozen=True, slots=True)
class Defined:
    """One place of a file's code that gives a name a meaning: where in the code it stands, whether TeX may not come by
    there, or what it defines may not hold behind it - it is in a group, an environment, a condition or the text of
    another definition - and whether it gives way to a meaning that the name has. is_first: whether TeX takes it only for a
    name that has no meaning yet, as \\newcommand; another may stand in for that of LaTeX or a package."""

    at: int
    is_loose: bool
    gives_way: bool
    meaning: Meaning
    is_first: bool = False


@dataclass(frozen=True, slots=True)
class Definitions:
    """What the code of one file defines, each by name in the order of the code. `outside`: the stretches of the code that
    stand in no group, no environment and no condition, by where each begins and ends."""

    commands: Mapping[str, Sequence[Defined]]
    environments: Mapping[str, Sequence[Defined]]
    outside: Sequence[tuple[int, int]]

    def is_loose(self, at: int) -> bool:
        """Whether something is open around the sign at `at` of the code."""
        return _is_loose(self.outside, at)


def _is_loose(outside: Sequence[tuple[int, int]], at: int) -> bool:
    """Whether `at` is in none of the stretches outside, which stand in their order."""
    before = bisect_right(outside, at, key=lambda stretch: stretch[0]) - 1
    return before < 0 or at > outside[before][1]


class _Text:
    """The code of a file and how far it was taken."""

    def __init__(self, groups: Groups, at: int) -> None:
        """groups: those of the file's code. at: right behind the command that defines."""
        self._groups: Groups = groups
        self._text: str = groups.text
        self.at: int = at

    def name(self, pattern: re.Pattern[str]) -> str | None:
        """What pattern finds here, its one group that took part, without the space around it."""
        found = pattern.match(self._text, self.at)
        if found is None:
            return None
        self.at = found.end()
        return next((name.strip() for name in found.groups() if name is not None), None)

    def _skip(self) -> None:
        """Go on to what is no space."""
        found = _SPACE.match(self._text, self.at)
        self.at = self.at if found is None else found.end()

    def option(self) -> str | None:
        """The option in brackets here, None when there is none."""
        return self._held("[")

    def group(self) -> str | None:
        """The group in braces here, None when there is none."""
        return self._held("{")

    def _held(self, opens: str) -> str | None:
        """What the sign opens here, None when it does not stand here or nothing closes it."""
        self._skip()
        end = self._groups.end(self.at) if self._text.startswith(opens, self.at) else None
        if end is None:
            return None
        held, self.at = self._text[self.at + 1 : end - 1], end
        return held

    def before_group(self) -> str:
        """What stands here before the next group: the parameters of a \\def."""
        end = self._text.find("{", self.at)
        held = self._text[self.at : end] if end >= 0 else ""
        self.at += len(held)
        return held


def _taken(count: str | None, default: str | None) -> str:
    """The arguments of a \\newcommand that takes `count`, the first of them in brackets when it has a default; none where
    the count is no number that TeX takes."""
    counted = _COUNT.fullmatch(count or "")
    if counted is None:
        return ""
    return "m" * int(counted[1]) if default is None else "o" + "m" * (int(counted[1]) - 1)


def _specified(specifiers: str) -> tuple[str, tuple[tuple[int, str], ...], list[int]]:
    """The arguments a \\NewDocumentCommand takes by its list of them, such as "s O{} m", and what stands for each that has a
    default (Definition); and for each of the list which of them it is, 0 for one that is no text, such as a star. What
    the list holds after the last that TeX takes is left out."""
    out = ""
    defaults: list[tuple[int, str]] = []
    numbers: list[int] = []
    depth = 0
    groups = Groups(specifiers)
    for at, letter in enumerate(specifiers):
        depth += (letter == "{") - (letter == "}")
        if depth or _SPECIFIER.fullmatch(letter) is None or specifiers[at - 1 : at] == "\\":
            continue
        if len(numbers) == ARGUMENTS_MAX:
            break
        out += "m" if letter in "mrRvb" else "" if letter in "st" else "o"
        numbers.append(0 if letter in "st" else len(out))
        if letter == "O" and (default := _code(_Text(groups, at + 1).group())):
            defaults.append((len(out), default))
    return out, tuple(defaults), numbers


def _code(body: str | None, numbers: Sequence[int] = _IN_TURN) -> str | None:
    """A definition's text with its parameters as the letters that stand for the arguments, on one line. numbers: which
    argument each parameter is, 0 for one that is no text."""
    if body is None:
        return None
    letters = {str(at): chr(GIVEN + number) if number else "" for at, number in enumerate(numbers, 1)}
    return _PARAMETER.sub(lambda found: letters.get(found[1], ""), body).replace("\n", " ")


def _first(default: str | None) -> tuple[tuple[int, str], ...]:
    """What stands for the first argument when it is not given (Definition)."""
    return ((1, code),) if (code := _code(default)) else ()


def _command(found: re.Match[str], text: _Text) -> tuple[str, Definition] | None:
    """The command that a \\newcommand, a \\def or their like defines, by name."""
    name = text.name(_NAME_IN_BRACES if found["named"] else _NAME)
    defaults: tuple[tuple[int, str], ...] = ()
    numbers: Sequence[int] = _IN_TURN
    if found["latex"]:
        count, default = text.option(), text.option()
        takes, defaults = _taken(count, default), _first(default)
    elif found["xparse"]:
        takes, defaults, numbers = _specified(text.group() or "")
    else:
        takes = "m" * text.before_group().count("#")
    code = _code(text.group(), numbers)
    return None if not name or code is None else (name, Definition(code, takes=takes, defaults=defaults))


def _environment(found: re.Match[str], text: _Text) -> tuple[str, Definition] | None:
    """The environment that a \\newenvironment, a \\newtheorem or their like defines, by name. A theorem prints its title and
    a number."""
    name = text.name(_NAME_IN_BRACES)
    numbers: Sequence[int] = _IN_TURN
    if found["theorem"]:
        text.option()
        title = _code(text.group())
        return (
            None if not name or title is None else (name, Definition(f"{title} \\ref{{}} {chr(GIVEN + 1)}", takes="o"))
        )
    if found["environment"]:
        count, default = text.option(), text.option()
        takes, defaults = _taken(count, default), _first(default)
    else:
        takes, defaults, numbers = _specified(text.group() or "")
    begins, ends = _code(text.group(), numbers), _code(text.group(), numbers)
    return None if not name or begins is None else (name, Definition(begins, ends or "", takes, defaults))


def _outside(text: str) -> list[tuple[int, int]]:
    """The stretches of text that stand in no group, no environment but the document and no condition (Definitions).
    What a group in braces holds opens nothing beyond it. A sign that closes what is not open is passed over."""
    out: list[tuple[int, int]] = []
    braces = others = begins = 0
    for found in _EDGE.finditer(text):
        was_open = braces or others
        if found[0] in "{}":
            braces = max(0, braces + (1 if found[0] == "{" else -1))
        elif braces or found["names"]:
            continue
        elif found["edge"] is not None:
            if found["name"].strip() == "document":
                others = 0
            else:
                others = max(0, others + (1 if found["edge"] == "begin" else -1))
        elif found["opens"] or (found["condition"] and found["condition"] not in NOT_CONDITIONS):
            others += 1
        elif found["closes"]:
            others = max(0, others - 1)
        is_open = braces or others
        if is_open and not was_open:
            out.append((begins, found.start()))
        elif was_open and not is_open:
            begins = found.end()
    if not (braces or others):
        out.append((begins, len(text)))
    return out


def definitions(text: str) -> Definitions:
    """What the code of a file defines. One that stands deeper than NESTED_MAX in the texts of others is not taken, which
    would copy its text once for each of them."""
    commands: dict[str, list[Defined]] = {}
    environments: dict[str, list[Defined]] = {}
    groups, outside = Groups(text), _outside(text)
    within: list[int] = []  # where the definitions end that the place reached is in
    for found in _DEFINER.finditer(text):
        here, at = _Text(groups, found.end()), found.start()
        within = [end for end in within if end > at]
        is_loose = bool(within) or _is_loose(outside, at)
        is_first = found[0].startswith(_FIRST)
        if len(within) >= NESTED_MAX:
            if (name := here.name(_NAME) or here.name(_NAME_IN_BRACES)) is not None:
                for names in (commands, environments):
                    names.setdefault(name, []).append(Defined(at, True, False, NotTaken()))
            continue
        if found["let"]:
            name, other = here.name(_NAME), here.name(_OTHER)
            if name and other and name != other:
                commands.setdefault(name, []).append(Defined(at, is_loose, False, SameAs(other)))
        elif found["environment"] or found["xenvironment"] or found["theorem"]:
            for name, definition in _as_pair(_environment(found, here)):
                environments.setdefault(name, []).append(Defined(at, is_loose, False, definition, is_first))
        else:
            gives_way = found["latex"] == "providecommand" or (found["xparse"] or "").startswith("Provide")
            for name, definition in _as_pair(_command(found, here)):
                commands.setdefault(name, []).append(Defined(at, is_loose, gives_way, definition, is_first))
        within.append(here.at)
    return Definitions(commands, environments, outside)


def _as_pair(found: tuple[str, Definition] | None) -> Iterator[tuple[str, Definition]]:
    """found, when there is one."""
    if found is not None:
        yield found
