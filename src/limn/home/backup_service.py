"""The daily copy of what a home cannot make again (docs/handbook/home.md, §백업): its list, its people and every paper's
pins, in one file that was read back before it got its name."""

import os
import re
import shutil
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from limn.home.archive_store import ArchiveUnusable, pack
from limn.home.contracts import BackupStanding, CannotDo
from limn.home.settings_parse import BackupPlan, HomeSettings
from limn.home.settings_store import SettingsUnusable
from limn.home.values import Moment, PaperId, ReasonCode, Words

LOOK = 30.0  # seconds between looks at the clock
RETRY = 3600.0  # seconds until one that failed is tried again
KEPT_ANYWAY = 7  # the newest backups, which no clock makes old
KEPT_OF_THE_HOME = ("papers.json", "settings.json", "links.json")
# Never github.json, which opens GitHub.
KEPT_OF_ACCESS = ("people.json", "access.json", "readers.json", "tokens.json", "audit.jsonl")
STAMP = "%Y%m%d-%H%M%S"
NAME = re.compile(r"limn-(?P<home>[a-z0-9-]+)-(?P<at>[0-9]{8}-[0-9]{6})\.tar\.gz")


def made_at(name: str, home: str) -> datetime | None:
    """When the backup file of this name was made; None for a file that is no backup of home."""
    found = NAME.fullmatch(name)
    if found is None or found["home"] != home:
        return None
    try:
        return datetime.strptime(found["at"], STAMP)  # noqa: DTZ007 - this server's own clock, as every stored moment
    except ValueError:
        return None


def last_turn(plan: BackupPlan, now: datetime) -> datetime:
    """The last moment at or before now when a backup should have been made."""
    hour, minute = (int(part) for part in plan.at.split(":"))
    today = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return today if today <= now else today - timedelta(days=1)


def outdated(made: Sequence[datetime], keep_days: int, now: datetime) -> tuple[datetime, ...]:
    """The backups to delete: older than keep_days, and never the newest few. A clock that jumped ahead makes every one
    look old; one dated later than now was made by such a clock, and is neither counted nor deleted."""
    past = [one for one in sorted(made) if one <= now]
    return tuple(one for one in past[: -min(KEPT_ANYWAY, keep_days)] if now - one > timedelta(days=keep_days))


def newest_of(made: Iterable[datetime], now: datetime) -> datetime | None:
    """The latest backup that was made before now."""
    return max((one for one in made if one <= now), default=None)


