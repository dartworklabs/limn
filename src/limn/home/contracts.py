"""What the home's own parts ask of each other."""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeAlias

from limn.home.values import GroupId, InstanceName, Login, Moment, Paper, PaperId, PinCount, ReasonCode, ServeArg, Words


@dataclass(frozen=True)
class Launched:
    """How one paper's server is started: its command line, the socket it will listen on, and its state folder."""

    command: tuple[ServeArg, ...]
    socket: Path
    state: Path


@dataclass(frozen=True)
class CannotLaunch:
    """Why a paper's server is not started at all, such as documents another server is named for."""

    words: Words
    reason: ReasonCode = ReasonCode("cannot_start")


Launch: TypeAlias = Callable[[Paper], Launched | CannotLaunch]


@dataclass(frozen=True)
class Starting:
    """The server was started, or will be when its turn comes."""


@dataclass(frozen=True)
class Listening:
    """The server takes requests."""

    socket: Path


@dataclass(frozen=True)
class Stopped:
    """The server is not started again until a person asks. words says why, and is empty for one nobody started."""

    words: Words
    reason: ReasonCode = ReasonCode("crashed")


Condition: TypeAlias = Starting | Listening | Stopped


@dataclass(frozen=True)
class NoPaper:
    """No paper of this id is on the list."""


Reach: TypeAlias = Condition | NoPaper


@dataclass(frozen=True)
class CannotDo:
    """Why something a person asked for was not done: nothing has changed."""

    reason: ReasonCode
    words: Words


@dataclass(frozen=True)
class Everybody:
    """Everybody the home lets in."""


@dataclass(frozen=True)
class Chosen:
    """These people and groups, and the owners."""

    people: frozenset[Login] = frozenset()
    groups: frozenset[GroupId] = frozenset()


@dataclass(frozen=True)
class NotSaid:
    """Nobody said who is to see the paper."""


Wanted: TypeAlias = Everybody | Chosen | NotSaid


@dataclass(frozen=True)
class BackupStanding:
    """When the last whole backup was made, why the newest try made none, and whether it lies on the disk it is a copy
    of."""

    at: Moment | None
    trouble: CannotDo | None
    same_disk: bool


@dataclass(frozen=True)
class OtherInstance:
    """An instance of this account that is set up to serve a manuscript. state is its state folder, None while its config
    does not name one."""

    name: InstanceName
    state: Path | None


@dataclass(frozen=True)
class OtherHome:
    """Another home of this account that has a manuscript on its list, as which paper, and the state folder of that."""

    name: InstanceName
    paper: PaperId
    state: Path


Other: TypeAlias = OtherInstance | OtherHome


@dataclass(frozen=True)
class PinsOfHome:
    """Whoever brings an instance in wants the pins the home has of the paper already."""


@dataclass(frozen=True)
class PinsOfInstance:
    """They want the instance's pins; the home's are kept in a folder beside them."""


@dataclass(frozen=True)
class PinsNotSaid:
    """They did not say, and are asked where the two differ."""


WhosePins: TypeAlias = PinsOfHome | PinsOfInstance | PinsNotSaid


@dataclass(frozen=True)
class Arrival:
    """An instance that wants to come: as a paper, with its name, its state folder, and how many pins its own files say
    there are, and how many of them are open. whose says which pins the paper gets when the home has some of it, readers who is to see it."""

    paper: Paper
    instance: InstanceName
    state: Path
    pins: PinCount
    open: PinCount
    whose: WhosePins = field(default_factory=PinsNotSaid)
    readers: Wanted = field(default_factory=NotSaid)


@dataclass(frozen=True)
class Arrived:
    """The paper an instance became; kept are the folders with pins that the home has of the instance and that are not
    the paper's: those that made room for its own, and those of a paper that it was before from another source."""

    paper: Paper
    kept: tuple[Path, ...] = ()
