"""The Trash (pins.dropped.jsonl) and clear (docs/handbook/domain.md §전이와 할 수 있는 쪽, docs/handbook/api.md §휴지통).

A dropped pin stays restorable for trash_days, counted from dropped_at (local time, like every *_at string). Reading
never writes: GET /api/pins/dropped hides expired entries and copies of live pins; the file is pruned at startup,
by independent sixty-second maintenance, on drop/restore, and by the owner's permanent delete. An entry without a readable
dropped_at is kept unless its id is live - its age cannot be known, and guessing would delete data. ids stay reserved
in pins.seq, so a purged number is never reused.

Every write of the Trash happens under the pin store's lock. The irreversible operations (purge, clear) leave a
notice, an audit.jsonl line and a log line; the audit line is appended outside the lock (it flocks and fsyncs).
"""

import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from limn.pins.context import Event, Json, PinContext, load_pin, typed_actor
from limn.pins.model import DonePin, OpenPin, Pin, PinNotFound, ReviewPin, TrashedPin, parse_pin
from limn.pins.pages import page_fields_kept
from limn.pins.retention import unexpired, without_live_shadows
from limn.pins.store import log_expired, pin_index
from limn.pins.trash.rules import (
    AlreadyLive,
    NotInTrash,
    VerdictByAgent,
    drop,
    find_trashed,
    restore,
    verdict_kept_for_people,
)
from limn.security.access import PostAuthority, require_authority


def _live_trash(ctx: PinContext, entries: Sequence[TrashedPin]) -> list[TrashedPin]:
    """The entries unexpired by the clock now."""
    return unexpired(entries, ctx.trash_days, ctx.epoch())


def _without(entries: Sequence[TrashedPin], pid: int) -> list[TrashedPin]:
    """The Trash entries that are not a copy of pin pid, in their order."""
    return [entry for entry in entries if entry.pin.core.id != pid]


def _rewrite_trash(
    ctx: PinContext, entries: Sequence[TrashedPin], bad: list[int], pid: int, dropped: Sequence[TrashedPin] = ()
) -> None:
    """Replace the Trash, read as (entries, bad), with its entries without the copies of pin pid and those past their
    days, then dropped; log how many went for their age (log_expired). Callers hold the lock."""
    others = _without(entries, pid)
    keep = _live_trash(ctx, others)
    ctx.store.write_dropped([*keep, *dropped], bad)
    log_expired(len(others) - len(keep), ctx.trash_days)


def drop_pin(ctx: PinContext, pid: int, actor: PostAuthority) -> TrashedPin | PinNotFound | VerdictByAgent:
    """Removes a pin from pins.jsonl and moves it to the Trash (pins.dropped.jsonl). restore brings the same id back.

    The author is told when someone else deletes their pin (a `dropped` event, with [Restore] in the viewer). Expired
    Trash entries are purged in the same write. An agent's drop of a verdict pin is refused and writes nothing
    (VerdictByAgent, D16). The Trash copy of a line pin on a document without pages has no page field (ctx.has_pages,
    limn.pins.pages)."""
    require_authority(actor, ctx.authority_scope, "drop", pid)
    human = actor.principal.is_human()
    evs: list[Event | None] = []

    def fn(pins: list[Pin]) -> tuple[TrashedPin | PinNotFound | VerdictByAgent, bool]:
        """Remove pid in memory and queue its notice; the Trash write follows preparation of the live bytes."""
        found = load_pin(pins, pid)
        if isinstance(found, PinNotFound):
            return found, False
        i, pin = found
        refused = verdict_kept_for_people(pin, human)
        if refused is not None:
            return refused, False
        del pins[i]
        trashed = drop(pin, typed_actor(actor), ctx.now(), pages=ctx.has_pages(pin.record))
        r = pin.record
        evs.append(ctx.make_event("dropped", r, actor, [(pin.core.author or {}).get("login")], text=r.get("note")))
        return trashed, True

    def write_trash(result: TrashedPin | PinNotFound | VerdictByAgent) -> None:
        """Replace the target's Trash row after live rendering succeeds but before the live file changes."""
        if not isinstance(result, TrashedPin):
            return
        old, bad = ctx.store.read_dropped()
        _rewrite_trash(ctx, old, bad, pid, [result])

    with ctx.store.lock:
        out = ctx.store.transact(fn, before_write=write_trash)[1]
        ctx.emit_events(evs)
    return out


