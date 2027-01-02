"""Parse the server's systemd STATUS heartbeat without consulting the process or the clock."""

import re
from dataclasses import dataclass

_SIGNAL = re.compile(
    r"limn-v1 ([0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9}) ([1-9][0-9]{0,9}) ([0-9]{1,12}) ([0-9]{1,12}) ([01])"
)


@dataclass(frozen=True)
class Idle:
    """The matching process had no work or use in the fifteen minutes before its sample."""

    version: str


@dataclass(frozen=True)
class Busy:
    """A matching process is serving a request or running a build."""

    version: str


@dataclass(frozen=True)
class Recent:
    """A matching process is up but its last activity is still within the grace period."""

    version: str
    last_use: int


@dataclass(frozen=True)
class InvalidSignal:
    """The signal is absent, malformed, or belongs to a different process."""


@dataclass(frozen=True)
class StaleSignal:
    """More than four five-second heartbeat intervals have elapsed. The process is still the one that reported."""

    version: str


def parse_signal(text: str, *, pid: int, now: int) -> Idle | Busy | Recent | InvalidSignal | StaleSignal:
    """Check systemd MainPID and monotonic seconds before accepting any version or idle claim."""
    match = _SIGNAL.fullmatch(text)
    if match is None or int(match[2]) != pid:
        return InvalidSignal()
    stamp, last = int(match[3]), int(match[4])
    if not last <= stamp <= now:
        return InvalidSignal()
    if now - stamp > 20:
        return StaleSignal(match[1])
    if match[5] == "1":
        return Busy(match[1])
    if stamp - last < 900:
        return Recent(match[1], last)
    return Idle(match[1])
