"""Which paper of the connected homes the working directory belongs to."""

from collections.abc import Sequence
from dataclasses import dataclass

from limn.connect.values import Checkout, KnownPaper


@dataclass(frozen=True)
class OnePaper:
    """Exactly this one."""

    paper: KnownPaper


@dataclass(frozen=True)
class NoPaper:
    """No home has a paper of this repository."""


@dataclass(frozen=True)
class SeveralPapers:
    """The repository has these, and the working directory does not tell which is meant."""

    papers: tuple[KnownPaper, ...]


def paper_here(papers: Sequence[KnownPaper], checkout: Checkout) -> OnePaper | NoPaper | SeveralPapers:
    """The paper of the checkout's repository. Among several, the one whose manuscript folder is the innermost around the
    working directory; a manuscript folder below the working directory counts as well, so the top of a repository with two
    papers names neither."""
    same = tuple(paper for paper in papers if paper.repository == checkout.repository)
    if len(same) <= 1:
        return OnePaper(same[0]) if same else NoPaper()
    around = [paper for paper in same if checkout.here.is_relative_to(paper.main.parent)]
    innermost = max((len(paper.main.parent.parts) for paper in around), default=0)
    meant = [
        paper
        for paper in same
        if (paper in around and len(paper.main.parent.parts) == innermost)
        or (paper not in around and paper.main.parent.is_relative_to(checkout.here))
    ]
    return OnePaper(meant[0]) if len(meant) == 1 else SeveralPapers(same)
