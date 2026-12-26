"""Pure lifecycle commands, decisions and stored-record transitions.

All external facts arrive as values; records preserve their field insertion order.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from posixpath import isabs
from types import MappingProxyType
from typing import NewType, TypeGuard

from limn.pins.guard_rules import BaseRevision, StaleRevision, revision_conflict
from limn.pins.model import (
    Actor,
    Agent,
    DonePin,
    OpenPin,
    Person,
    Pin,
    Record,
    ReviewPin,
    ThreadEntry,
    is_object,
    state_of,
)
from limn.pins.thread import CLAIM_FIELDS, PinT, author, rev_after, round_marks, signature, thread_message, with_entry
from limn.platform.text import is_text
from limn.platform.values import is_int

CloseId = NewType("CloseId", int)

# What belongs to one close, with any review or confirmation of it: a reopen forgets it, and a close starts without it.
CLOSE_FIELDS = ("close_reply", "close_ref", "changes", "changes_at", "review", "confirmed_by", "confirmed_at")


@dataclass(frozen=True)
class AgentCannotConfirm:
    """Only a person may confirm: review exists to record that a person looked at an agent's closed pin."""


@dataclass(frozen=True)
class PinStillOpen:
    """An open pin has nothing to confirm; the pin travels along for the 409 body."""

    pin: OpenPin


@dataclass(frozen=True)
class ShownCloseChanged:
    """The person confirms a close the pin no longer holds: it was reopened and closed again after they saw it. The pin
    as it stands travels along for the 409 body, so the person can look at the new result before confirming it."""

    pin: ReviewPin | DonePin


@dataclass(frozen=True)
class AlreadyDone:
    """The pin is already done; confirming it again changes nothing and is not an error."""

    pin: DonePin


def confirmer(actor: Actor) -> Person | AgentCannotConfirm:
    """The person who may confirm, or the refusal for an agent - decided before any pin is loaded."""
    match actor:
        case Person():
            return actor
        case Agent():
            return AgentCannotConfirm()


def is_close_id(value: object) -> TypeGuard[CloseId]:
    """Only a positive integer can name a close entry. A boolean must never compare equal to entry one."""
    return is_int(value) and value > 0


def _matches_close_id(pin: ReviewPin | DonePin, close_id: CloseId) -> bool:
    """Check the last close, ignoring later replies and confirmations. A missing close cannot match."""
    thread = pin.core.thread or ()
    last_close, _ = round_marks(thread)
    return last_close >= 0 and thread[last_close].id == close_id


def confirm(
    pin: Pin, by: Person, at: str, shown: str | None = None, close_id: CloseId | None = None
) -> DonePin | AlreadyDone | PinStillOpen | ShownCloseChanged:
    """Confirm the shown close, leaving an open pin or an already confirmed result unchanged.

    Both optional observations must match when present. The latest close entry distinguishes closes in the same
    second even when other entries follow it. A legacy thread without a close can only match by time or omission.
    A malformed close id supplied directly by an internal caller raises ValueError.
    """
    if close_id is not None and not is_close_id(close_id):
        raise ValueError("close_id must be a positive integer")
    match pin:
        case ReviewPin() | DonePin() if shown is not None and pin.close.at != shown:
            return ShownCloseChanged(pin)
        case ReviewPin() | DonePin() if close_id is not None and not _matches_close_id(pin, close_id):
            return ShownCloseChanged(pin)
        case ReviewPin():
            return confirm_review(pin, by, at)
        case DonePin():
            return AlreadyDone(pin)
        case OpenPin():
            return PinStillOpen(pin)


def confirm_review(pin: ReviewPin, by: Person, at: str) -> DonePin:
    """Close the review: drop the review flag, record who confirmed and when, add an ev=confirm thread entry, bump rev.

    Fields keep their order in the record (new ones go to the end), so the stored line changes only where the
    old in-place update changed it.
    """
    record = {key: value for key, value in pin.record.items() if key != "review"}
    record["confirmed_by"] = signature(by)
    record["confirmed_at"] = at
    record["thread"] = with_entry(pin.core.thread, thread_message(pin.core.thread, author(by), at, ev="confirm"))
    record["rev"] = rev_after(pin.core.rev)
    return DonePin.from_record(record)


def _changed_range(change: object) -> Record:
    """A copy, which nobody can change, of one changed range: {file, lo, hi}, an absolute path and ordered positive
    lines. ValueError for anything else."""
    if is_object(change) and set(change) == {"file", "lo", "hi"}:
        file, lo, hi = change["file"], change["lo"], change["hi"]
        if isinstance(file, str) and isabs(file) and is_int(lo) and is_int(hi) and 1 <= lo <= hi:
            return MappingProxyType(dict(change))
    raise ValueError("changes must contain absolute files and ordered positive lines")