def restore_pin(
    ctx: PinContext, pid: int, actor: PostAuthority
) -> OpenPin | ReviewPin | DonePin | NotInTrash | AlreadyLive | VerdictByAgent:
    """Writes to pins.jsonl first, then removes its Trash copy. An interrupted restore may leave both copies, and so
    does one whose Trash cannot be written, which is answered as the restore it is (PinStore.tidy_trash);
    retry returns AlreadyLive as before and removes that shadow copy. An agent's restore of a verdict pin is refused and
    writes nothing (VerdictByAgent, D16)."""
    require_authority(actor, ctx.authority_scope, "restore", pid)
    human = actor.principal.is_human()
    with ctx.store.lock:  # re-entrant - bundles transact and cleaning up the dropped record
        result = ctx.store.transact(lambda pins: _restore(ctx, pins, pid, actor, human))[1]
        if isinstance(result, (NotInTrash, VerdictByAgent)):
            return result
        old, bad = ctx.store.read_dropped()
        if isinstance(result, AlreadyLive):
            # A previous restore may have committed pins.jsonl but failed before removing its Trash copy.
            if any(entry.pin.core.id == pid for entry in old):
                ctx.store.write_dropped(_without(old, pid), bad)
            return result
        ctx.store.tidy_trash(lambda: _rewrite_trash(ctx, old, bad, pid))
        return result


def _restore(
    ctx: PinContext, pins: list[Pin], pid: int, actor: Mapping[str, Any], human: bool
) -> tuple[OpenPin | ReviewPin | DonePin | NotInTrash | AlreadyLive | VerdictByAgent, bool]:
    """The transact() step of restore_pin: puts the newest unexpired Trash copy of pin pid back into pins (kept in id
    order) with its file and file_rel recorded where the file is now (ADR-0006). Its lines are not re-matched here:
    the next transaction's sync does that, as for every pin. A line pin of a document without pages comes back without
    the page fields its copy still carries (ctx.has_pages, limn.pins.pages). The rule is limn.pins.trash.rules.restore(); NotInTrash
    (404), VerdictByAgent (403, an agent and a verdict pin - human says whether a person asks) and AlreadyLive (409)
    leave pins unchanged."""
    old, _ = ctx.store.read_dropped()
    trashed = find_trashed(_live_trash(ctx, old), pid)
    if isinstance(trashed, NotInTrash):
        return trashed, False
    refused = verdict_kept_for_people(trashed.pin, human)
    if refused is not None:
        return refused, False
    result = restore(trashed, pin_index(pins, pid) is not None, typed_actor(actor), ctx.now())
    if isinstance(result, AlreadyLive):
        return result, False
    rec = page_fields_kept(result.record, ctx.has_pages(result.record))
    ctx.stamp(rec)  # ADR-0006: a restored pin records where its file is now
    restored = parse_pin(rec)
    pins.append(restored)
    pins.sort(key=lambda pin: pin.core.pid)
    return restored, True


