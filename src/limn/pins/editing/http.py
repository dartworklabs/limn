"""HTTP entry points and responses for pin creation and editing."""

from collections.abc import Callable, Collection
from dataclasses import dataclass, replace
from typing import NoReturn, TypeAlias

from limn.pins.editing import input as editing_input
from limn.pins.editing.moved_rules import AddOutcome, EditOutcome, MovedPin
from limn.pins.editing.rules import (
    AddRequest,
    ClosedPinReshaped,
    EditBaseChanged,
    NoteTooLong,
    PinOutsideTree,
    PinReplayed,
    RangeOutsideFile,
    SourceChanged,
    StaleEdit,
    SuggestBaseChanged,
    SuggestNoop,
    SuggestRangeTooLong,
    SuggestRefusal,
    SuggestTextTooLong,
    SuggestUnsupported,
    VerdictByAgent,
    VerdictConflict,
    VerdictFixed,
    VerdictPageTarget,
    VerdictRefusal,
    VerdictUnknown,
    VerdictUnsupported,
)
from limn.pins.editing.service import EditTarget, PinEditing
from limn.pins.model import DonePin, LineSpan, OpenPin, PinNotFound, Record, ReviewPin
from limn.runtime.documents import Doc
from limn.security.access import PostAuthority
from limn.web.answers import accepted
from limn.web.errors import HTTPError, InputRejected
from limn.web.parse import DocumentFacts, Json

Body: TypeAlias = dict[str, object]

# The 409 a suggested edit gets when the lines it would replace no longer read as its base: the body adds `current`,
# what they read now, so the author can rewrite against it (and an edit's 409 the latest `pin`, like a stale edit's).
SUGGEST_BASE_CHANGED = (
    "제안 수정의 base 가 지금 원문과 다릅니다 — 그사이 그 줄들이 바뀌었습니다. current 의 지금 글을 보고 다시 쓰세요."
)
# The 409 of a line place counted in another version of its file (src_mtime) whose text is not in the file now, or whose
# version the server does not have: nothing was saved, and the place has to be picked again.
SOURCE_CHANGED = "원고가 바뀌어 고른 글을 찾지 못했습니다 — 자리를 다시 골라 주세요"
# The refusals of a new pin's body that a well-formed body gets from the manuscript, the build or the people as they are
# now. The first send of the same body may have been accepted before those changed, so they do not outrank its key.
GONE_SINCE = frozenset({"file_not_found", "range_outside_file", "page_out_of_range", "unknown_assignee"})
# The refusals of a new pin's verdict (docs/superpowers/specs/2026-10-26-verdict-pins.md §HTTP API): agent contract
# strings, never reworded.
VERDICT_HUMAN = "판정은 사람이 정합니다 — 에이전트는 판정 핀을 만들지 않습니다."
VERDICT_UNSUPPORTED = "이 문서에는 판정 낱말이 없습니다."
VERDICT_UNKNOWN = "이 문서의 판정 낱말이 아닙니다."
VERDICT_CONFLICT = "판정 핀은 질문·제안 수정과 함께 쓰지 않습니다."
VERDICT_FIXED = "판정 핀은 판정과 대상을 바꾸지 않습니다 — 새 판정 핀을 찍거나 이 핀을 지웁니다."
VERDICT_PAGE_TARGET = "그 쪽의 그림을 확인하지 못했습니다 — 그림 위를 끌어 고른 뒤 판정합니다."


@dataclass(frozen=True)
class EditingRequests:
    """The run-specific collaborators used by pin create and edit requests."""

    pin_editing: PinEditing
    known_people: Callable[[], Collection[str]]
    document_facts: Callable[[Doc], DocumentFacts]
    edit_scope: Callable[[int], EditTarget]
    public: Callable[[Record], dict[str, object]]

    def assignee_people(self, body: dict[str, object]) -> Collection[str]:
        """Read known assignees only when the body names one."""
        return self.known_people() if body.get("assignee") is not None else ()


def add(app: EditingRequests, document: Doc, actor: PostAuthority, body: dict[str, object]) -> Body:
    """Parse and create one pin after shared guards and document selection - or, for a body with `replay_only: true`,
    only answer whether its idempotency key is held (replay). A body refused only by what is there now (GONE_SINCE)
    whose key a pin holds is a resend, answered with that pin (docs/handbook/api.md §멱등 키 (`idem`))."""
    if body.get("replay_only") is True:
        return replay(app, document, actor, body)
    parsed = editing_input.parse_add(body, app.assignee_people(body), app.document_facts(document))
    match parsed:
        case InputRejected(reason=reason) if reason in GONE_SINCE:
            held = held_pin(app, document, actor, body)
            if held is not None:
                return replayed(held)
        case InputRejected() | AddRequest():
            pass
    return add_answer(app.pin_editing.add_pin(document, accepted(parsed), actor))