@dataclass(frozen=True)
class CloseRequest:
    """A close's reply, ref, changed ranges, review choice and optional observed pin revision.

    The boundary checks text limits and paths against the manuscript; changes are copied into immutable mappings so a
    caller cannot change a range after validation. review None leaves the choice to the closer: an agent's close
    awaits review, a person's is done at once.
    """

    reply: str | None = None
    ref: str | None = None
    changes: tuple[Record, ...] = ()
    review: bool | None = None
    base_rev: BaseRevision | None = None

    def __post_init__(self) -> None:
        """Reject malformed local fields before a direct caller can save a broken close record. changes is a tuple and
        nothing like one, so that no range is added once they are checked."""
        if self.reply is not None and not is_text(self.reply):
            raise ValueError("reply must be a string")
        if self.ref is not None and not is_text(self.ref):
            raise ValueError("ref must be a string")
        if self.review not in (None, True, False):
            raise ValueError("review must be a boolean")
        if self.base_rev is not None and not is_int(self.base_rev):
            raise ValueError("base_rev must be an integer")
        if type(self.changes) is not tuple:
            raise ValueError("changes must be a tuple of ranges")
        object.__setattr__(self, "changes", tuple(_changed_range(change) for change in self.changes))


@dataclass(frozen=True)
class PinClosed:
    """The fact that an open pin was closed: by whom, when, with which reply, ref and changes, and whether it awaits review."""

    by: Actor
    at: str
    reply: str | None
    ref: str | None
    changes: tuple[Record, ...]
    review: bool


@dataclass(frozen=True)
class AlreadyClosed:
    """The pin was closed before; closing again changes nothing, so the first closer and reply stay on record."""

    pin: ReviewPin | DonePin


def closes_into_review(by: Actor, request: CloseRequest) -> bool:
    """Whether a close by `by` awaits review: as the request says (review), else exactly when an agent closes."""
    return request.review if request.review is not None else isinstance(by, Agent)


def refreshes_before_close(by: Actor, request: CloseRequest, watched: bool) -> bool:
    """Whether a close must bring its document's files up to date before it is written and announced
    (docs/handbook/api.md §닫을 때 사유 남기기): a close that awaits review (closes_into_review - an agent's by default,
    whose notice asks the author to look at the result), that names its change with a non-blank close reference
    (request.ref), on a pin of a document whose files the watch follows (watched: a figure document or a view-only
    PDF). Then the author's notice comes after the merged change was pulled and imported. Every other close is
    written at once."""
    return watched and bool(request.ref and request.ref.strip()) and closes_into_review(by, request)


def decide_close(pin: Pin, by: Actor, at: str, request: CloseRequest) -> PinClosed | AlreadyClosed | StaleRevision:
    """Only an open pin must match the supplied revision. Replaying a completed close stays idempotent."""
    match pin:
        case OpenPin():
            conflict = revision_conflict(pin, request.base_rev)
            if conflict is not None:
                return conflict
            return PinClosed(by, at, request.reply, request.ref, request.changes, closes_into_review(by, request))
        case ReviewPin() | DonePin():
            return AlreadyClosed(pin)


def evolve_close(pin: OpenPin, event: PinClosed) -> ReviewPin | DonePin:
    """Apply a close only to a pin whose record is open (state_of); a second application is a caller defect.

    Records done_at, closed_by, reply/ref/changes when given, review when chosen, an ev=close thread entry, clears
    the claim, and bumps rev. changes_at equals done_at, tying the changes to this close. What an earlier close left on
    the open record (CLOSE_FIELDS) goes: this close says nothing it was not told.
    """
    record = pin.record
    if state_of(record) is not OpenPin:
        raise ValueError("a close event can only be applied to an open pin")
    for key in CLOSE_FIELDS + CLAIM_FIELDS:
        record.pop(key, None)
    record["done"] = True
    record["done_at"] = event.at
    record["closed_by"] = signature(event.by)
    if event.reply:
        record["close_reply"] = event.reply
    if event.ref:
        record["close_ref"] = event.ref
    if event.changes:
        record["changes"] = [dict(change) for change in event.changes]
        record["changes_at"] = event.at
    if event.review:
        record["review"] = True
    record["thread"] = with_entry(
        pin.core.thread,
        thread_message(pin.core.thread, author(event.by), event.at, event.reply or "", ev="close", ref=event.ref),
    )
    record["rev"] = rev_after(pin.core.rev)
    return ReviewPin.from_record(record) if event.review else DonePin.from_record(record)


