"""Which of the definitions of a name holds where it is called. TeX takes the one it read last, and reads a manuscript in
the order that tex_order lays out.

The last definition read before the call holds, where the code tells that. It does not where one of those read before
stands in a group, an environment, a condition or another definition's text, where it stands on the line of the call, or
where two files that one line reads both have one: then what the call prints is not known (NotTaken), and no line is told
by a text that may not be there. Only where the name is new with a definition (\\newcommand) and all others are the same is
it that one everywhere: a call elsewhere would be an error. Any other may stand in for one of LaTeX's or of a package's,
which holds before it and where it does not."""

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
    up to the next, and whether that is known on the line of the definition too. before: what is known ahead of them all.
    settles: the first place from which the name means the same for good."""

    moments: Sequence[_Moment]
    meanings: Sequence[Definition | SameAs | NotTaken]
    is_told: Sequence[bool]
    before: Definition | SameAs | NotTaken | None
    settles: int


def _known(read: Iterable[tuple[int, int, Defined, bool]]) -> _Known:
    """What is known of a name defined so: of each definition its place, its file, itself and whether that file is loose.
    One that gives way is left out behind another that holds, or else is loose."""
    moments: list[_Moment] = []
    meanings: list[Definition | SameAs | NotTaken] = []
    is_told: list[bool] = []
    first: Definition | SameAs | NotTaken | None = None
    any_loose = is_held = is_anywhere = False  # is_held: whether the name has a meaning of the manuscript's for sure
    is_one, settles = True, 0
    for place, same_place in groupby(
        sorted(read, key=lambda each: (each[0], each[1], each[2].at)), lambda each: each[0]
    ):
        here = [*same_place]
        files = {file for _, file, _, _ in here}
        clashes = len(files) > 1 and any(each[2].meaning != here[0][2].meaning for each in here)
        was, was_held = meanings[-1] if meanings else None, is_held
        for _, _, defined, of_loose in here:
            if defined.gives_way and first is not None and not any_loose:
                continue
            is_anywhere = is_anywhere or (of_loose and first is None)
            first = defined.meaning if first is None else first
            any_loose = any_loose or defined.is_loose or of_loose or defined.gives_way or clashes
            is_held = is_held or defined.is_first or not any_loose
            was_held = was_held or defined.is_first
            is_one = is_one and defined.meaning == first
            moments.append((place, defined.at))
            is_told.append(is_one and was_held)
            meanings.append(defined.meaning if (is_one and is_held) or not any_loose else NotTaken())
        if meanings and (meanings[-1] != was or not is_told[-1]):
            settles = place + (not is_told[-1])
    before = meanings[0] if is_anywhere and is_one else None
    return _Known(moments, meanings, is_told, before, settles)


class Meanings:
    """What the manuscript's own commands and environments mean at the place that is read (move_to)."""

    def __init__(self, files: Sequence[tuple[Definitions, Read]]) -> None:
        """files: what each file defines, and where it is read, in the order TeX opened them."""
        self._commands: Mapping[str, _Known] = _by_name(files, lambda defined: defined.commands)
        self._environments: Mapping[str, _Known] = _by_name(files, lambda defined: defined.environments)
        self._place: int = 0
        self._turns: list[int] = sorted(
            {place for names in (self._commands, self._environments) for known in names.values()
             for place, _ in known.moments if place <= known.settles}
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
        """Whether name means one thing here and another further down."""
        known = (self._environments if is_environment else self._commands).get(name)
        return known is not None and self._place < known.settles

    def environment(self, name: str) -> Definition | NotTaken | None:
        """What the environment name does here, None when the manuscript does not define it."""
        known = self._environments.get(name)
        match None if known is None else _held(known, self._place, None)[0]:
            case SameAs():
                return NotTaken()  # \let makes no environment
            case (Definition() | NotTaken() | None) as meaning:
                return meaning

    def command(self, name: str) -> tuple[str, Definition | NotTaken | None]:
        """What \\name does here: the name of the command that it was let be the same as, its own when it was not, and that
        one's definition, None when the manuscript has none that was read."""
        place, at = self._place, None
        for _ in range(SAME_AS_MAX):
            known = self._commands.get(name)
            if known is None:
                return name, None
            meaning, moment = _held(known, place, at)
            match meaning:
                case SameAs(name=other):
                    name, (place, at) = other, moment
                case Definition() | NotTaken() | None:
                    return name, meaning
        return name, NotTaken()


def _held(known: _Known, place: int, at: int | None) -> tuple[Definition | SameAs | NotTaken | None, _Moment]:
    """What the name means before the sign at `at` of what is read at place, or anywhere there for None, and the moment it
    was given that. That is not known on the line of a definition, where a call may stand before it."""
    found = bisect_left(known.moments, (place + 1, -1) if at is None else (place, at)) - 1
    if found < 0:
        return known.before if at is None else None, known.moments[0]
    moment = known.moments[found]
    is_told = known.is_told[found] or at is not None or moment[0] != place
    return known.meanings[found] if is_told else NotTaken(), moment


def _by_name(
    files: Sequence[tuple[Definitions, Read]], of: Callable[[Definitions], Mapping[str, Sequence[Defined]]]
) -> dict[str, _Known]:
    """What is known of each name that the files define."""
    read: dict[str, list[tuple[int, int, Defined, bool]]] = {}
    for number, (definitions, where) in enumerate(files):
        for name, places in of(definitions).items():
            for defined in places:
                read.setdefault(name, []).append((where.place(defined.at), number, defined, where.is_loose))
    return {name: _known(places) for name, places in read.items()}
