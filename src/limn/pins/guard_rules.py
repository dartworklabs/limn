"""The revision a client observed before claiming, closing or reopening a pin."""

from dataclasses import dataclass
from typing import NewType

from limn.pins.model import Pin
from limn.platform.values import is_int

BaseRevision = NewType("BaseRevision", int)


@dataclass(frozen=True)
class StaleRevision:
    """The pin after resync, returned unchanged so the client can reconsider the work."""

    pin: Pin


def revision_conflict(pin: Pin, base_rev: BaseRevision | None) -> StaleRevision | None:
    """Compare a parsed revision with the pin's (zero for legacy pins). Only omission skips the check.

    Reject non-integer arguments from direct callers, including booleans that compare equal to zero or one.
    """
    if base_rev is not None and not is_int(base_rev):
        raise ValueError("base_rev must be an integer")
    if base_rev is not None and base_rev != (pin.core.rev or 0):
        return StaleRevision(pin)
    return None
