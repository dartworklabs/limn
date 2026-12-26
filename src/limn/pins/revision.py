"""Immutable pin facts exposed to the revisions capability."""

from dataclasses import dataclass
from typing import NamedTuple

from limn.pins.location.line_anchors import anchor_offset
from limn.pins.model import Record, is_list, is_object
from limn.platform.values import is_int


class RevisionAnchor(NamedTuple):
    """The normalized anchor facts revision attribution needs."""

    head: str
    tail: str
    head_off: int
    tail_off: int


class RevisionChange(NamedTuple):
    """One recorded changed range before the read view places its path (limn.pins.application.PinReadView)."""

    file: str
    lo: int
    hi: int


@dataclass(frozen=True)
class RevisionPin:
    """The pin-owned facts revision attribution may consume."""

    id: int
    relative_path: str | None
    lo: int | None
    hi: int | None
    stale: bool
    anchor: RevisionAnchor | None
    changes: tuple[RevisionChange, ...]
    close_ref: str | None = None


def revision_pin(
    record: Record,
    *,
    relative_path: str | None,
) -> RevisionPin:
    """Project one accepted pin record for attribution against ``head``."""
    stored = record.get("anchor")
    raw_anchor: Record = stored if is_object(stored) else {}
    head, tail = raw_anchor.get("head"), raw_anchor.get("tail")
    anchor = (
        RevisionAnchor(
            head,
            tail if isinstance(tail, str) else "",
            anchor_offset(raw_anchor.get("head_off")),
            anchor_offset(raw_anchor.get("tail_off")),
        )
        if isinstance(head, str) and head
        else None
    )
    pid, lo, hi, close_ref = record["id"], record.get("lo"), record.get("hi"), record.get("close_ref")
    if not is_int(pid):
        raise ValueError("a pin without an id has no projection")
    recorded = _changes_of(record.get("changes")) if record.get("changes_at") == record.get("done_at") else ()
    return RevisionPin(
        id=pid,
        relative_path=relative_path,
        lo=lo if is_int(lo) else None,
        hi=hi if is_int(hi) else None,
        stale=bool(record.get("stale")),
        anchor=anchor,
        changes=tuple(change for change in recorded if change is not None),
        close_ref=close_ref if isinstance(close_ref, str) else None,
    )


def _changes_of(value: object) -> tuple[RevisionChange | None, ...]:
    """The changed ranges a stored changes list records, None in place of one of another shape; () for no list."""
    return tuple(_change_of(change) for change in value) if is_list(value) else ()


def _change_of(value: object) -> RevisionChange | None:
    """One stored changed range {file, lo, hi}, or None for another shape."""
    if not is_object(value):
        return None
    file, lo, hi = value.get("file"), value.get("lo"), value.get("hi")
    return RevisionChange(file, lo, hi) if isinstance(file, str) and is_int(lo) and is_int(hi) else None


def valid_changes(value: object) -> bool:
    """Return whether a stored changes value is a list of valid ranges."""
    return is_list(value) and None not in _changes_of(value)
