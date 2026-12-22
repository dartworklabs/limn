"""What `limn wait` knows about the open pins of one server: who asked, who answered, and when.

A time is the server's own text, `YYYY-MM-DD HH:MM:SS` in its local time. Two of them compare in order; turning one
into an age needs the server's clock, which only a command on the same machine shares.
"""

from dataclasses import dataclass
from typing import NewType

PinNumber = NewType("PinNumber", int)
Stamp = NewType("Stamp", str)
Epoch = NewType("Epoch", float)
Seconds = NewType("Seconds", float)
Login = NewType("Login", str)


@dataclass(frozen=True)
class AgentPost:
    """An agent wrote in the pin's thread."""

    at: Stamp


@dataclass(frozen=True)
class PersonPost:
    """A person wrote in the pin's thread, or reopened or reassigned the pin there."""

    at: Stamp


@dataclass(frozen=True)
class OpenPin:
    """One open pin. `created` is when it was made, None on a record without a time; `changed` when a person last
    edited, reopened or restored it, as far as the thread does not show that already; `posts` its thread in order, `people` the persons it is handed to, and `claimed_until` the end of a claim."""

    number: PinNumber
    created: Stamp | None
    changed: tuple[Stamp, ...]
    posts: tuple[AgentPost | PersonPost, ...]
    people: tuple[Login, ...]
    claimed_until: Epoch | None


@dataclass(frozen=True)
class Ready:
    """These pins wait for an agent, and nobody has touched a pin for the quiet time."""

    pins: tuple[PinNumber, ...]


@dataclass(frozen=True)
class StillWriting:
    """Pins wait for an agent, but a person touched one within the quiet time."""


@dataclass(frozen=True)
class NothingToDo:
    """No open pin waits for an agent."""
