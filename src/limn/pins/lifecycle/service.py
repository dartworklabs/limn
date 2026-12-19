"""Pin lifecycle transactions owned by the feature."""

import sys
import traceback
from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass, replace
from typing import Any, TypeAlias

from limn.pins.context import Event, LocalPublication, PinContext, Row, load_pin, typed_actor
from limn.pins.guard_rules import BaseRevision, StaleRevision, revision_conflict
from limn.pins.lifecycle.rules import (
    AgentCannotConfirm,
    AlreadyClosed,
    AlreadyDone,
    CloseId,
    CloseRequest,
    PinReopened,
    PinStillOpen,
    Replied,
    ShownCloseChanged,
    ThreadFull,
    confirm,
    confirmer,
    decide_close,
    decide_reopen,
    decide_reply,
    evolve_close,
    evolve_reply,
    refreshes_before_close,
    reopen_request,
    reopens_on_reply,
)
from limn.pins.mentions import pin_mentions_all, resolve_mentions
from limn.pins.model import DonePin, OpenPin, Pin, PinNotFound, ReviewPin
from limn.pins.pages import keep_pages
from limn.security.access import PostAuthority, require_authority

UnchangedClose: TypeAlias = AlreadyClosed | StaleRevision | PinNotFound
ReopenResult: TypeAlias = OpenPin | StaleRevision | PinNotFound


@dataclass(frozen=True)
class FreshClose:
    """A close committed by this request, with the local figure observation from its own refresh, if any."""

    pin: ReviewPin | DonePin
    publication: LocalPublication | None


