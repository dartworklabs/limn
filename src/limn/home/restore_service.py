"""Pins put back from a backup (docs/handbook/home.md, §백업). People and tokens never come back with them: an old list
would let in who was sent away."""

import threading
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from pathlib import Path

from limn.home.agents_service import HOME
from limn.home.archive_store import ArchiveUnusable, clear, papers_of_backup, pin_lines, unpack
from limn.home.contracts import CannotDo
from limn.home.launch_service import Folders
from limn.home.papers_store import Registry
from limn.home.readers_service import PaperReaders
from limn.home.rules import listed_no_more
from limn.home.state_service import NOBODY_KNOWS, UNLISTED, highest_number, put_state, same_instance, stamp_of
from limn.home.values import (
    Connecting,
    FolderSource,
    GithubSource,
    Moment,
    Origin,
    Paper,
    PaperId,
    Papers,
    Ready,
    ReasonCode,
    Standing,
    Words,
)
from limn.runtime.paths import READERS_FILE
from limn.security.readers_store import read_readers

BUSY = CannotDo(ReasonCode("busy"), Words("다른 백업을 되살리는 중입니다. 끝난 뒤 다시 하세요."))


@dataclass(frozen=True)
class PutBack:
    """A paper whose pins came back: how many, where those it had are kept now, and the paper as the backup names it when
    it was not on the list: its folder is opened to others from then on, to everyone unless it is limited, so whoever
    restores is told."""

    paper: PaperId
    pins: int
    kept: Path | None
    added: Paper | None = None
    limited: bool = False


@dataclass(frozen=True)
class Restorer:
    """Puts papers back. readers limits one that comes onto the list as it was limited when the backup was made. apart gives one paper's folders to whoever asks, its server ended; begin starts it again; moved
    is called when papers came onto the list."""

    folders: Folders
    registry: Registry
    readers: PaperReaders
    apart: Callable[[PaperId], AbstractContextManager[None]]
    begin: Callable[[PaperId], None]
    now: Callable[[], Moment]
    one: threading.Lock = field(default_factory=threading.Lock)  # one restore at a time: they unpack to one folder

    def __call__(self, archive: Path, only: PaperId | None) -> tuple[PutBack, ...] | CannotDo:
        """Put back every paper of the archive, or the one. Nothing changes unless the whole archive is sound."""
        if not self.one.acquire(blocking=False):
            return BUSY
        try:
            return self._restored(archive, only)
        finally:
            self.one.release()

    def _restored(self, archive: Path, only: PaperId | None) -> tuple[PutBack, ...] | CannotDo:
        """Unpack, look at everything, then put one paper after the other. When one cannot be put the answer names those
        that were."""
        fresh, back = self.folders.data / ".restore", list[PutBack]()
        clear(fresh)
        try:
            contents = unpack(archive, lambda name: fresh / name)
            if only is not None and only not in contents.pins:
                return CannotDo(ReasonCode("not_found"), Words("그 백업에는 없는 논문입니다: %s" % only))
            listed, readers = papers_of_backup(fresh), read_readers(fresh / "access" / READERS_FILE)
            wanted = tuple(contents.pins) if only is None else (only,)
            for paper in wanted:
                highest_number(self.folders, paper, _state_in(fresh, paper))
            for paper in wanted:
                held = self.registry.now().named(paper)
                comes = held is None or listed_no_more(held)
                if comes and (why := self.readers.as_backed_up(paper, readers, HOME)) is not None:
                    return _not_back(why.words, back)
                back.append(self._put(paper, listed, fresh, only is not None))
            return tuple(back)
        except (ArchiveUnusable, OSError, ValueError) as error:
            return _not_back(str(error), back)
        finally:
            clear(fresh)

    def _put(self, wanted: PaperId, backed_up: Papers, fresh: Path, asked_for: bool) -> PutBack:
        """Put one paper's state in its place, and the paper on the list when the list lost it, or when it was taken off
        and is asked for by name."""
        state = _state_in(fresh, wanted)
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        (state / UNLISTED).unlink(missing_ok=True)  # a backup made in the moment before an import was done
        pins, stamp = pin_lines(state / "pins.jsonl"), stamp_of(self.now())
        saved, added = backed_up.named(wanted), list[Paper]()

        def doubted(papers: Papers) -> Papers:
            """The list while nobody knows what the instance has that the paper lacks: were the home to end between the
            two steps, the next one to bring it in is asked."""
            return _with_origin(papers, wanted, lambda origin: replace(origin, pins=NOBODY_KNOWS))

        def listed(papers: Papers) -> Papers:
            """The list with the paper on it, as an instance that had these pins when the backup was made."""
            papers = _with_origin(papers, wanted, lambda origin: _as_backed_up(origin, saved))
            held = papers.named(wanted)
            if held is not None and not (asked_for and listed_no_more(held)):
                return papers
            paper = held or saved
            if paper is None:
                return papers
            standing = paper.standing if held is None and listed_no_more(paper) and not asked_for else _again(paper)
            added.append(replace(paper, standing=standing, former=None))
            return papers.with_paper(added[-1])

        try:
            with self.apart(wanted):
                self.registry.change(doubted)
                kept = put_state(self.folders, wanted, state, stamp)
            self.registry.change(listed)
        finally:
            self.begin(wanted)  # its server was ended, whatever came of it
        return PutBack(wanted, pins, kept, added[-1] if added else None, self.readers.limits(wanted))


def _not_back(why: str, back: Sequence[PutBack]) -> CannotDo:
    """A restore that stopped, with the papers that were put back before it did."""
    done = " 그 전에 되살린 논문: %s" % ", ".join(one.paper for one in back) if back else ""
    return CannotDo(ReasonCode("restore_failed"), Words("백업을 되살리지 못했습니다: %s.%s" % (why, done)))


def _with_origin(papers: Papers, wanted: PaperId, change: Callable[[Origin], Origin]) -> Papers:
    """papers with change's answer for the instance that a paper came from; the same ones when it came from none."""
    held = papers.named(wanted)
    if held is None or held.origin is None:
        return papers
    return papers.with_paper(replace(held, origin=change(held.origin)))


def _as_backed_up(origin: Origin, saved: Paper | None) -> Origin:
    """The instance with the pins it had given to the paper when the backup was made. Nobody knows them when the backup
    does not say: what the instance had then is not what it has now."""
    if saved is not None and saved.origin is not None and same_instance(saved.origin, origin):
        return saved.origin
    return replace(origin, pins=NOBODY_KNOWS)


def _state_in(fresh: Path, paper: PaperId) -> Path:
    """Where a paper's state is in an unpacked backup."""
    return fresh / "papers" / paper / "state"


def _again(paper: Paper) -> Standing:
    """Where a paper stands that comes back: a repository is fetched anew."""
    match paper.source:
        case GithubSource():
            return Connecting()
        case FolderSource():
            return Ready()
