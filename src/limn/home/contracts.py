"""What the home's own parts ask of each other."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeAlias

from limn.home.values import InstanceName, Moment, Paper, PinCount, ReasonCode, ServeArg, Words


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
class BackupStanding:
    """When the last whole backup was made, why the newest try made none, and whether it lies on the disk it is a copy
    of."""

    at: Moment | None
    trouble: CannotDo | None
    same_disk: bool


@dataclass(frozen=True)
class Arrival:
    """An instance that wants to come: as a paper, with its name, its state folder, and how many pins its own files say
    there are, and how many of them are open. replace is set when its pins may take the place of others that the home
    has of the paper."""

    paper: Paper
    instance: InstanceName
    state: Path
    pins: PinCount
    open: PinCount
    replace: bool = False


@dataclass(frozen=True)
class Arrived:
    """The paper an instance became; kept is the folder with the pins that were in the place of its own."""

    paper: Paper
    kept: Path | None = None
