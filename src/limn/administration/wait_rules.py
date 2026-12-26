"""Which open pins wait for an agent, and whether the person has stopped writing (docs/adr/0079-wait-for-the-last-word.md)."""

import math
from collections.abc import Sequence

from limn.administration.wait_values import (
    AgentPost,
    Epoch,
    NothingToDo,
    OpenPin,
    PersonPost,
    PinNumber,
    Ready,
    Seconds,
    Stamp,
    StillWriting,
)

# The server's own bound (limn.pins.model.CLAIM_REACH_S): a claim that would last longer was timed by a wrong clock.
CLAIM_REACH_S = 4 * 3600


def _claimed(until: Epoch | None, now: Epoch) -> bool:
    """Does a claim until `until` hold at `now`? The server answers the same (limn.pins.model.claim_unexpired)."""
    return until is not None and until > now and (until <= now + CLAIM_REACH_S or until == math.inf)


def waits_for_agent(pin: OpenPin, now: Epoch) -> bool:
    """Is it an agent's turn on this pin?

    Not when the pin is handed to a person or someone holds an unexpired claim. Otherwise the last word decides: an
    agent's post puts the pin in a person's hands until a person posts, edits, reopens or restores it. A person's
    change in the same second as the agent's post counts as later, because a pin reported once too often is answered
    again and a pin never reported is lost."""
    if pin.people or _claimed(pin.claimed_until, now):
        return False
    if not pin.posts:
        return True
    match pin.posts[-1]:
        case PersonPost():
            return True
        case AgentPost(at):
            return any(changed >= at for changed in pin.changed)


def last_touched(pins: Sequence[OpenPin]) -> Stamp | None:
    """When a pin was last made or a person last touched one, over every open pin; None without open pins. Pins an
    agent may not take count too: they show that the person is still going through the manuscript."""
    stamps = [pin.created for pin in pins if pin.created is not None]
    for pin in pins:
        stamps.extend(pin.changed)
        for post in pin.posts:
            match post:
                case PersonPost(at):
                    stamps.append(at)
                case AgentPost():
                    pass
    return max(stamps, default=None)


def decide(
    pins: Sequence[OpenPin], now: Epoch, untouched_for: Seconds, quiet: Seconds
) -> Ready | StillWriting | NothingToDo:
    """Whether to wake the agent: with every pin that waits for one, once no pin was touched for `quiet`."""
    waiting: tuple[PinNumber, ...] = tuple(sorted(pin.number for pin in pins if waits_for_agent(pin, now)))
    if not waiting:
        return NothingToDo()
    return Ready(waiting) if untouched_for >= quiet else StillWriting()
