"""`limn wait`: ask a running server for its pin revision until pins wait for an agent and the person has stopped.

The server only answers the GETs it already has: `/api/meta?light=1` every POLL seconds, and `/api/pins` when the
revision changed. Neither counts as use of the instance, so waiting does not hold back an automatic update. What is
decided from the answers is in wait_rules.
"""

import http.client
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone, tzinfo
from zoneinfo import ZoneInfo

from limn.administration.api_client_service import Answer, call
from limn.administration.wait_answer_parse import NotLimn, ServerFacts, open_pins, server_facts
from limn.administration.wait_rules import decide, last_touched
from limn.administration.wait_values import Epoch, NothingToDo, OpenPin, Ready, Seconds, Stamp, StillWriting

POLL = 10.0  # seconds between two questions
PATIENCE = 30.0  # seconds the server may be silent
ROUND = 120.0  # seconds the questions of one round may take together: a long pin list over a slow line
LAST_ROUND = 10.0  # ... in the last round, so the command overruns its limit by about that at most
FIRST_ANSWER = 120.0  # how long a server that has never answered is given: a restart, not a wrong address


@dataclass(frozen=True)
class NoToken:
    """No token is configured: ask without one."""


@dataclass(frozen=True)
class Token:
    """The token to send."""

    value: str


@dataclass(frozen=True)
class TokenUnusable:
    """There is a token that must not be sent, and why."""

    why: str


@dataclass(frozen=True)
class NobodyListens:
    """The port the token would go to is closed: the server is down or restarting, and nothing is sent."""


TokenChoice = NoToken | Token | TokenUnusable | NobodyListens


@dataclass(frozen=True)
class Gone:
    """There is no such server any more, and why."""

    why: str


@dataclass(frozen=True)
class Advice:
    """What the reader of a failure can do about it: the token was refused, none was sent, or no answer came."""

    refused: str
    tokenless: str
    away: str


@dataclass(frozen=True)
class Target:
    """The server to ask. Before every request `base` says where it is now, since an instance can be given another
    port, and `token` what may be sent to that address: it checks who listens there now, not at the start.
    `same_clock` says that this command and the server read one clock, so a pin's age is known at once."""

    name: str
    base: Callable[[], str | Gone]
    token: Callable[[str], TokenChoice]
    same_clock: bool
    advice: Advice


@dataclass(frozen=True)
class Limits:
    """How long nobody must have touched a pin, and how long to wait in all, in seconds."""

    quiet: float
    timeout: float


@dataclass(frozen=True)
class Clock:
    """The clocks and the sleep the loop uses."""

    monotonic: Callable[[], float] = time.monotonic
    epoch: Callable[[], float] = time.time
    sleep: Callable[[float], None] = time.sleep


@dataclass(frozen=True)
class NoNewPins:
    """The time is up and no pin waits for an agent, or the person was still writing."""


@dataclass(frozen=True)
class Failed:
    """Waiting cannot go on, or ended while the server was away: what to tell the caller."""

    why: str


@dataclass(frozen=True)
class Away:
    """The server did not answer this time."""


def ask(target: Target, path: str, patience: float) -> Answer | Away | Failed:
    """One GET. A refusal, a redirect or a page that is not Limn's is Failed; no answer, or a server error as a proxy
    gives while the server restarts, is Away."""
    match target.base():
        case Gone(why):
            return Failed(why)
        case str(base):
            pass
    match target.token(base):
        case TokenUnusable(why):
            return Failed(why)
        case Token(value):
            token = value
        case NobodyListens():
            return Away()
        case NoToken():
            token = None
    try:
        answer = call(base, "GET", path, token, timeout=min(PATIENCE, patience), limit=patience)
    except (OSError, http.client.HTTPException):
        return Away()
    if answer.status in (401, 403):
        advice = target.advice.tokenless if token is None else target.advice.refused
        return Failed("%s refused this request (HTTP %d): %s" % (target.name, answer.status, advice))
    if answer.status >= 500 or answer.status == 429:
        return Away()
    if answer.status != 200:
        return Failed("%s is not a Limn server (HTTP %d)" % (base, answer.status))
    return answer


def machine_zone() -> tzinfo:
    """The time zone this machine is set to, whatever TZ says; UTC when it is set to none, as the C library has it."""
    try:
        with open("/etc/localtime", "rb") as file:
            return ZoneInfo.from_file(file)
    except (OSError, ValueError):
        return timezone.utc


