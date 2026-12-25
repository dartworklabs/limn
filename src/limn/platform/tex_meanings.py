"""Which of the definitions of a name holds where it is called. TeX takes the one it read last, and reads a manuscript in
the order that tex_order lays out.

A name with one definition, or with several that are the same, has that one wherever it is called. Of several the last
one read before the call holds, where the code tells that. It does not where one of those read before stands in a group,
an environment, a condition or another definition's text, where it stands on the line of the call, or where two files that
one line reads both have one: then what the call prints is not known (NotTaken), and no line is told by a text that may
not be there."""

from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import groupby
from typing import TypeAlias

from limn.platform.tex_macros import Defined, Definition, Definitions, NotTaken, SameAs

SAME_AS_MAX = 8  # how often a name may be let be another that was let be another, for its meaning to be known


@dataclass(frozen=True, slots=True)
class Read:
    """Where a file's code is read: the place of each sign of the code, by its number there, and whether the file may as
    well be read elsewhere or not at all."""

    place: Callable[[int], int]
    is_loose: bool


_Moment: TypeAlias = tuple[int, int]  # a place, and how far TeX is in the code read there


@dataclass(frozen=True, slots=True)
class _Known:
    """The definitions of one name in the order they are read, each with the moment, what is known of the name behind it
    up to the next, and whether that is known on the line of the definition too."""

    moments: Sequence[_Moment]
    meanings: Sequence[Definition | SameAs | NotTaken]
    is_one: Sequence[bool]

    @property
    def varies(self) -> bool:
        """Whether the name has several meanings."""
        return not self.is_one[-1]


def _known(read: Iterable[tuple[int, int, Defined, bool]]) -> _Known:
    """What is known of a name defined so: of each definition its place, its file, itself and whether it is loose. One
    that gives way is left out behind another, or is loose where that one is."""
    moments: list[_Moment] = []
    meanings: list[Definition | SameAs | NotTaken] = []
    is_one: list[bool] = []
    first: Definition | SameAs | NotTaken | None = None
    any_loose = False
    for place, same_place in groupby(
        sorted(read, key=lambda each: (each[0], each[1], each[2].at)), lambda each: each[0]
    ):
        here = [*same_place]
        files = {file for _, file, _, _ in here}
        clashes = len(files) > 1 and any(each[2].meaning != here[0][2].meaning for each in here)
        for _, _, defined, is_loose in here:
            if defined.gives_way and first is not None and not any_loose:
                continue
            is_loose = is_loose or (defined.gives_way and first is not None)
            first = defined.meaning if first is None else first
            any_loose = any_loose or is_loose or clashes
            one = defined.meaning == first and (not is_one or is_one[-1])
            moments.append((place, defined.at))
            is_one.append(one)
            meanings.append(defined.meaning if one or not any_loose else NotTaken())
    return _Known(moments, meanings, is_one)


class Meanings:
    """What the manuscript's own commands and environments mean at the place that is read (move_to)."""

    def __init__(self, files: Sequence[tuple[Definitions, Read]]) -> None:
        """files: what each file defines, and where it is read, in the order TeX opened them."""
        self._commands: Mapping[str, _Known] = _by_name(files, lambda defined: defined.commands)
        self._environments: Mapping[str, _Known] = _by_name(files, lambda defined: defined.environments)
        self._place: int = 0
        self._turns: list[int] = sorted(
            {place for names in (self._commands, self._environments) for known in names.values() if known.varies
             for place, _ in known.moments}
        )  # fmt: skip
        self._now: tuple[int, int] = 0, 0

    def move_to(self, place: int) -> None:
        """Go to the place that is read."""
        self._place = place
        self._now = bisect_left(self._turns, place), bisect_right(self._turns, place)

    @property
    def now(self) -> tuple[int, int]:
        """The stretch of places this one is in, all of which have the same meanings."""
        return self._now

    def varies(self, name: str, *, is_environment: bool) -> bool:
        """Whether name means one thing here and another there."""
        known = (self._environments if is_environment else self._commands).get(name)
        return known is not None and known.varies

    def environment(self, name: str) -> Definition | NotTaken | None:
        """What the environment name does here, None when the manuscript does not define it."""
        known = self._environments.get(name)
        found = None if known is None else _found(known, self._place, None)
        if known is None or found is None:
            return None
        match _held(known, found, self._place, None):
            case SameAs():
                return NotTaken()  # \let makes no environment
            case (Definition() | NotTaken()) as meaning:
                return meaning

    def command(self, name: str) -> tuple[str, Definition | NotTaken | None]:
        """What \\name does here: the name of the command that it was let be the same as, its own when it was not, and that
        one's definition, None when the manuscript has none that was read."""
        place, at = self._place, None
        for _ in range(SAME_AS_MAX):
            known = self._commands.get(name)
            found = None if known is None else _found(known, place, at)
            if known is None or found is None:
                return name, None
            match _held(known, found, place, at):
                case SameAs(name=other):
                    name, (place, at) = other, known.moments[found]
                case (Definition() | NotTaken()) as meaning:
                    return name, meaning
        return name, NotTaken()


def _found(known: _Known, place: int, at: int | None) -> int | None:
    """The number of the last definition read before the sign at `at` of what is read at place, or before the next place
    for None; when none is, the first for a call of a name of one meaning, else None."""
    behind = bisect_left(known.moments, (place + 1, -1) if at is None else (place, at))
    if behind:
        return behind - 1
    return None if known.varies or at is not None else 0


def _held(known: _Known, found: int, place: int, at: int | None) -> Definition | SameAs | NotTaken:
    """What the definition of that number (_found) says of the name there: nothing on its own line, where a call may stand
    before it."""
    is_told = known.is_one[found] or at is not None or known.moments[found][0] != place
    return known.meanings[found] if is_told else NotTaken()


def _by_name(
    files: Sequence[tuple[Definitions, Read]], of: Callable[[Definitions], Mapping[str, Sequence[Defined]]]
) -> dict[str, _Known]:
    """What is known of each name that the files define."""
    read: dict[str, list[tuple[int, int, Defined, bool]]] = {}
    for number, (definitions, where) in enumerate(files):
        for name, places in of(definitions).items():
            for defined in places:
                is_loose = defined.is_loose or where.is_loose
                read.setdefault(name, []).append((where.place(defined.at), number, defined, is_loose))
    return {name: _known(places) for name, places in read.items()}
