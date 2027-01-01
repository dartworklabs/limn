"""What a home decides without asking anyone: a new paper's id, which of its papers an added manuscript is, the order of
the list, and how long a server that died waits for its next start."""

import re
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass

from limn.home.values import (
    FolderSource,
    GithubSource,
    MainFile,
    Moment,
    Paper,
    PaperId,
    Papers,
    Removed,
    RepositoryName,
    Source,
)

ID_MAX = 40
ID_RE = re.compile(r"[a-z0-9-]{1,40}")
NAMELESS = PaperId("paper")  # the id of a repository whose name has no letter an id may hold


def paper_id(source: Source) -> PaperId:
    """The id a paper of source would like: its repository's or folder's name."""
    match source:
        case GithubSource(name=name):
            return id_of(name)
        case FolderSource(folder=folder):
            return id_of(RepositoryName("/" + folder.name))


def id_of(name: RepositoryName) -> PaperId:
    """The id in a repository's name: its letters in lower case, anything else as one dash."""
    plain = re.sub(r"[^a-z0-9]+", "-", name.rpartition("/")[2].lower()).strip("-")
    return PaperId(plain[:ID_MAX].strip("-")) if plain else NAMELESS


def free_id(wanted: PaperId, used: Collection[PaperId]) -> PaperId:
    """wanted, or wanted-2, wanted-3 and so on while a paper has it or had it: a link to one paper never opens another."""
    if wanted not in used:
        return wanted
    number = 2
    while True:
        end = "-%d" % number
        numbered = PaperId(wanted[: ID_MAX - len(end)].rstrip("-") + end)
        if numbered not in used:
            return numbered
        number += 1


def same_manuscript(one: Source, main: MainFile, other: Source, other_main: MainFile) -> bool:
    """Whether both main files are one: of one repository, whatever it is called now, counted from its root; or one file
    of this machine, whichever folder above it was named."""
    match one, other:
        case GithubSource(number=a), GithubSource(number=b):
            return a == b and main == other_main
        case FolderSource(folder=x), FolderSource(folder=y):
            return x / main == y / other_main
        case ((GithubSource() | FolderSource()), (GithubSource() | FolderSource())):
            return False


def share_files(one: Source, other: Source) -> bool:
    """Whether a paper of the one shows files of the other: both are of one repository, or one folder holds the other."""
    match one, other:
        case GithubSource(number=a), GithubSource(number=b):
            return a == b
        case FolderSource(folder=x), FolderSource(folder=y):
            return x.is_relative_to(y) or y.is_relative_to(x)
        case ((GithubSource() | FolderSource()), (GithubSource() | FolderSource())):
            return False


def main_below_root(paper: Paper) -> MainFile:
    """The paper's main file counted from the root of its repository, or from its folder."""
    return paper.main if paper.inside == "." else MainFile("%s/%s" % (paper.inside, paper.main))


def paper_of(papers: Papers, source: Source, main: MainFile) -> Paper | None:
    """The paper this manuscript already is: the one on the list, else one that was taken off it."""
    same = [one for one in papers.listed if same_manuscript(one.source, main_below_root(one), source, main)]
    return next((paper for paper in same if not listed_no_more(paper)), same[-1] if same else None)


def counts_from_elsewhere(paper: Paper, source: Source) -> bool:
    """Whether the paper's pins count their paths from another folder than that of source: its repository was brought in
    with a folder inside it as the manuscript's, or another folder above the same file was named."""
    match paper.source, source:
        case FolderSource(folder=x), FolderSource(folder=y):
            return x != y
        case ((GithubSource() | FolderSource()), (GithubSource() | FolderSource())):
            return paper.inside != "."


def counts_alike(one: Paper, other: Paper) -> bool:
    """Whether the pins of two papers of one manuscript count their paths from the same folder."""
    match one.source, other.source:
        case FolderSource(folder=x), FolderSource(folder=y):
            return x == y
        case ((GithubSource() | FolderSource()), (GithubSource() | FolderSource())):
            return one.inside == other.inside


def listed_no_more(paper: Paper) -> bool:
    """Whether the paper was taken off the list."""
    match paper.standing:
        case Removed():
            return True
        case object():
            return False


@dataclass(frozen=True)
class Row:
    """What decides a paper's place in the list: whether the reader has pins to look at there, and when it changed."""

    id: PaperId
    waits: bool
    updated: Moment | None


def in_order(rows: Iterable[Row]) -> tuple[PaperId, ...]:
    """The papers with something to look at first, and the latest changed first in both parts. A paper nothing is known
    of comes last of its part."""
    by_time = sorted(rows, key=lambda row: row.updated or "", reverse=True)
    return tuple(row.id for row in sorted(by_time, key=lambda row: not row.waits))


@dataclass(frozen=True)
class Seconds:
    """A length of time, or a moment of a clock that only goes forward."""

    count: float


@dataclass(frozen=True)
class RestartAfter:
    """Start it again after this long."""

    wait: Seconds


@dataclass(frozen=True)
class GiveUp:
    """It died too often: a person has to start it."""


DEATHS_MAX = 5
DEATHS_WITHIN = Seconds(600)
WAIT_MAX = Seconds(60)


def after_death(deaths: Sequence[Seconds]) -> RestartAfter | GiveUp:
    """What follows the last of deaths: a wait that doubles from a second to a minute, and no start after the fifth
    death within ten minutes."""
    lately = [one for one in deaths if deaths[-1].count - one.count < DEATHS_WITHIN.count]
    if len(lately) >= DEATHS_MAX:
        return GiveUp()
    return RestartAfter(Seconds(min(WAIT_MAX.count, 2.0 ** (len(lately) - 1))))