def age(stamp: Stamp, now: float) -> float | None:
    """Seconds since a time this machine's server recorded, or None when it cannot be read or lies ahead.

    The text names no zone. The server may have the zone of this shell or, as a unit gets no TZ from one, the machine's;
    and in autumn one hour comes twice. The shortest of the possible ages counts: a person who has just written is
    never taken for one who stopped hours ago."""
    ages: list[float] = []
    try:
        written = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
        for zone in (None, machine_zone()):
            ages.extend(now - written.replace(tzinfo=zone, fold=fold).timestamp() for fold in (0, 1))
    except (ValueError, OverflowError, OSError):
        return None
    return min((seconds for seconds in ages if seconds >= 0), default=None)


@dataclass
class Watch:
    """What the loop has seen so far: the pins of revision `rev`, and the last touch with when it was first seen."""

    rev: str | None = None
    pins: tuple[OpenPin, ...] = ()
    touched: Stamp | None = None
    seen_at: float = 0.0


def refresh(target: Target, watch: Watch, clock: Clock, patience: float) -> Away | Failed | None:
    """Ask for the pin revision, read the pins when it changed, and check that the server takes us for an agent."""
    asked_at = clock.monotonic()
    match ask(target, "/api/meta?light=1", patience):
        case Away() | Failed() as missed:
            return missed
        case Answer(body=body):
            facts = server_facts(body)
    match facts:
        case NotLimn():
            return Failed("%s did not answer as a Limn server does" % target.name)
        case ServerFacts(pins_rev=rev, login=login, role=role):
            pass
    if role != "agent":
        return Failed(
            "%s takes this request for %s (%s), not for an agent, so it cannot tell which pins are answered: %s"
            % (target.name, login, role, target.advice.tokenless)
        )
    if rev == watch.rev:
        return None
    rest = asked_at + patience - clock.monotonic()
    if rest <= 0:
        return Away()
    match ask(target, "/api/pins", rest):
        case Away() | Failed() as missed:
            return missed
        case Answer(body=body):
            read = open_pins(body, login)
    match read:
        case NotLimn():
            return Failed("%s gave a pin list this version of limn cannot read" % target.name)
        case tuple() as pins:
            latest = last_touched(pins)
            if watch.rev is None or latest != watch.touched:
                watch.touched, watch.seen_at = latest, clock.monotonic()
            watch.rev, watch.pins = rev, pins
            return None


def untouched_for(target: Target, watch: Watch, clock: Clock) -> float:
    """Seconds since a pin was last touched. Without a shared clock it counts from the answer that first showed
    that touch, so the first answer waits the whole quiet time."""
    known = age(watch.touched, clock.epoch()) if watch.touched is not None and target.same_clock else None
    return known if known is not None else clock.monotonic() - watch.seen_at


def judge(target: Target, limits: Limits, watch: Watch, clock: Clock) -> Ready | StillWriting | NothingToDo:
    """What the pins read last say at this moment: time alone ends a claim and the quiet time."""
    quiet_for = Seconds(untouched_for(target, watch, clock))
    return decide(watch.pins, Epoch(clock.epoch()), quiet_for, Seconds(limits.quiet))


def wait_for_pins(target: Target, limits: Limits, clock: Clock) -> Ready | NoNewPins | Failed:
    """Wait until pins are ready for an agent, the time is up, or waiting is pointless. Two rounds of questions start at
    least POLL seconds apart, and the last one starts when the time is up. A limit shorter than POLL leaves time for one
    round only; its answer is then judged once more at the end."""
    deadline = clock.monotonic() + limits.timeout
    give_up = clock.monotonic() + FIRST_ANSWER
    watch = Watch()
    while True:
        asked_at = clock.monotonic()
        missed = refresh(target, watch, clock, min(ROUND, max(deadline - asked_at, LAST_ROUND)))
        match missed:
            case Failed():
                return missed
            case Away():
                if watch.rev is None and clock.monotonic() >= give_up:
                    return Failed(
                        "%s did not answer for %d seconds: %s" % (target.name, FIRST_ANSWER, target.advice.away)
                    )
            case None:
                match judge(target, limits, watch, clock):
                    case Ready() as ready:
                        return ready
                    case StillWriting() | NothingToDo():
                        pass
        left = deadline - clock.monotonic()
        if asked_at + POLL <= deadline:
            # One second more than two rounds, so that a late wake-up still leaves POLL seconds before the last one.
            clock.sleep(POLL if left > 2 * POLL + 1 else max(left, 0))
            continue
        if missed is not None:
            return Failed("%s stopped answering: %s" % (target.name, target.advice.away))
        clock.sleep(max(left, 0))
        match judge(target, limits, watch, clock):
            case Ready() as ready:
                return ready
            case StillWriting() | NothingToDo():
                return NoNewPins()
