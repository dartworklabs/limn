"""Pins put back from a backup (docs/handbook/home.md, §백업). People and tokens never come back with them: an old list
would let in who was sent away."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from pathlib import Path

from limn.home.archive_store import ArchiveUnusable, clear, papers_of_backup, pin_lines, unpack
from limn.home.contracts import CannotDo
from limn.home.launch_service import Folders
from limn.home.papers_store import Registry
from limn.home.rules import listed_no_more
from limn.home.state_service import put_state
from limn.home.values import (
    Connecting,
    FolderSource,
    GithubSource,
    Moment,
    Paper,
    PaperId,
    Papers,
    Ready,
    ReasonCode,
    Standing,
    Words,
)


@dataclass(frozen=True)
class PutBack:
    """A paper whose pins came back: how many, where those it had are kept now, and the paper as the backup names it when
    it was not on the list: its folder is opened to everyone from then on, so whoever restores is told."""

    paper: PaperId
    pins: int
    kept: Path | None
    added: Paper | None = None


@dataclass(frozen=True)
class Restorer:
    """Puts papers back. apart gives one paper's folders to whoever asks, its server ended; begin starts it again; moved
    is called when papers came onto the list."""

    folders: Folders
    registry: Registry
    apart: Callable[[PaperId], AbstractContextManager[None]]
    begin: Callable[[PaperId], None]
    now: Callable[[], Moment]

    def __call__(self, archive: Path, only: PaperId | None) -> tuple[PutBack, ...] | CannotDo:
        """Put back every paper of the archive, or the one. Nothing changes unless the whole archive is sound."""
        fresh = self.folders.data / ".restore"
        clear(fresh)
        try:
            contents = unpack(archive, lambda name: fresh / name)
            if only is not None and only not in contents.pins:
                return CannotDo(ReasonCode("not_found"), Words("그 백업에는 없는 논문입니다: %s" % only))
            listed = papers_of_backup(fresh)
            wanted = tuple(contents.pins) if only is None else (only,)
            return tuple(self._put(paper, listed, fresh, only is not None) for paper in wanted)
        except (ArchiveUnusable, OSError, ValueError) as error:
            return CannotDo(ReasonCode("restore_failed"), Words("백업을 되살리지 못했습니다: %s" % error))
        finally:
            clear(fresh)

    def _put(self, wanted: PaperId, backed_up: Papers, fresh: Path, asked_for: bool) -> PutBack:
        """Put one paper's state in its place, and the paper on the list when the list lost it, or when it was taken off
        and is asked for by name."""
        state = fresh / "papers" / wanted / "state"
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        pins, stamp = pin_lines(state / "pins.jsonl"), self.now().replace("-", "").replace(":", "").replace(" ", "-")
        with self.apart(wanted):
            kept = put_state(self.folders, wanted, state, stamp)

        added: list[Paper] = []

        def listed(papers: Papers) -> Papers:
            """The list with the paper on it."""
            held = papers.named(wanted)
            if held is not None and not (asked_for and listed_no_more(held)):
                return papers
            paper = held or backed_up.named(wanted)
            if paper is None:
                return papers
            standing = paper.standing if held is None and listed_no_more(paper) and not asked_for else _again(paper)
            added.append(replace(paper, standing=standing, former=None))
            return papers.with_paper(added[-1])

        self.registry.change(listed)
        self.begin(wanted)
        return PutBack(wanted, pins, kept, added[-1] if added else None)


def _again(paper: Paper) -> Standing:
    """Where a paper stands that comes back: a repository is fetched anew."""
    match paper.source:
        case GithubSource():
            return Connecting()
        case FolderSource():
            return Ready()
