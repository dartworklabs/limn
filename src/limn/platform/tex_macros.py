"""What a LaTeX manuscript defines: its commands, environments and theorems, each with the code a call of it runs and the
arguments it takes. The definitions are found in the code as it is written; TeX is not run."""

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass

from limn.platform.tex_code import Groups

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
class Definitions:
    """All of them by name. `others`: the commands that \\let made the same as another, by name, and that one's name."""

    commands: Mapping[str, Definition]
    environments: Mapping[str, Definition]
    others: Mapping[str, str]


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


def definitions(files: Iterable[str]) -> Definitions:
    """What the code of a manuscript's files defines, in the order TeX opened them: of two definitions of one name the last,
    but a \\providecommand only where there is none. One that stands deeper than NESTED_MAX in the texts of others is not
    taken, which would copy its text once for each of them: what its command prints counts as not known."""
    commands: dict[str, Definition] = {}
    environments: dict[str, Definition] = {}
    others: dict[str, str] = {}
    for text in files:
        groups = Groups(text)
        within: list[int] = []  # where the definitions end that the place reached is in
        for found in _DEFINER.finditer(text):
            here = _Text(groups, found.end())
            within = [end for end in within if end > found.start()]
            if len(within) >= NESTED_MAX:
                if (name := here.name(_NAME) or here.name(_NAME_IN_BRACES)) is not None:
                    commands.pop(name, None)
                    environments.pop(name, None)
                continue
            if found["let"]:
                name, other = here.name(_NAME), here.name(_OTHER)
                if name and other and name != other:
                    others.setdefault(name, other)
            elif found["environment"] or found["xenvironment"] or found["theorem"]:
                environments.update(_as_pair(_environment(found, here)))
            else:
                known = found["latex"] == "providecommand" or found["xparse"] and found["xparse"].startswith("Provide")
                for name, definition in _as_pair(_command(found, here)):
                    if not known or name not in commands:
                        commands[name] = definition
            within.append(here.at)
    return Definitions(commands, environments, others)


def _as_pair(found: tuple[str, Definition] | None) -> Iterator[tuple[str, Definition]]:
    """found, when there is one."""
    if found is not None:
        yield found
