"""Where a request to a home goes: one of the home's own paths, or a path of one paper (docs/handbook/home.md, §주소).

The target is taken as it was sent. Nothing in it is decoded or tidied up, so that what was judged here is what the
paper's server gets."""

import re
from dataclasses import dataclass
from urllib.parse import quote

from limn.home.values import PaperId

PAPER_PATH = re.compile(r"/p/([a-z0-9-]{1,40})(/.*)?", re.DOTALL)
INSIDE = "/_home/"  # what only the home itself asks of a paper's server (limn.web.home_handler)
DOUBTFUL = re.compile(
    r"(?:^|/)(?:\.|%2e){1,2}(?:/|$)|//|%2f|%5c|%00|\\", re.IGNORECASE
)  # two programs may read it in two ways
PLAIN = "".join(chr(code) for code in range(0x21, 0x7F))


@dataclass(frozen=True)
class HomePath:
    """One of the home's own paths."""

    path: str
    query: str


@dataclass(frozen=True)
class PaperPath:
    """A path of a paper: target is what its server is asked, its query included."""

    paper: PaperId
    path: str
    query: str

    @property
    def target(self) -> str:
        """The request target for the paper's server, its bytes outside ASCII written as %XX."""
        return quote(self.path + ("?" + self.query if self.query else ""), safe=PLAIN, encoding="latin-1")


@dataclass(frozen=True)
class PaperWithoutSlash:
    """/p/<id>, which is sent on to the paper's page."""

    paper: PaperId


@dataclass(frozen=True)
class Nowhere:
    """A target that names nothing here."""


Target = HomePath | PaperPath | PaperWithoutSlash | Nowhere


def target_of(sent: str, only: PaperId | None = None) -> Target:
    """Where the request target sent goes. only is the paper whose old address the request came to: there a path without
    /p/ is that paper's, as before it moved, and no other paper is named."""
    path, _, query = sent.partition("?")
    if not path.startswith("/"):
        return Nowhere()
    named = PAPER_PATH.fullmatch(path)
    if named is None:
        return HomePath(path, query) if only is None else _below(only, path, query)
    paper = PaperId(named[1])
    if only is not None and paper != only:
        return Nowhere()
    if named[2] is None:
        return PaperWithoutSlash(paper)
    return _below(paper, named[2], query)


def _below(paper: PaperId, path: str, query: str) -> PaperPath | Nowhere:
    """A path of the paper, unless it is one only the home asks for, or one that two programs may read differently."""
    if path.startswith(INSIDE) or path == INSIDE.rstrip("/") or DOUBTFUL.search(path) is not None:
        return Nowhere()
    return PaperPath(paper, path, query)