@dataclass
class Backups:
    """The backups of a home. settings reads the plan and raises SettingsUnusable; papers names every paper that has
    pins, listed or not; copy puts one paper's state into a new folder or says why it could not."""

    data: Path
    name: str
    version: str
    settings: Callable[[], HomeSettings]
    papers: Callable[[], Sequence[PaperId]]
    copy: Callable[[PaperId, Path], CannotDo | None]
    say: Callable[[str], None]
    clock: Callable[[], datetime] = lambda: datetime.now().astimezone().replace(tzinfo=None)
    _making: threading.Lock = field(default_factory=threading.Lock)
    _ending: threading.Event = field(default_factory=threading.Event)
    _standing: BackupStanding = field(default_factory=lambda: BackupStanding(None, None, False))
    _trouble: CannotDo | None = None
    _tried: float | None = None  # when the last one failed, on a clock that only goes forward

    def standing(self) -> BackupStanding:
        """How it stands, as the last look found it."""
        return self._standing

    def busy(self) -> bool:
        """Whether one is being made."""
        return self._making.locked()

    def _place(self, plan: BackupPlan) -> Path | CannotDo:
        """The folder of the backups. One the administrator chose must be there: made anew, it could be the empty place
        where a disk is not mounted."""
        if plan.folder is None:
            own = self.data / "backups"
            own.mkdir(mode=0o700, exist_ok=True)
            return own
        if not plan.folder.is_dir():
            return CannotDo(ReasonCode("backup_failed"), Words("백업할 폴더가 없습니다: %s" % plan.folder))
        return plan.folder

    def _made(self, place: Path) -> dict[datetime, Path]:
        """The backups that are there."""
        found = {made_at(path.name, self.name): path for path in place.iterdir()}
        return {at: path for at, path in found.items() if at is not None}

    def look(self) -> None:
        """See how the backups stand, and make one when it is time."""
        try:
            plan = self.settings().backup
            place = self._place(plan)
            match place:
                case Path():
                    made = self._made(place)
                case CannotDo():
                    made = dict[datetime, Path]()
        except (SettingsUnusable, OSError) as error:
            self._trouble = _failed(error)
            self._standing = BackupStanding(self._standing.at, self._trouble, self._standing.same_disk)
            return
        now = self.clock()
        newest = newest_of(made, now)
        self._stand(newest, place)
        waits = self._tried is not None and time.monotonic() - self._tried < RETRY
        due = newest is None or newest < last_turn(plan, now)
        if due and not waits and self.papers():
            self.make()

    def _stand(self, newest: datetime | None, place: Path | CannotDo) -> None:
        """Keep how they stand."""
        at = None if newest is None else Moment(newest.strftime("%Y-%m-%d %H:%M:%S"))
        match place:
            case CannotDo() as trouble:
                self._standing = BackupStanding(at, trouble, False)
            case Path():
                same = place.stat().st_dev == self.data.stat().st_dev
                self._standing = BackupStanding(at, self._trouble, same)

    def make(self) -> Path | CannotDo:
        """Make one now. What it is called appears only once it was read back whole."""
        with self._making:
            try:
                made = self._make()
            except (SettingsUnusable, ArchiveUnusable, OSError) as error:
                made = _failed(error)
            match made:
                case CannotDo(words=words) as why:
                    self._trouble, self._tried = why, time.monotonic()
                    self.say("backup failed: %s" % words)
                    self._standing = BackupStanding(self._standing.at, why, self._standing.same_disk)
                case Path():
                    self._trouble, self._tried = None, None
                    self.say("backup made: %s" % made)
                    self._stand(made_at(made.name, self.name), made.parent)
            return made

    def _make(self) -> Path | CannotDo:
        """Copy, pack, read back, name, and only then delete the old ones."""
        plan = self.settings().backup
        place = self._place(plan)
        match place:
            case CannotDo():
                return place
            case Path():
                pass
        work, now = self.data / ".backup", self.clock()
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(mode=0o700)
        try:
            for left in place.glob(".limn-%s-*.part" % self.name):  # of a home that ended while it packed
                left.unlink(missing_ok=True)
            papers = self.papers()
            for paper in papers:
                if (why := self.copy(paper, work / "papers" / paper / "state")) is not None:
                    return why
            _copy_files(self.data, work, KEPT_OF_THE_HOME)
            _copy_files(self.data / "access", work / "access", KEPT_OF_ACCESS)
            path = place / ("limn-%s-%s.tar.gz" % (self.name, now.strftime(STAMP)))
            pack(work, path, self.name, self.version, Moment(now.strftime("%Y-%m-%d %H:%M:%S")), papers)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        made = self._made(place)
        for old in outdated(tuple(made), plan.keep_days, now):
            made[old].unlink(missing_ok=True)
        return path

    def watch(self) -> None:
        """Look until end()."""
        self.look()
        while not self._ending.wait(LOOK):
            self.look()

    def end(self) -> None:
        """Look no more."""
        self._ending.set()


def _failed(error: Exception) -> CannotDo:
    """A backup that was not made because of error."""
    return CannotDo(ReasonCode("backup_failed"), Words("백업하지 못했습니다: %s" % error))


def _copy_files(source: Path, to: Path, names: Sequence[str]) -> None:
    """Copy these files of source that are there. Each is replaced whole by whoever writes it, so each is whole."""
    to.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name in names:
        path = source / name
        if path.is_file() and not path.is_symlink():
            shutil.copyfile(path, to / name)
            os.chmod(to / name, 0o600)