def held_pin(app: EditingRequests, document: Doc, actor: PostAuthority, body: Json) -> int | None:
    """The id of the pin that holds the body's idempotency key, None when no pin does or the body has no key. 400
    bad_idem for a malformed one."""
    if body.get("idem") is None:
        return None
    return app.pin_editing.keyed_pin(document, accepted(editing_input.parse_replay_key(body)), actor)


def replayed(pid: int) -> Body:
    """The answer of a key that is already held: its pin's id, and that nothing was made."""
    return {"id": pid, "replay": True}


def replay(app: EditingRequests, document: Doc, actor: PostAuthority, body: dict[str, object]) -> Body:
    """POST /api/pin {idem, replay_only: true}: the pin that already holds the key as {id, replay: true}, or 409
    idem_unknown when none does. Nothing is created either way and no other field of the body is read - a viewer asks
    this for a queued pin whose earlier send may have landed, before it looks for the pin's place again, which may be
    gone by then. 400 bad_idem for a key that is malformed or missing (the question has no meaning without one)."""
    key = accepted(editing_input.parse_replay_key(body))
    pid = app.pin_editing.keyed_pin(document, key, actor)
    if pid is None:
        raise HTTPError(409, "이 멱등 키(idem)로 만든 핀이 없습니다.", reason="idem_unknown")
    return replayed(pid)


def edit(app: EditingRequests, pid: int, actor: PostAuthority, body: dict[str, object]) -> Body:
    """Check edit fields before loading the pin's document, then validate its location against that document - or,
    for a verdict pin, leave it unread for the editing rules to refuse (verdict_fixed). Whether the pin has pages is
    its own record's answer (EditTarget.pages), so a pin whose document this run does not serve keeps its page fields
    whatever document stands in for it."""
    parsed = accepted(editing_input.parse_edit(body, app.assignee_people(body)))
    target = app.edit_scope(pid)
    facts = app.document_facts(target.document)
    place = accepted(
        editing_input.parse_edit_place(parsed, target.region, facts, verdict=target.verdict, pages=target.pages)
    )
    request = replace(parsed.request, place=place)
    result = app.pin_editing.edit_pin(
        pid, request, actor, target.region, target.document.takes_suggestions, pages=target.pages
    )
    return edit_answer(result, app.public)


def moved_lines(lines: LineSpan) -> Body:
    """The lines a pin was written on, for a place counted in another version of its file: {"lo", "hi"}."""
    return {"lo": lines.lo, "hi": lines.hi}


def add_answer(result: AddOutcome) -> Body:
    """POST /api/pin: the new pin's id - with `moved`, the lines it was written on, when its place was counted in
    another version of the file - or, when its idempotency key is already held, that pin's id with `replay: true` -
    or 409 source_changed when the text its lines were counted on cannot be found, or the refusal of its suggested
    edit - 400 for the suggestion's own rules (suggest_refused), 409 suggest_base_changed with `current` when its lines
    no longer read as its base - or of its verdict (verdict_refused)."""
    match result:
        case OpenPin(core=core):
            return {"id": core.id}
        case MovedPin(pin=OpenPin(core=core) | ReviewPin(core=core) | DonePin(core=core), lines=lines):
            return {"id": core.id, "moved": moved_lines(lines)}
        case PinReplayed(pid=pid):
            return replayed(pid)
        case SourceChanged():
            raise HTTPError(409, SOURCE_CHANGED, reason="source_changed")
        case SuggestBaseChanged(current=current):
            raise HTTPError(409, SUGGEST_BASE_CHANGED, reason="suggest_base_changed", current=current)
        case SuggestUnsupported() | SuggestRangeTooLong() | SuggestTextTooLong() | SuggestNoop():
            suggest_refused(result)
        case VerdictByAgent() | VerdictUnsupported() | VerdictUnknown() | VerdictConflict() | VerdictPageTarget():
            verdict_refused(result)