@dataclass(frozen=True)
class PinReopened:
    """The fact that a closed pin was reopened: which one, by whom, when, why, and whom the reason tags."""

    pin: ReviewPin | DonePin
    by: Actor
    at: str
    reason: str | None
    mentions: tuple[str, ...]


@dataclass(frozen=True)
class AlreadyOpen:
    """The pin is open; reopening it changes nothing, so whoever did reopen it stays on record."""

    pin: OpenPin


def decide_reopen(
    pin: Pin, by: Actor, at: str, reason: str | None, mentions: tuple[str, ...]
) -> PinReopened | AlreadyOpen:
    """What reopening does. A closed pin is always reopened; an open one stays as it is, as a closed one does under a
    second close."""
    match pin:
        case OpenPin():
            return AlreadyOpen(pin)
        case ReviewPin() | DonePin():
            return PinReopened(pin, by, at, reason, mentions)


def evolve_reopen(event: PinReopened) -> OpenPin:
    """Reopen the closed pin of the event: done false, who and when, the last close and its review/confirmation
    forgotten, an ev=reopen thread entry carrying the reason and its mentions, and rev bumped."""
    pin = event.pin
    record = dict(pin.record)
    record["done"] = False
    record["reopened_at"] = event.at
    record["reopened_by"] = signature(event.by)
    for key in CLOSE_FIELDS:
        record.pop(key, None)
    record["thread"] = with_entry(
        pin.core.thread,
        thread_message(
            pin.core.thread, author(event.by), event.at, event.reason or "", ev="reopen", mentions=event.mentions
        ),
    )
    record["rev"] = rev_after(pin.core.rev)
    return OpenPin.from_record(record)


@dataclass(frozen=True)
class Replied:
    """The fact of a plain reply: by whom, when, the text, and whom it @-tags."""

    by: Actor
    at: str
    text: str
    mentions: tuple[str, ...]


@dataclass(frozen=True)
class ThreadFull:
    """The thread already holds as many replies as a pin may have; the conversation continues on a new pin."""

    limit: int


def reopens_on_reply(pin: Pin, human: bool, mentioned: Sequence[str], reopen: bool | None) -> bool:
    """Does a reply reopen this pin? The one rule behind the viewer's single [Reply] (docs/handbook/api.md §스레드 (답글)).

    An open pin never changes. Otherwise an explicit `reopen` (true/false, from the request) decides; without one, a
    human's reply on a pin awaiting review or done reopens it - the reply becomes the rework instruction - unless it
    tags a person (then it is a conversation with that person) or the pin is a question (then the reply is an answer).
    An agent's reply never reopens by the rule. `mentioned` is the post's resolved @-tags of people, without the poster.
    The viewer's preview (replyReopens) mirrors this function.
    """
    match pin:
        case OpenPin():
            return False
        case ReviewPin() | DonePin():
            if reopen is not None:
                return bool(reopen)
            if pin.core.kind_req == "question" or not human:
                return False
            return not mentioned


def decide_reply(
    pin: Pin, by: Actor, at: str, text: str, mentions: tuple[str, ...], reopens: bool, limit: int
) -> PinReopened | Replied | ThreadFull:
    """What a reply does: reopen the pin with the reply as the reason, refuse when the thread is full, or add a reply.

    A reopening reply is not counted against the limit - it is recorded as a state-transition entry, like a close. An
    open pin takes every reply as a plain one: reopens_on_reply() never says otherwise.
    """
    match pin:
        case ReviewPin() | DonePin() if reopens:
            return PinReopened(pin, by, at, text, mentions)
        case OpenPin() | ReviewPin() | DonePin():
            pass
    if len(replies(pin.core.thread)) >= limit:
        return ThreadFull(limit)
    return Replied(by, at, text, mentions)


def evolve_reply(pin: PinT, event: Replied) -> PinT:
    """Apply a plain reply: one thread entry with its mentions, and rev bumped. The pin keeps its state."""
    record = dict(pin.record)
    record["thread"] = with_entry(
        pin.core.thread,
        thread_message(pin.core.thread, author(event.by), event.at, event.text, mentions=event.mentions),
    )
    record["rev"] = rev_after(pin.core.rev)
    return type(pin).from_record(record)


def replies(thread: Sequence[ThreadEntry] | None) -> list[ThreadEntry]:
    """The thread's replies, without state-transition entries (ev close/reopen/confirm/assign); none for no thread."""
    return [entry for entry in thread or () if entry.ev is None]


def last_entry(pin: Pin) -> ThreadEntry:
    """The newest entry of pin's thread: the one the reply, close or reopen that just made pin wrote. Asking it of a
    pin without a thread entry is a defect (ValueError)."""
    if not pin.core.thread:
        raise ValueError("pin %r has no thread entry" % pin.core.id)
    return pin.core.thread[-1]