@dataclass(frozen=True)
class PinLifecycle:
    """Pin close, reopen, confirm, and reply bound to one application context factory."""

    context: Callable[[], PinContext]

    def close_pin(self, pid: int, actor: PostAuthority, request: CloseRequest) -> ReviewPin | DonePin | UnchangedClose:
        """Close once and return the pin or unchanged outcome to callers that do not consume publication data."""
        result = self.close_with_publication(pid, actor, request)
        match result:
            case FreshClose(pin=pin):
                return pin
            case AlreadyClosed() | StaleRevision() | PinNotFound():
                return result

    def close_with_publication(
        self, pid: int, actor: PostAuthority, request: CloseRequest
    ) -> FreshClose | UnchangedClose:
        """Close pin pid under the pin lock, then tell the author when it now awaits review (docs/handbook/api.md §닫을 때 사유 남기기).

        Re-closing a closed pin changes nothing (AlreadyClosed) - a second close must not overwrite done_at/closed_by
        and erase who closed it first (observed defect). An agent's close awaits review unless the request says:
        out of 42 observed cases an author reopened an agent-closed pin twice with no record that a person had looked.
        A person with the agent role closes into review because the authority supplies that default.

        A close of an open pin that refreshes_before_close accepts - awaiting review, with a reference, on a document
        whose files are watched - first calls ctx.refresh_files with the pin's record, outside the pin lock (the pull
        and the import take up to their budget, limn.sync.service.REFRESH_BUDGET_S), so the author's notice and the
        closed pin arrive after the edited figure is on screen. A refresh that raises never keeps the pin open: the
        error is printed to stderr, as the watch prints its own, and the close goes on; the watch catches up. The pin is
        read again under the lock after resync and its revision checked there, even if it matched before refresh.
        Only a fresh close carries this request's publication observation. The pin record never stores it.

        Like every write of a pin, a close of a line pin on a document without pages (ctx.has_pages) drops the page
        fields the record still carries (limn.pins.pages.keep_pages, ADR-0025 D2).
        """
        ctx = self.context()
        require_authority(actor, ctx.authority_scope, "close", pid)
        request = replace(request, review=actor.principal.review_on_close(request.review))
        publication: LocalPublication | None = None
        before = load_pin(ctx.store.read_pins()[0], pid)
        if (
            not isinstance(before, PinNotFound)
            and isinstance(before.pin, OpenPin)
            and revision_conflict(before.pin, request.base_rev) is None
            and refreshes_before_close(typed_actor(actor), request, ctx.watches_files(before.pin.record))
        ):
            try:
                publication = ctx.refresh_files(before.pin.record)
            except Exception:  # noqa: BLE001 — a failed pull or import must not keep the pin open; the watch retries
                with suppress(OSError, ValueError):
                    traceback.print_exc(file=sys.stderr)
        evs: list[Event | None] = []

        def fn(pins: list[Pin]) -> tuple[FreshClose | UnchangedClose, bool]:
            """Write and queue review_requested only when this transaction accepts the close."""
            found = load_pin(pins, pid)
            if isinstance(found, PinNotFound):
                return found, False
            i, pin = found
            event = decide_close(pin, typed_actor(actor), ctx.now(), request)
            if isinstance(event, AlreadyClosed | StaleRevision):
                return event, False
            if not isinstance(pin, OpenPin):
                raise AssertionError("decide_close accepted a pin that was already closed")
            closed = evolve_close(keep_pages(pin, ctx.has_pages(pin.record)), event)
            pins[i] = closed
            r = closed.record
            if isinstance(closed, ReviewPin):
                evs.append(
                    ctx.make_event(
                        "review_requested", r, actor, [(r.get("author") or {}).get("login")], msg=r["thread"][-1]
                    )
                )
            return FreshClose(closed, publication), True

        with ctx.store.lock:
            out = ctx.store.transact(fn)[1]
            ctx.emit_events(evs)
        return out

    def reopen_pin(
        self,
        pid: int,
        actor: PostAuthority,
        reason: str | None = None,
        hints: Iterable[str] | None = None,
        base_rev: BaseRevision | None = None,
    ) -> ReopenResult:
        """Reopen under the pin lock only if the optional revision still matches after resync.

        A successful reopen bumps the revision even for an open pin. Only a closed pin records the reason
        and notifies. A stale request returns the current pin without applying either change.
        """
        ctx = self.context()
        require_authority(actor, ctx.authority_scope, "reopen", pid)
        evs: list[Event | None] = []

        def fn(pins: list[Pin]) -> tuple[ReopenResult, bool]:
            """Check the resynced pin before reopening it or queuing notices."""
            found = load_pin(pins, pid)
            if isinstance(found, PinNotFound):
                return found, False
            i, pin = found
            conflict = revision_conflict(pin, base_rev)
            if conflict is not None:
                return conflict, False
            opened = _reopen(ctx, pin, pins, actor, reason, hints, evs)
            pins[i] = opened
            return opened, True

        with ctx.store.lock:
            out = ctx.store.transact(fn)[1]
            ctx.emit_events(evs)
        return out

    def confirm_pin(
        self, pid: int, actor: PostAuthority, shown: str | None = None, close_id: CloseId | None = None
    ) -> DonePin | AlreadyDone | PinStillOpen | ShownCloseChanged | AgentCannotConfirm | PinNotFound:
        """Awaiting review -> done, by a person only (docs/handbook/api.md §검토 대기).

        An agent is refused before the store is touched. Otherwise the pin is loaded under the pin lock
        (transact) and confirm() compares both the timestamp and thread entry id when supplied.
        Only a new DonePin is written, in the pin's place, so the saved line keeps its field order. Every
        other outcome, ShownCloseChanged included, is returned unchanged and writes nothing. No notice. The confirmed
        pin keeps no page field on a document without pages (limn.pins.pages.keep_pages).
        """
        ctx = self.context()
        require_authority(actor, ctx.authority_scope, "confirm", pid)
        by = confirmer(typed_actor(actor))
        if isinstance(by, AgentCannotConfirm):
            return by
        person = by

        def fn(pins: list[Pin]) -> tuple[DonePin | AlreadyDone | PinStillOpen | ShownCloseChanged | PinNotFound, bool]:
            """The transact() step: confirm pin pid; written only when it becomes done."""
            found = load_pin(pins, pid)
            if isinstance(found, PinNotFound):
                return found, False
            i, pin = found
            result = confirm(pin, person, ctx.now(), shown, close_id)
            if isinstance(result, DonePin):
                result = keep_pages(result, ctx.has_pages(result.record))
                pins[i] = result
                return result, True
            return result, False

        return ctx.store.transact(fn)[1]

    def reply_pin(
        self,
        pid: int,
        text: str,
        actor: PostAuthority,
        hints: Iterable[str] | None = None,
        reopen: bool | None = None,
    ) -> OpenPin | ReviewPin | DonePin | ThreadFull | PinNotFound:
        """One reply (from a person or an agent); the pin as it stands after it is returned, its new entry last in the thread.

        Whether it also reopens the pin is decided by limn.pins.lifecycle.rules.reopens_on_reply() - the viewer only previews it.
        The verified authority decides whether the poster is a person; a person with the agent role
        counts as an agent. Request fields cannot override that identity. A reopening reply is recorded exactly like POST /reopen with the reply as its reason
        (ev=reopen, the same notices), so the pin returns to the open table of pins.md with that reason. Otherwise it is a
        plain reply, refused as ThreadFull when the thread already holds ctx.thread_max replies; every @-tag in it is a
        mention (whether or not tagged before), and the author plus everyone previously tagged on this pin who is not
        tagged here gets a replied notice. The poster themself gets neither. Either reply drops the page fields of a
        line pin on a document without pages (limn.pins.pages.keep_pages).
        """
        ctx = self.context()
        require_authority(actor, ctx.authority_scope, "reply", pid)
        evs: list[Event | None] = []
        human = actor.principal.is_human()

        def fn(pins: list[Pin]) -> tuple[OpenPin | ReviewPin | DonePin | ThreadFull | PinNotFound, bool]:
            """The transact() step: decide the reply on pin pid and, unless the thread is full, write it and queue its notices."""
            found = load_pin(pins, pid)
            if isinstance(found, PinNotFound):
                return found, False
            i, pin = found
            ment = resolve_mentions(text, ctx.known_people(pins), hints, exclude=actor.get("login"))
            # tagging an agent-role account is not asking a person
            persons = [lg for lg in ment if ctx.role_of(lg) != "agent"]
            event = decide_reply(
                pin,
                typed_actor(actor),
                ctx.now(),
                text,
                tuple(ment),
                reopens_on_reply(pin, human, persons, reopen),
                ctx.thread_max,
            )
            author = (pin.core.author or {}).get("login")
            before = pin_mentions_all(pin)
            pages = ctx.has_pages(pin.record)
            replied: OpenPin | ReviewPin | DonePin
            match event:
                case ThreadFull():
                    return event, False
                case PinReopened():
                    replied = keep_pages(reopen_request(pin, event), pages)
                    pins[i] = replied
                    r = replied.record
                    msg = r["thread"][-1]
                    _reopen_notices(ctx, r, actor, ment, msg, evs)
                    # Everyone else tagged on the pin earlier would have heard of a plain reply (replied) - reopening must
                    # not silence them.
                    evs.append(
                        ctx.make_event(
                            "replied",
                            r,
                            actor,
                            [lg for lg in sorted(before) if lg != author and lg not in ment],
                            msg=msg,
                        )
                    )
                case Replied():
                    replied = _with_reply(pin, event, pages)
                    pins[i] = replied
                    r = replied.record
                    msg = r["thread"][-1]
                    # Every @-tag in this reply is a mention, even for someone tagged earlier on the pin - otherwise a
                    # second "@Bob ..." reaches nobody (observed). Everyone else involved gets replied - never both.
                    evs.append(ctx.make_event("mention", r, actor, ment, msg=msg))
                    evs.append(
                        ctx.make_event(
                            "replied", r, actor, [lg for lg in [author] + sorted(before) if lg not in ment], msg=msg
                        )
                    )
            return replied, True

        with ctx.store.lock:
            out = ctx.store.transact(fn)[1]
            ctx.emit_events(evs)
        return out


