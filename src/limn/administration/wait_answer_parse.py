"""The JSON of GET /api/meta?light=1 and GET /api/pins -> what `limn wait` decides on."""

import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeGuard

from limn.administration.wait_values import AgentPost, Epoch, Login, OpenPin, PersonPost, PinNumber, Stamp

_loads: Callable[[bytes], object] = json.loads
_STAMP = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
# The person fields of a pin record: when it happened -> who did it, and the thread entry the server may have written
# with it. An assignment is recorded as an edit.
_CHANGES = {
    "edited_at": ("edited_by", "assign"),
    "reopened_at": ("reopened_by", "reopen"),
    "restored_at": ("restored_by", None),
}


@dataclass(frozen=True)
class ServerFacts:
    """Who the server takes this request for, and the revision of its pin file."""

    pins_rev: str
    login: str
    role: str


@dataclass(frozen=True)
class NotLimn:
    """The answer is not one a Limn server gives."""


def _is_object(value: object) -> TypeGuard[dict[str, object]]:
    """Is value a JSON object (a dict as json.loads makes it, whose keys are strings)?"""
    return isinstance(value, dict)


def _is_list(value: object) -> TypeGuard[list[object]]:
    """Is value a JSON array?"""
    return isinstance(value, list)


def _decode(body: bytes) -> object:
    """The decoded body, or None when it is not JSON."""
    try:
        return _loads(body)
    except (ValueError, RecursionError):
        return None


def server_facts(body: bytes) -> ServerFacts | NotLimn:
    """GET /api/meta?light=1 -> the caller's identity and the pin revision."""
    meta = _decode(body)
    if not _is_object(meta):
        return NotLimn()
    rev, me = meta.get("pins_rev"), meta.get("me")
    if not isinstance(rev, str) or not _is_object(me):
        return NotLimn()
    login, role = me.get("login"), me.get("role")
    if not isinstance(login, str) or not isinstance(role, str):
        return NotLimn()
    return ServerFacts(rev, login, role)


def _login(actor: object) -> str | None:
    """The login of a recorded identity, or None when the record names nobody."""
    login = actor.get("login") if _is_object(actor) else None
    return login if isinstance(login, str) else None


def _is_agent(actor: object, own_login: str) -> bool:
    """Did an agent do it: a token's identity, the headerless loopback agent, or whoever this command is? The rule of
    limn.security.access.is_agent_actor, plus a person account whose role is agent when that is the caller."""
    login = _login(actor)
    return login is None or login in ("local", own_login) or login.startswith("agent:")


def _stamp(value: object) -> Stamp | None:
    """A recorded time, or None for anything else."""
    return Stamp(value) if isinstance(value, str) and _STAMP.fullmatch(value) else None


def _epoch(value: object) -> Epoch | None:
    """A recorded epoch time, or None for anything else. A number too large for a float lies after or before every
    clock, by its sign."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    try:
        return Epoch(float(value))
    except OverflowError:
        return Epoch(math.inf if value > 0 else -math.inf)


def _pin(record: object, own_login: str) -> OpenPin | None:
    """One record of GET /api/pins, or None when it has no number. A record without a creation time is one the
    server still lists, so it is kept."""
    if not _is_object(record):
        return None
    number = record.get("id")
    if type(number) is not int:
        return None
    posts: list[AgentPost | PersonPost] = []
    in_thread: list[tuple[object, str | None, Stamp]] = []  # changes whose place among the posts is known
    thread = record.get("thread")
    for post in thread if _is_list(thread) else []:
        if _is_object(post) and (at := _stamp(post.get("at"))) is not None:
            posts.append(AgentPost(at) if _is_agent(post.get("by"), own_login) else PersonPost(at))
            in_thread.append((post.get("ev"), _login(post.get("by")), at))
    changed: list[Stamp] = []
    for when, (who, entry) in _CHANGES.items():
        moment = _stamp(record.get(when))
        if moment is None or _is_agent(record.get(who), own_login):
            continue
        if entry is None or (entry, _login(record.get(who)), moment) not in in_thread:
            changed.append(moment)
    addressed = record.get("addressed")
    people = tuple(Login(login) for login in (addressed if _is_list(addressed) else []) if isinstance(login, str))
    return OpenPin(
        PinNumber(number),
        _stamp(record.get("at")),
        tuple(changed),
        tuple(posts),
        people,
        _epoch(record.get("claim_until")),
    )


def open_pins(body: bytes, own_login: str) -> tuple[OpenPin, ...] | NotLimn:
    """GET /api/pins -> the open pins. A record this command cannot read makes the whole answer unusable: leaving it
    out would hide a pin."""
    records = _decode(body)
    if not _is_list(records):
        return NotLimn()
    pins: list[OpenPin] = []
    for record in records:
        pin = _pin(record, own_login)
        if pin is None:
            return NotLimn()
        pins.append(pin)
    return tuple(pins)