def verdict_refused(result: VerdictRefusal) -> NoReturn:
    """The refusal of a new pin's verdict: 403 verdict_human for an agent, 400 verdict_unsupported for a document
    without usable words, 400 verdict_unknown with the document's keys as `choices`, 400 verdict_conflict for a
    question or a suggested edit, 400 verdict_page_target for a whole figure its build's map does not confirm."""
    match result:
        case VerdictByAgent():
            raise HTTPError(403, VERDICT_HUMAN, reason="verdict_human")
        case VerdictUnsupported():
            raise HTTPError(400, VERDICT_UNSUPPORTED, reason="verdict_unsupported")
        case VerdictUnknown(choices=choices):
            raise HTTPError(400, VERDICT_UNKNOWN, reason="verdict_unknown", choices=list(choices))
        case VerdictConflict():
            raise HTTPError(400, VERDICT_CONFLICT, reason="verdict_conflict")
        case VerdictPageTarget():
            raise HTTPError(400, VERDICT_PAGE_TARGET, reason="verdict_page_target")


def suggest_refused(result: SuggestRefusal) -> NoReturn:
    """The 400 of a suggestion's own rule (limn.pins.editing.rules.check_suggestion), the same for a new pin and an
    edit: suggest_unsupported, suggest_too_long (the range or a text, with its count and limit) or suggest_noop."""
    match result:
        case SuggestUnsupported():
            raise HTTPError(
                400,
                "제안 수정은 LaTeX·Markdown 문서의 줄 핀에만 둘 수 있습니다 — 보기 전용 PDF·그림 문서의 핀과 영역 핀은 메모로 요청하세요.",
                reason="suggest_unsupported",
            )
        case SuggestRangeTooLong(lines=lines, limit=limit):
            raise HTTPError(
                400,
                "제안 수정은 %d줄 이하의 범위에만 둘 수 있습니다(이 범위는 %d줄)." % (limit, lines),
                reason="suggest_too_long",
            )
        case SuggestTextTooLong(field=field, length=length, limit=limit):
            raise HTTPError(
                400, "suggest.%s 가 너무 깁니다(%d자, %d자 이하)." % (field, length, limit), reason="suggest_too_long"
            )
        case SuggestNoop():
            raise HTTPError(400, "suggest.text 가 base 와 같습니다 — 바꿀 글이 없습니다.", reason="suggest_noop")


def edit_answer(result: EditOutcome, show: Callable[[Record], object]) -> Body:
    """POST /api/pins/{id}/edit for every outcome, preserving the contract's statuses and bodies. An accepted edit
    whose loc was counted in another version of the file adds `moved`, the lines the pin was written on; one whose
    text cannot be found is 409 source_changed, without a `pin`: the pin itself did not change."""
    match result:
        case OpenPin(record=record) | ReviewPin(record=record) | DonePin(record=record):
            return {"ok": True, "pin": show(record)}
        case MovedPin(pin=OpenPin(record=record) | ReviewPin(record=record) | DonePin(record=record), lines=lines):
            return {"ok": True, "pin": show(record), "moved": moved_lines(lines)}
        case SourceChanged():
            raise HTTPError(409, SOURCE_CHANGED, reason="source_changed")
        case PinNotFound(pid=pid):
            raise HTTPError(404, "핀 #%d 이 없습니다." % pid, reason="pin_not_found")
        case VerdictFixed():
            raise HTTPError(400, VERDICT_FIXED, reason="verdict_fixed")
        case ClosedPinReshaped(pin=ReviewPin(record=record) | DonePin(record=record)):
            raise HTTPError(409, "done", pin=show(record), detail="닫힌 핀은 메모만 고칠 수 있습니다.", reason="done")
        case StaleEdit(pin=OpenPin(record=record) | ReviewPin(record=record) | DonePin(record=record)):
            raise HTTPError(409, "conflict", pin=show(record), reason="conflict")
        case NoteTooLong(length=length, limit=limit):
            raise HTTPError(
                400, "덧붙이면 메모가 너무 깁니다(%d자, %d자 이하)." % (length, limit), reason="note_too_long"
            )
        case PinOutsideTree():
            raise HTTPError(
                400,
                "원고 디렉토리 밖을 가리키는 핀입니다 — 위치 다시 잡기(loc)로 고치세요.",
                reason="pin_outside_manuscript",
            )
        case RangeOutsideFile(lines=lines, lo=lo, hi=hi):
            raise HTTPError(
                400, "줄 범위가 파일(%d줄) 밖입니다: L%d-L%d" % (lines, lo, hi), reason="range_outside_file"
            )
        case SuggestUnsupported() | SuggestRangeTooLong() | SuggestTextTooLong() | SuggestNoop():
            suggest_refused(result)
        case EditBaseChanged(
            pin=OpenPin(record=record) | ReviewPin(record=record) | DonePin(record=record), current=current
        ):
            raise HTTPError(409, SUGGEST_BASE_CHANGED, reason="suggest_base_changed", current=current, pin=show(record))
