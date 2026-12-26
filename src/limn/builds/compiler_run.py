"""What a compiler that writes a line map left (limn.builds.mapped_build.compile_mapped)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TypeAlias

from limn.builds.values import LatexError


@dataclass(frozen=True)
class Produced:
    """A finished run, whose document.pdf lies in the build's folder: the line map as text, the lines of the sources it
    was drawn from, the number of pages, and which files of the snapshot it read."""

    lines: str
    sources: Mapping[str, list[str]]
    pages: int
    reads: frozenset[str]


@dataclass(frozen=True)
class CompilerLate:
    """The run was stopped at the time limit."""


@dataclass(frozen=True)
class CompilerFailed:
    """The run gave nothing to publish, and why, for a person. errors: what the compiler says is wrong in the manuscript."""

    why: str
    errors: Sequence[LatexError] = ()


Made: TypeAlias = Produced | CompilerLate | CompilerFailed


@dataclass(frozen=True)
class CompilerRun:
    """A compiler's run: the end of its log, and what it made."""

    log: str
    made: Made
