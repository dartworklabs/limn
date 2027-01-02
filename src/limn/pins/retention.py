"""Pure Trash visibility, expiry and deletion rules shared by listing and Trash writes.

An entry leaves sight the moment the clock says that its days are over (unexpired), and the file later (due_now). The
clock of a machine can be wrong by a year - a dead battery, a virtual machine that comes back - and is put right after a
while; a list that comes back then has lost nothing, a file from which the entries were deleted has. So upkeep notes when
it first found entries past their days (docs/handbook/domain.md §저장소 안전성), and deletes only what was past them then
and still is TRASH_HOLD_S later by the same clock.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from limn.pins.location.estimation import epoch as parse_epoch
from limn.pins.model import Pin, TrashedPin

TRASH_DAYS = 30  # how long a deleted pin can be restored
# How long an entry past its days stays in the file, hidden, before it is deleted for good. Upkeep keeps one note for all
# entries, so one whose days end just after the note was made waits for the next: at most twice this long.
TRASH_HOLD_S = 7 * 86400.0


def expires_ts(entry: TrashedPin, days: int) -> float | None:
    """Epoch seconds at which a Trash entry expires (dropped_at + days), or None if it has no readable dropped_at."""
    t = parse_epoch(entry.dropped.at if entry.dropped is not None else None)
    return None if t is None else t + days * 86400


def expired(entry: TrashedPin, days: int, now: float) -> bool:
    """Is Trash entry past its expiry at epoch now? An entry whose age cannot be read never expires."""
    t = expires_ts(entry, days)
    return t is not None and now > t


def unexpired(entries: Sequence[TrashedPin], days: int, now: float) -> list[TrashedPin]:
    """The Trash entries still restorable at epoch now, in their order."""
    return [entry for entry in entries if not expired(entry, days, now)]


def without_live_shadows(entries: Sequence[TrashedPin], pins: Sequence[Pin]) -> list[TrashedPin]:
    """Trash entries whose ids have no authoritative live pin, in their stored order."""
    live_ids = {pin.core.id for pin in pins}
    return [entry for entry in entries if entry.pin.core.id not in live_ids]


@dataclass(frozen=True)
class DueNow:
    """What one upkeep pass does with the Trash entries past their days: `keep` stays in the file, in its order; `noted`
    is the note the pass leaves, the epoch second at which the entries of `keep` past their days were first found so,
    None when there are none."""

    keep: list[TrashedPin]
    noted: float | None


def due_now(entries: Sequence[TrashedPin], days: int, now: float, noted: float | None) -> DueNow:
    """Which entries may be deleted for good at epoch now, given the note of the pass before (None for none).

    A note from after now was made by a clock that has been put back since, and counts for nothing. Once a note is
    TRASH_HOLD_S old, the entries that were past their days when it was made go; the others that are past them now begin
    a note of their own. So a clock that jumps ahead deletes no entry that was not past its days before the jump, unless
    it stays wrong for TRASH_HOLD_S, and no entry stays for ever."""
    if all(not expired(entry, days, now) for entry in entries):
        return DueNow(list(entries), None)
    if noted is None or noted > now:
        return DueNow(list(entries), now)
    if now - noted < TRASH_HOLD_S:
        return DueNow(list(entries), noted)
    keep = [entry for entry in entries if not expired(entry, days, noted)]
    return DueNow(keep, now if any(expired(entry, days, now) for entry in keep) else None)