def _reopen(
    ctx: PinContext,
    pin: Pin,
    pins: list[Pin],
    actor: Mapping[str, Any],
    reason: str | None,
    hints: Iterable[str] | None,
    evs: list[Event | None],
) -> OpenPin:
    """POST /reopen's step (inside transact): the pin reopened by limn.pins.lifecycle.rules.reopen_request, rev bumped, and
    - if it was closed - a mention queued for everyone the reason @-tags and reopened for the author (the @-tags are
    resolved against the people on pins). A reopening reply calls reopen_request itself in reply_pin. Returns the
    reopened pin - without page fields on a document without pages (limn.pins.pages.keep_pages); the caller puts it in
    pin's place."""
    ment = (
        resolve_mentions(reason or "", ctx.known_people(pins), hints, exclude=actor.get("login"))
        if not isinstance(pin, OpenPin)
        else []
    )
    event = decide_reopen(pin, typed_actor(actor), ctx.now(), reason, tuple(ment))
    opened = keep_pages(reopen_request(pin, event), ctx.has_pages(pin.record))
    if event.was_closed:
        r = opened.record
        _reopen_notices(ctx, r, actor, ment, r["thread"][-1], evs)
    return opened


def _reopen_notices(
    ctx: PinContext, r: Row, actor: Mapping[str, Any], ment: list[str], msg: Mapping[str, Any], evs: list[Event | None]
) -> None:
    """Queue the notices of a reopen: a mention for everyone the reason @-tags, reopened for the author otherwise."""
    evs.append(ctx.make_event("mention", r, actor, ment, msg=msg))  # same rule as a reply: every @-tag here
    evs.append(
        ctx.make_event(
            "reopened", r, actor, [lg for lg in [(r.get("author") or {}).get("login")] if lg not in ment], msg=msg
        )
    )


def _with_reply(pin: Pin, event: Replied, pages: bool) -> Pin:
    """evolve_reply() on a pin of any state, then keep_pages with pages (whether its document has pages): the rule
    keeps the state, so each state goes in as its own type."""
    match pin:
        case OpenPin():
            return keep_pages(evolve_reply(pin, event), pages)
        case ReviewPin():
            return keep_pages(evolve_reply(pin, event), pages)
        case DonePin():
            return keep_pages(evolve_reply(pin, event), pages)
