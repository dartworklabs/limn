"""The revision a client observed before claiming or closing a pin."""

from dataclasses import dataclass
from typing import NewType

from limn.pins.model import Pin

BaseRevision = NewType("BaseRevision", int)


@dataclass(frozen=True)
class StaleRevision:
    """The pin after resync, returned unchanged so the client can reconsider the work."""

    pin: Pin


def revision_conflict(pin: Pin, base_rev: BaseRevision | None) -> StaleRevision | None:
    """Compare a supplied revision as for edit. A legacy pin starts at zero and omission skips the check."""
    if base_rev is not None and base_rev != (pin.core.rev or 0):
        return StaleRevision(pin)
    return None