def purge_pin(ctx: PinContext, pid: int, actor: PostAuthority) -> TrashedPin | NotInTrash:
    """The owner's permanent delete from the Trash (POST /api/pins/{id}/purge; check_role refuses everyone else).
    Returns the purged entry, or NotInTrash (nothing written) if the pin is not in the Trash - an open or closed pin
    must be dropped first; the handler answers that with 404. Leaves a `purged` audit event (to: [], like `cleared`), a
    `purged` line in audit.jsonl (never rotated out) and a log line, since it cannot be undone."""
    require_authority(actor, ctx.authority_scope, "purge", pid)
    with ctx.store.lock:
        if pin_index(ctx.store.read_pins()[0], pid) is not None:
            return NotInTrash(pid)
        entries, bad = ctx.store.read_dropped()
        found = find_trashed(_live_trash(ctx, entries), pid)
        if isinstance(found, NotInTrash):
            return found
        _rewrite_trash(ctx, entries, bad, pid)
        ctx.emit_events([{"type": "purged", "to": [], "pin": pid, "by": ctx.who(actor)}])
    ctx.audit("purged", ctx.who(actor), {"pin": pid})  # outside the lock: it flocks and fsyncs
    print("trash: pin #%d deleted permanently by %s" % (pid, actor.get("login")), file=sys.stderr)
    sys.stderr.flush()
    return found


def clear_pins(ctx: PinContext, actor: PostAuthority) -> Json:
    """Archives everything to pins_<ts>.jsonl.bak and clears it. pins.seq is untouched, so ids keep incrementing.
    Records a `cleared` event (who, how many, which archive), a `cleared` line in audit.jsonl (the event can rotate
    out of events.jsonl, the audit line does not) and a log line - the only bulk-destructive operation, so it
    always leaves a trace. Returns {"cleared": n, "archive": <file name or None>}."""
    require_authority(actor, ctx.authority_scope, "clear", None)
    by = ctx.who(actor)

    def remove_shadows(pins: Sequence[Pin]) -> None:
        """Remove only verified live IDs from Trash after clear's Markdown has rendered, before its archive move."""
        entries, bad = ctx.store.read_dropped()
        keep = without_live_shadows(entries, pins)
        if len(keep) != len(entries):
            ctx.store.write_dropped(keep, bad)

    with ctx.store.lock:
        n, archive = ctx.store.clear(before_archive=remove_shadows)  # never over an earlier archive of the same second
        ctx.emit_events([{"type": "cleared", "to": [], "by": by, "n": n, "archive": archive}])
    ctx.audit("cleared", by, {"n": n, "archive": archive})  # outside the lock: it flocks and fsyncs
    print(
        "clear: %d pin(s) archived to %s by %s" % (n, archive or "-", actor.get("login")),
        file=sys.stderr,
    )
    sys.stderr.flush()
    return {"cleared": n, "archive": archive}


@dataclass(frozen=True)
class PinTrash:
    """Trash operations bound to one application's context factory."""

    context: Callable[[], PinContext]

    def drop_pin(self, pid: int, actor: PostAuthority) -> TrashedPin | PinNotFound | VerdictByAgent:
        """Move one pin to the Trash under the store lock."""
        ctx = self.context()
        require_authority(actor, ctx.authority_scope, "drop", pid)
        return drop_pin(ctx, pid, actor)

    def restore_pin(
        self, pid: int, actor: PostAuthority
    ) -> OpenPin | ReviewPin | DonePin | NotInTrash | AlreadyLive | VerdictByAgent:
        """Restore one Trash entry under the store lock."""
        ctx = self.context()
        require_authority(actor, ctx.authority_scope, "restore", pid)
        return restore_pin(ctx, pid, actor)

    def purge_pin(self, pid: int, actor: PostAuthority) -> TrashedPin | NotInTrash:
        """Permanently delete one Trash entry and audit it."""
        ctx = self.context()
        require_authority(actor, ctx.authority_scope, "purge", pid)
        return purge_pin(ctx, pid, actor)

    def clear_pins(self, actor: PostAuthority) -> Json:
        """Archive and clear all live pins, preserving the audit trail."""
        ctx = self.context()
        require_authority(actor, ctx.authority_scope, "clear", None)
        return clear_pins(ctx, actor)
