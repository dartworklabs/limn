"""Papers that stopped following GitHub and can go on by themselves (docs/handbook/home.md, §새 커밋): the history was
written anew, or the branch is gone since its work was merged. The checkout is the home's own, so nothing is lost when it
is fetched whole."""

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from limn.home.adding_service import PaperDesk
from limn.home.summary_parse import Summary
from limn.home.values import FolderSource, GithubSource, PaperId, Ready

EACH = 60.0
PAUSE = 1800.0  # until the same paper is tried again: a repository may be large
GONE_PERHAPS = ("fetch_failed", "no_upstream")  # what git says of a branch that is not there, and of other things


@dataclass
class Mender:
    """Looks at every paper now and then. summaries says what their servers say, own whether nobody
    worked in a paper's checkout: one somebody did is left for a person to look at."""

    desk: PaperDesk
    summaries: Callable[[Sequence[PaperId]], Mapping[PaperId, Summary]]
    own: Callable[[PaperId], bool]
    clock: Callable[[], float] = time.monotonic
    _next: dict[PaperId, float] = field(default_factory=dict)

    def look(self) -> None:
        """Fetch anew what needs it."""
        papers = {
            paper.id: paper.source
            for paper in self.desk.listed()
            if type(paper.source) is GithubSource and type(paper.standing) is Ready
        }
        for wanted, summary in self.summaries(tuple(papers)).items():
            if summary.sync != "diverged" and summary.sync not in GONE_PERHAPS:
                self._next.pop(wanted, None)
                continue
            if self.clock() < self._next.get(wanted, 0.0):
                continue
            self._next[wanted] = self.clock() + PAUSE
            if self.own(wanted) and (summary.sync == "diverged" or self._moved(papers[wanted])):
                self.desk.say("[%s] its branch was rewritten or is gone: fetching the repository anew" % wanted)
                self.desk.refetch(wanted)

    def _moved(self, source: GithubSource | FolderSource) -> bool:
        """Whether GitHub has the paper on another branch than the one it follows."""
        match source:
            case GithubSource(branch=branch):
                now = self.desk.current(source)
                return type(now) is GithubSource and now.branch != branch
            case FolderSource():
                return False

    def watch(self, ending: threading.Event) -> None:
        """Look each minute until the home ends. A fault is said and the watch goes on."""
        while not ending.wait(EACH):
            try:
                self.look()
            except OSError as error:
                self.desk.say("could not look for papers that stopped following GitHub: %s" % error)
