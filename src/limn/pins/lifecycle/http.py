"""HTTP inputs and answers for pin close, reopen, and confirm."""

from collections.abc import Callable
from dataclasses import replace
from typing import Protocol, TypeAlias

from limn.pins.guard_http import base_revision
from limn.pins.guard_rules import StaleRevision
from limn.pins.lifecycle import input as lifecycle_input
from limn.pins.lifecycle.rules import (
    AgentCannotConfirm,
    AlreadyClosed,
    AlreadyDone,
    PinStillOpen,
    ShownCloseChanged,
    ThreadFull,
    last_entry,
)
from limn.pins.lifecycle.service import FreshClose, PinLifecycle
from limn.pins.model import DonePin, OpenPin, PinNotFound, Record, ReviewPin
from limn.runtime.config import RunConfig
from limn.security.access import PostAuthority
from limn.web.answers import CONFIRM_BY_HUMAN, accepted
from limn.web.errors import HTTPError

Body: TypeAlias = dict[str, object]
Show: TypeAlias = Callable[[Record], object]
StateOf: TypeAlias = Callable[[Record], str]

CONFIRM_OPEN_DETAIL = "열린 핀은 확인할 것이 없습니다 — 닫힌 뒤 검토 대기일 때 확인합니다."


class LifecycleApp(Protocol):
    """Only the run-specific collaborators these lifecycle routes use."""

    @property
    def C(self) -> RunConfig:
        """Read the current settings used when constructing a lifecycle response."""
        ...

    pin_lifecycle: PinLifecycle

    def public(self, record: Record, /) -> dict[str, object]:
        """Render one stored pin for this application's HTTP response."""
        ...

    def pin_state(self, record: Record, /) -> str:
        """Return the public state name of one pin."""
        ...


def reply(
    app: LifecycleApp,
    pid: int,
    actor: PostAuthority,
    body: dict[str, object],
) -> Body:
    """Parse, decide, and answer POST /api/pins/{id}/reply after shared guards."""
    request = accepted(lifecycle_input.parse_reply(body))
    return reply_answer(
        app.pin_lifecycle.reply_pin(pid, request.text, actor, request.hints, reopen=request.reopen),
        app.public,
        app.pin_state,
    )


def close(
    app: LifecycleApp,
    pid: int,
    actor: PostAuthority,
    body: dict[str, object],
    review_on_close: Callable[[bool | None], bool | None],
) -> Body:
    """Report publication only for a close this request committed after refreshing a figure."""
    request = accepted(lifecycle_input.parse_close(body, app.C.src, app.C.state))
    review = review_on_close(request.review)
    request = replace(request, review=review, base_rev=base_revision(body))
    result = app.pin_lifecycle.close_with_publication(pid, actor, request)
    match result:
        case FreshClose(pin=pin, publication=publication):
            answer = state_answer(pin, app.public, app.pin_state)
            if publication is not None:
                answer["publication"] = publication
            return answer
        case AlreadyClosed() | StaleRevision() | PinNotFound():
            return state_answer(result, app.public, app.pin_state)


def reopen(app: LifecycleApp, pid: int, actor: PostAuthority, body: dict[str, object]) -> Body:
    """Reopen at the optional observed revision or return the current public pin on conflict."""
    reason, hints = accepted(lifecycle_input.parse_reopen(body))
    result = app.pin_lifecycle.reopen_pin(pid, actor, reason, hints, base_rev=base_revision(body))
    return state_answer(result, app.public, app.pin_state)


def confirm(app: LifecycleApp, pid: int, actor: PostAuthority, body: dict[str, object]) -> Body:
    """Bind approval to the supplied timestamp and close entry id, independently optional."""
    shown = accepted(lifecycle_input.parse_confirm(body))
    close_id = accepted(lifecycle_input.parse_close_id(body))
    return confirm_answer(app.pin_lifecycle.confirm_pin(pid, actor, shown, close_id), app.public)


def state_answer(
    result: OpenPin | ReviewPin | DonePin | AlreadyClosed | StaleRevision | PinNotFound, show: Show, state_of: StateOf
) -> Body:
    """Return the pin and state for close and reopen, ok:false for a miss, or 409 with the latest pin if stale."""
    match result:
        case OpenPin(record=record) | ReviewPin(record=record) | DonePin(record=record):
            return {"ok": True, "pin": show(record), "state": state_of(record)}
        case AlreadyClosed(pin=ReviewPin(record=record) | DonePin(record=record)):
            return {"ok": True, "pin": show(record), "state": state_of(record)}
        case StaleRevision(pin=pin):
            raise HTTPError(409, "conflict", pin=show(pin.record), reason="conflict")
        case PinNotFound():
            return {"ok": False, "pin": None, "state": None}


def confirm_answer(
    result: DonePin | AlreadyDone | PinStillOpen | ShownCloseChanged | AgentCannotConfirm | PinNotFound, show: Show
) -> Body:
    """POST /api/pins/{id}/confirm for every outcome, with the statuses and bodies of the agent contract. A close
    redone since the person saw it is the edit's 409 conflict shape, with the pin as it stands."""
    match result:
        case DonePin(record=record) | AlreadyDone(pin=DonePin(record=record)):
            return {"ok": True, "pin": show(record), "state": "done"}
        case PinNotFound():
            return {"ok": False, "pin": None, "state": None}
        case AgentCannotConfirm():
            raise HTTPError(403, CONFIRM_BY_HUMAN, reason="confirm_by_human")
        case PinStillOpen(pin=OpenPin(record=record)):
            raise HTTPError(409, "open", pin=show(record), detail=CONFIRM_OPEN_DETAIL, reason="open")
        case ShownCloseChanged(pin=ReviewPin(record=record) | DonePin(record=record)):
            raise HTTPError(409, "conflict", pin=show(record), reason="conflict")


def reply_answer(
    result: OpenPin | ReviewPin | DonePin | ThreadFull | PinNotFound, show: Show, state_of: StateOf
) -> Body:
    """POST /api/pins/{id}/reply: the pin, its new thread entry, its state and whether the reply reopened it."""
    match result:
        case OpenPin() | ReviewPin() | DonePin():
            record, entry = result.record, last_entry(result)
            return {
                "ok": True,
                "pin": show(record),
                "msg": entry.record,
                "state": state_of(record),
                "reopened": entry.ev == "reopen",
            }
        case ThreadFull(limit=limit):
            raise HTTPError(
                409, "full", detail="스레드가 가득 찼습니다(답글 %d건). 새 핀으로 이어 가세요." % limit, reason="full"
            )
        case PinNotFound():
            return {"ok": False, "pin": None, "msg": None, "state": None, "reopened": False}
