"""What a pin and an actor can be: state types parsed from stored records, and the typed miss of a load.

A stored pin is a JSON record (docs/handbook/api.md §핀 레코드). Its state is not a stored field; it follows
from done/review (state_of), and the name the API shows for it is the state type's `state` (limn.pins.listing.projection.pin_state).
Every state holds the fields all pins share as one typed `core` (PinCore: id, document, place, note, author, rev,
kind_req, assignee, mentions, thread, and the line-matching state), and lifts the fields only that state has into
typed attributes - an open pin's claim, a closed pin's close, a done pin's confirmation, a Trash copy's drop - so a
claim on a closed pin or a confirmation on an open one has no attribute to live in. Every other field, including
ones an older or newer version wrote, is kept as stored (`fields`), and `record` writes the pin back in the stored
field order: a record parsed and written back unchanged gives the same JSON line, byte for byte.

Parsing is lenient, as the store has always been: a legacy record may lack any of these fields, and a lifted field
whose stored value is not of the expected kind is not lifted - it stays among `fields` exactly as stored, and the
pin reads as if it were absent. The transitions in lifecycle.py and edit.py read the typed attributes, and still
build the next record field by field, because the stored order is part of the byte contract, and parse it into the
next state at once.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import InitVar, dataclass, field
from typing import TYPE_CHECKING, ClassVar, Literal, TypeAlias, TypeGuard, get_args

from limn.platform.values import is_int, is_num

if TYPE_CHECKING:
    from limn.platform.text import FreeText

# A pin, or a part of one, as stored: a JSON object whose fields may hold any JSON value.
Record: TypeAlias = Mapping[str, object]
# The name of a pin's state as the API and pins.md show it (GET /api/pins `state`, docs/handbook/api.md §검토 대기).
StateName: TypeAlias = Literal["open", "review", "done"]
# An actor as a pin records it (claimed_by, closed_by, confirmed_by, dropped_by): {login, name} as
# lifecycle.signature() writes it, kept as stored so a field this version does not know survives.
Signature: TypeAlias = Mapping[str, object]
# kind_req: what a pin asks for - a fix (the default; every legacy pin is one) or an answer (docs/handbook/api.md §스레드).
KindReq: TypeAlias = Literal["fix", "question"]
KIND_REQS: tuple[KindReq, ...] = get_args(KindReq)
# The mark a thread entry may carry (ev): the close, reopen and confirm transitions (limn.pins.lifecycle.rules) and an
# assignee change (limn.pins.editing.rules). A reply has none. limn.pins.record accepts no other stored value.
ThreadEv: TypeAlias = Literal["close", "reopen", "confirm", "assign"]
THREAD_EVENTS: tuple[ThreadEv, ...] = get_args(ThreadEv)


def is_kind_req(v: object) -> TypeGuard[KindReq]:
    """Is v one of KIND_REQS? The check a request parser, the stored-record check and PinCore's lift share."""
    return v in KIND_REQS


def is_thread_ev(v: object) -> TypeGuard[ThreadEv]:
    """Is v one of THREAD_EVENTS - a mark a thread entry may carry? A string compare only (never a hash, so any
    stored JSON value may be asked)."""
    return isinstance(v, str) and v in THREAD_EVENTS


def is_object(value: object) -> TypeGuard[Record]:
    """A JSON object of any fields - the stored form of an actor, an anchor, a changed range and a thread entry."""
    # dict first: it is what JSON gives, and asking whether it is a Mapping costs several times as much.
    return isinstance(value, (dict, Mapping))


def is_list(value: object) -> TypeGuard[Sequence[object]]:
    """A JSON list of any values."""
    return isinstance(value, list)


def is_texts(value: object) -> TypeGuard[Sequence[str]]:
    """A list of strings - how mentions (logins) are stored, on a pin and on a thread entry."""
    return is_list(value) and all(isinstance(item, str) for item in value)


def is_frac(value: object) -> TypeGuard[Sequence[float]]:
    """Four JSON numbers in a list - how a region's frac ([x, y, w, h] as fractions of the page) is stored."""
    return is_list(value) and len(value) == 4 and all(is_num(x) for x in value)


# What a record holds under a key when that is of the kind asked for, as stored; None for a missing field and for one of
# another kind, which its reader leaves among the kept fields.


def _text(record: Record, key: str) -> str | None:
    """A string - how every *_at time and the close's reply and ref are stored."""
    value = record.get(key)
    return value if isinstance(value, str) else None


def _integer(record: Record, key: str) -> int | None:
    """A JSON integer."""
    value = record.get(key)
    return value if is_int(value) else None


def _number(record: Record, key: str) -> float | None:
    """A JSON number (an int stays an int)."""
    value = record.get(key)
    return value if is_num(value) else None


def _flag(record: Record, key: str) -> bool | None:
    """A JSON boolean - how stale is stored."""
    value = record.get(key)
    return value if isinstance(value, bool) else None


def _object(record: Record, key: str) -> Record | None:
    """A JSON object - the stored form of an actor, and of a line pin's anchor (its shape is
    limn.pins.location.line_anchors')."""
    value = record.get(key)
    return value if is_object(value) else None


def _texts(record: Record, key: str) -> Sequence[str] | None:
    """A list of strings (is_texts)."""
    value = record.get(key)
    return value if is_texts(value) else None


def _objects(record: Record, key: str) -> Sequence[Record] | None:
    """A list of JSON objects - the stored form of a thread, and of a close's changed ranges ([{file, lo, hi}])."""
    value = record.get(key)
    return value if _is_objects(value) else None


def _is_objects(value: object) -> TypeGuard[Sequence[Record]]:
    """A list of JSON objects."""
    return is_list(value) and all(is_object(item) for item in value)


def _set(**fields: object) -> dict[str, object]:
    """The stored fields of a lifted group: the ones that are set, in the order given."""
    return {key: value for key, value in fields.items() if value is not None}


@dataclass(frozen=True)
class Claim:
    """The in-progress marker on an open pin (docs/handbook/api.md §처리 중 표시).

    by is claimed_by, the field that makes a claim; at is claimed_at (the store's time string); start, until and eta
    are claim_ts, claim_until and eta_ts in epoch seconds, as stored (an int stays an int). A claim written before
    claim_ts existed has no start, and one without a usable claim_until has lapsed.
    """

    by: Signature
    at: str | None = None
    start: float | None = None
    until: float | None = None
    eta: float | None = None

    def holds(self, now: float) -> bool:
        """Is the claim unexpired at epoch `now`? The rule is claim_unexpired's, on this claim's until."""
        return claim_unexpired(self.until, now)


def _claim_of(record: Record) -> Claim | None:
    """The claim record holds; None without a claimed_by object - then every claim field stays among the kept ones."""
    by = _object(record, "claimed_by")
    if by is None:
        return None
    start, until = _number(record, "claim_ts"), _number(record, "claim_until")
    return Claim(by, _text(record, "claimed_at"), start, until, _number(record, "eta_ts"))


def _claim_stored(claim: Claim) -> dict[str, object]:
    """The claim back as stored fields, each part that is set."""
    return _set(
        claimed_by=claim.by, claimed_at=claim.at, claim_ts=claim.start, claim_until=claim.until, eta_ts=claim.eta
    )


# Twice the longest claim (claims/input.py CLAIM_TTL_MAX). A claim that would last longer was timed by a clock that ran
# ahead and was set right since.
CLAIM_REACH_S = 4 * 3600


def claim_unexpired(until: object, now: float) -> bool:
    """The one expiry rule of a claim: is `until` (a stored claim_until) a JSON number of epoch seconds after epoch
    `now`, and no further ahead than CLAIM_REACH_S? Epoch seconds are independent of timezone; a missing or
    non-numeric claim_until has lapsed, and one without a finite end holds."""
    # Compared and not subtracted: a stored integer may be larger than any float.
    return is_num(until) and until > now and (until <= now + CLAIM_REACH_S or until == math.inf)


@dataclass(frozen=True)
class Close:
    """How a closed pin was closed: done_at, closed_by, and what the closer left - close_reply, close_ref, changes.

    Every part may be missing: a close from before a field existed lacks it, and reply, ref and changes are optional
    in a close request. changes_at is the done_at of the close that recorded the changes (api.md §핀 단위 변경 보기).
    """

    at: str | None = None
    by: Signature | None = None
    reply: FreeText | None = None
    ref: str | None = None
    changes: Sequence[Record] | None = None
    changes_at: str | None = None


def _close_of(record: Record) -> Close:
    """What record holds of a close; a part that is missing or of another kind is None and stays among the kept
    fields."""
    return Close(
        at=_text(record, "done_at"),
        by=_object(record, "closed_by"),
        reply=_text(record, "close_reply"),
        ref=_text(record, "close_ref"),
        changes=_objects(record, "changes"),
        changes_at=_text(record, "changes_at"),
    )


def _close_stored(close: Close) -> dict[str, object]:
    """The close back as stored fields, each part that is set."""
    return _set(
        done_at=close.at,
        closed_by=close.by,
        close_reply=close.reply,
        close_ref=close.ref,
        changes=close.changes,
        changes_at=close.changes_at,
    )


@dataclass(frozen=True)
class Confirmation:
    """The person who confirmed a pin that awaited review, and when (confirmed_by, confirmed_at)."""

    by: Signature
    at: str


def _confirmation_of(record: Record) -> Confirmation | None:
    """The confirmation record holds, whole - confirmed_by an object and confirmed_at a string - or None."""
    by, at = _object(record, "confirmed_by"), _text(record, "confirmed_at")
    return None if by is None or at is None else Confirmation(by, at)


def _confirmation_stored(confirmation: Confirmation) -> dict[str, object]:
    """The confirmation back as stored fields."""
    return {"confirmed_by": confirmation.by, "confirmed_at": confirmation.at}


@dataclass(frozen=True)
class Dropped:
    """When a pin was deleted into the Trash, and by whom (dropped_at, dropped_by); dropped_at also dates the copy's
    expiry. by is None for a hand-written copy without dropped_by - its dropped_at still dates it."""

    at: str
    by: Signature | None = None


def _dropped_of(record: Record) -> Dropped | None:
    """The drop a Trash copy holds; None without a dropped_at string - then dropped_by stays among the kept fields."""
    at = _text(record, "dropped_at")
    return None if at is None else Dropped(at, _object(record, "dropped_by"))


def _dropped_stored(dropped: Dropped) -> dict[str, object]:
    """The drop back as stored fields, each part that is set."""
    return _set(dropped_at=dropped.at, dropped_by=dropped.by)


def _others(record: Record, lifted: Record) -> dict[str, object]:
    """The record's fields that were not lifted, in stored order."""
    return {key: value for key, value in record.items() if key not in lifted}


def _render(fields: Record, order: Sequence[str], lifted: Record) -> dict[str, object]:
    """The stored record: every field in the place `order` gives it, the lifted ones from the state and the rest as
    kept. Fields `order` does not name (a state built in code rather than parsed) follow in fields-then-lifted order."""
    merged = {**fields, **lifted}
    return {**{key: merged[key] for key in order if key in merged}, **merged}


def _copied(written: Record, core: PinCore) -> dict[str, object]:
    """A caller's own copy of a pin's stored record: a new dict with a new thread list of new entries, so a step that
    builds the pin's next record may set a field or append to the thread. Every other value is the pin's own, as it
    is among its fields. A rendering reads each record several times, so only the copy is made per call."""
    out = dict(written)
    if core.thread is not None:
        out["thread"] = [entry.record for entry in core.thread]
    return out


def _check(state: object, fields: Record, lifted: Record) -> None:
    """Guard a state built from trusted data: its stored done/review must name this very state, and a lifted field
    must not also sit among the kept ones (writing the record back would have to pick one). A violation is a defect."""
    if state_of(fields) is not type(state):
        raise ValueError(
            "%s cannot hold done=%r, review=%r" % (type(state).__name__, fields.get("done"), fields.get("review"))
        )
    if lifted.keys() & fields.keys():
        raise ValueError(
            "%s lifts %s but also keeps it" % (type(state).__name__, sorted(lifted.keys() & fields.keys()))
        )


@dataclass(frozen=True)
class ThreadEntry:
    """One entry of a pin's thread (docs/handbook/api.md §스레드 (답글)): a reply, or a state-transition mark (ev).

    id, by, at and text are what every entry this server writes has; ev marks a transition, ref is a close's
    reference and mentions the entry's @-tags, each only when given. Parsed like a pin: a part that is missing or of
    the wrong kind is not lifted and stays among `fields` as stored (an ev outside THREAD_EVENTS too), and `record`
    writes the entry back in its stored field order.
    """

    id: int | None = None
    by: Signature | None = None
    at: str | None = None
    text: FreeText | None = None
    ev: ThreadEv | None = None
    ref: str | None = None
    mentions: Sequence[str] | None = None
    fields: Record = field(default_factory=dict[str, object])
    order: tuple[str, ...] = field(default=(), compare=False, repr=False)
    # The entry as stored, put together once when it is made. Never handed out: record copies it.
    _written: Record = field(init=False, compare=False, repr=False)
    # The lifted fields as stored, from a parse that has just taken them apart; read from the parts when not given.
    _parsed: InitVar[Record | None] = None

    def __post_init__(self, _parsed: Record | None) -> None:
        """Reject a part held both lifted and kept (writing the entry back would have to pick one): a defect."""
        stored = self._lifted() if _parsed is None else _parsed
        twice = stored.keys() & self.fields.keys()
        if twice:
            raise ValueError("ThreadEntry lifts %s but also keeps it" % sorted(twice))
        object.__setattr__(self, "_written", _render(self.fields, self.order, stored))

    @classmethod
    def from_record(cls, entry: Record) -> ThreadEntry:
        """The entry a stored thread object describes; never fails."""
        ev = entry.get("ev")
        id_, by, at, text = _integer(entry, "id"), _object(entry, "by"), _text(entry, "at"), _text(entry, "text")
        mark, ref, mentions = ev if is_thread_ev(ev) else None, _text(entry, "ref"), _texts(entry, "mentions")
        taken = _set(id=id_, by=by, at=at, text=text, ev=mark, ref=ref, mentions=mentions)
        return cls(id_, by, at, text, mark, ref, mentions, _others(entry, taken), tuple(entry), taken)

    def _lifted(self) -> dict[str, object]:
        """The lifted parts as stored fields, each one that is set."""
        return _set(
            id=self.id, by=self.by, at=self.at, text=self.text, ev=self.ev, ref=self.ref, mentions=self.mentions
        )

    @property
    def record(self) -> dict[str, object]:
        """The entry as stored: a new dict in stored field order."""
        return dict(self._written)


@dataclass(frozen=True)
class LineSpan:
    """Where a line pin points: its .tex file (the absolute path as stored) and the lines lo..hi (1-based, inclusive).

    How it was placed there - name, the PDF page and frac it was dragged on, raw_lo/raw_hi, kind, via, score, fill, rival, scope,
    the build of its mark, file_rel - is lifted on the pin's core (PinCore); its quote is kept among the pin's fields.
    """

    file: str
    lo: int
    hi: int


@dataclass(frozen=True)
class Region:
    """Where a view-only PDF pin points (is_region_pin): the PDF (its path as stored), the page (1-based) and frac,
    the region as fractions of the page [x, y, w, h] - the stored list itself. Its pdf_build is lifted on the core and
    its quote kept among the pin's fields as stored."""

    pdf: str
    page: int
    frac: Sequence[float]


# Where a pin points: lines of a .tex file, or a region of a view-only PDF's page.
PinPlace: TypeAlias = LineSpan | Region


def _place_of(record: Record) -> PinPlace | None:
    """The place a stored record gives, lifted whole or not at all: a Region when the record is shaped as a region pin
    (is_region_pin) with an integer page and a four-number frac; a LineSpan when it is not and has a non-empty file
    string and integer lo and hi. None otherwise - then every one of those fields stays among the kept ones."""
    if is_region_pin(record):
        pdf, page, frac = _text(record, "pdf"), _integer(record, "page"), record.get("frac")
        return Region(pdf, page, frac) if pdf and page is not None and is_frac(frac) else None
    file, lo, hi = _text(record, "file"), _integer(record, "lo"), _integer(record, "hi")
    return LineSpan(file, lo, hi) if file and lo is not None and hi is not None else None


def _place_stored(place: PinPlace | None) -> dict[str, object]:
    """A lifted place back as its stored fields."""
    match place:
        case LineSpan():
            return {"file": place.file, "lo": place.lo, "hi": place.hi}
        case Region():
            return {"pdf": place.pdf, "page": place.page, "frac": place.frac}
        case None:
            return {}


@dataclass(frozen=True)
class PinCore:
    """What a pin is whatever its state: the fields every state shares, typed (docs/handbook/api.md §핀 레코드).

    id; doc, the document key (a pin from before several documents has none); place; note; at and author, when and
    by whom it was made; rev (a missing rev counts as 0 wherever a rev is compared or bumped); kind_req (none is a
    fix); assignee; mentions, the note's @-tags; thread; the line-matching state - anchor (the head/tail text a line
    pin follows, kept as stored for limn.pins.location.line_anchors), synced_at (epoch seconds), stale and sync; how the pin was placed -
    name (the file's name, or the PDF's), kind and scope (the rung of the range ladder), via and score (the path and
    score of the pick), fill and rival (a figure map pick's: how much of the element the drag covers, and whether
    another element rivals the choice), raw_lo/raw_hi (the dragged lines before the ladder), a line pin's PDF mark (page and frac,
    the page and box it was dragged on - a region pin's are its place), pdf_build and the legacy frac_build (the build
    those coordinates belong to), file_rel (the file relative to the manuscript root, ADR-0006); and the edit marker
    (edited_at, edited_by). Each is lifted only when stored with its kind - mentions a list of strings, thread a list
    of objects (each a ThreadEntry), frac four numbers - and place only whole; anything else stays among the state's
    kept fields as stored, and the core reads it as absent. The quote is never lifted: the record check does not vouch
    for its kind, so readers take it as stored.
    """

    id: int | None = None
    doc: str | None = None
    place: PinPlace | None = None
    note: FreeText | None = None
    at: str | None = None
    author: Signature | None = None
    rev: int | None = None
    kind_req: KindReq | None = None
    assignee: str | None = None
    mentions: Sequence[str] | None = None
    thread: Sequence[ThreadEntry] | None = None
    anchor: Record | None = None
    synced_at: float | None = None
    stale: bool | None = None
    sync: str | None = None
    name: str | None = None
    kind: str | None = None
    scope: str | None = None
    via: str | None = None
    score: float | None = None
    fill: float | None = None
    rival: bool | None = None
    raw_lo: int | None = None
    raw_hi: int | None = None
    page: int | None = None
    frac: Sequence[float] | None = None
    pdf_build: str | None = None
    frac_build: str | None = None
    file_rel: str | None = None
    edited_at: str | None = None
    edited_by: Signature | None = None

    def __post_init__(self) -> None:
        """Reject a page or frac held both by a Region place and by the core (writing it back would have to pick one):
        a defect."""
        if isinstance(self.place, Region) and (self.page is not None or self.frac is not None):
            raise ValueError("PinCore holds page/frac beside a Region place")

    @classmethod
    def from_record(cls, record: Record) -> PinCore:
        """The shared fields a stored record holds with their kind; never fails. A Region place takes the record's
        page and frac, so the core lifts them only for another place."""
        thread, place = _objects(record, "thread"), _place_of(record)
        kind_req, frac = record.get("kind_req"), record.get("frac")
        on_region = isinstance(place, Region)
        return cls(
            id=_integer(record, "id"),
            doc=_text(record, "doc"),
            place=place,
            note=_text(record, "note"),
            at=_text(record, "at"),
            author=_object(record, "author"),
            rev=_integer(record, "rev"),
            kind_req=kind_req if is_kind_req(kind_req) else None,
            assignee=_text(record, "assignee"),
            mentions=_texts(record, "mentions"),
            thread=None if thread is None else tuple(ThreadEntry.from_record(entry) for entry in thread),
            anchor=_object(record, "anchor"),
            synced_at=_number(record, "synced_at"),
            stale=_flag(record, "stale"),
            sync=_text(record, "sync"),
            name=_text(record, "name"),
            kind=_text(record, "kind"),
            scope=_text(record, "scope"),
            via=_text(record, "via"),
            score=_number(record, "score"),
            fill=_number(record, "fill"),
            rival=_flag(record, "rival"),
            raw_lo=_integer(record, "raw_lo"),
            raw_hi=_integer(record, "raw_hi"),
            page=None if on_region else _integer(record, "page"),
            frac=frac if not on_region and is_frac(frac) else None,
            pdf_build=_text(record, "pdf_build"),
            frac_build=_text(record, "frac_build"),
            file_rel=_text(record, "file_rel"),
            edited_at=_text(record, "edited_at"),
            edited_by=_object(record, "edited_by"),
        )

    @property
    def pid(self) -> int:
        """The pin's id. Every pin the store hands out has an integer one (limn.pins.record checks it); asking a pin
        built without one is a defect (ValueError)."""
        if self.id is None:
            raise ValueError("a pin without an id has no identity")
        return self.id

    @property
    def author_login(self) -> str | None:
        """The login of the pin's author, whom its notices go to; None for a pin without a recorded one."""
        return None if self.author is None else _text(self.author, "login")

    def stored(self) -> dict[str, object]:
        """The core back as stored fields, each one that is set: the plain ones, then the place, then the thread with
        every entry written back as stored."""
        out = _set(
            id=self.id,
            doc=self.doc,
            note=self.note,
            at=self.at,
            author=self.author,
            rev=self.rev,
            kind_req=self.kind_req,
            assignee=self.assignee,
            mentions=self.mentions,
            anchor=self.anchor,
            synced_at=self.synced_at,
            stale=self.stale,
            sync=self.sync,
            name=self.name,
            kind=self.kind,
            scope=self.scope,
            via=self.via,
            score=self.score,
            fill=self.fill,
            rival=self.rival,
            raw_lo=self.raw_lo,
            raw_hi=self.raw_hi,
            page=self.page,
            frac=self.frac,
            pdf_build=self.pdf_build,
            frac_build=self.frac_build,
            file_rel=self.file_rel,
            edited_at=self.edited_at,
            edited_by=self.edited_by,
        )
        out.update(_place_stored(self.place))
        if self.thread is not None:
            out["thread"] = [entry.record for entry in self.thread]
        return out


@dataclass(frozen=True)
class OpenPin:
    """A pin nobody has closed: its stored done is false or missing. Only an open pin carries a claim.

    A pin reopened after a close keeps that close's done_at/closed_by among its fields - the history of an earlier
    close, not a close of this pin; claim fields without a claimed_by object are kept there too and are no claim.
    """

    state: ClassVar[StateName] = "open"
    core: PinCore
    claim: Claim | None
    fields: Record
    order: tuple[str, ...] = field(default=(), compare=False, repr=False)
    # The pin as stored, put together once when it is made. Never handed out: record copies it (_copied).
    _written: Record = field(init=False, compare=False, repr=False)
    # The lifted fields as stored, from a parse that has just taken them apart; _lifted() when not given.
    _parsed: InitVar[Record | None] = None

    def __post_init__(self, _parsed: Record | None) -> None:
        """Reject a stored done that says closed, or a core or claim field held twice."""
        stored = self._lifted() if _parsed is None else _parsed
        _check(self, self.fields, stored)
        object.__setattr__(self, "_written", _render(self.fields, self.order, stored))

    def _lifted(self) -> dict[str, object]:
        """The core and the claim as stored fields."""
        return {**self.core.stored(), **(_claim_stored(self.claim) if self.claim else {})}

    @classmethod
    def from_record(cls, record: Record) -> OpenPin:
        """The open pin a stored record describes; ValueError if its done says it is closed."""
        core = PinCore.from_record(record)
        claim = _claim_of(record)
        lifted = {**core.stored(), **(_claim_stored(claim) if claim else {})}
        return cls(core, claim, _others(record, lifted), tuple(record), lifted)

    @property
    def record(self) -> dict[str, object]:
        """The pin as stored: a new dict in stored field order, the core and the claim written back where they were."""
        return _copied(self._written, self.core)


@dataclass(frozen=True)
class ReviewPin:
    """Closed by an agent and waiting for a person to confirm it: done and review are both true. It has a close and
    no claim; a confirmation comes only with the move to done."""

    state: ClassVar[StateName] = "review"
    core: PinCore
    close: Close
    fields: Record
    order: tuple[str, ...] = field(default=(), compare=False, repr=False)
    # The pin as stored, put together once when it is made. Never handed out: record copies it (_copied).
    _written: Record = field(init=False, compare=False, repr=False)
    # The lifted fields as stored, from a parse that has just taken them apart; _lifted() when not given.
    _parsed: InitVar[Record | None] = None

    def __post_init__(self, _parsed: Record | None) -> None:
        """Reject stored done/review that do not say awaiting review, or a core or close field held twice."""
        stored = self._lifted() if _parsed is None else _parsed
        _check(self, self.fields, stored)
        object.__setattr__(self, "_written", _render(self.fields, self.order, stored))

    def _lifted(self) -> dict[str, object]:
        """The core and the close as stored fields."""
        return {**self.core.stored(), **_close_stored(self.close)}

    @classmethod
    def from_record(cls, record: Record) -> ReviewPin:
        """The pin awaiting review a stored record describes; ValueError unless done and review are true."""
        core = PinCore.from_record(record)
        close = _close_of(record)
        lifted = {**core.stored(), **_close_stored(close)}
        return cls(core, close, _others(record, lifted), tuple(record), lifted)

    @property
    def record(self) -> dict[str, object]:
        """The pin as stored: a new dict in stored field order, the core and the close written back where they were."""
        return _copied(self._written, self.core)


@dataclass(frozen=True)
class DonePin:
    """Closed for good: done without review. It has a close, a confirmation when a person confirmed it out of review,
    and no claim. A legacy done record with no review field is done too."""

    state: ClassVar[StateName] = "done"
    core: PinCore
    close: Close
    confirmation: Confirmation | None
    fields: Record
    order: tuple[str, ...] = field(default=(), compare=False, repr=False)
    # The pin as stored, put together once when it is made. Never handed out: record copies it (_copied).
    _written: Record = field(init=False, compare=False, repr=False)
    # The lifted fields as stored, from a parse that has just taken them apart; _lifted() when not given.
    _parsed: InitVar[Record | None] = None

    def __post_init__(self, _parsed: Record | None) -> None:
        """Reject stored done/review that do not say done, or a core, close or confirmation field held twice."""
        stored = self._lifted() if _parsed is None else _parsed
        _check(self, self.fields, stored)
        object.__setattr__(self, "_written", _render(self.fields, self.order, stored))

    def _lifted(self) -> dict[str, object]:
        """The core, the close and the confirmation as stored fields."""
        return {
            **self.core.stored(),
            **_close_stored(self.close),
            **(_confirmation_stored(self.confirmation) if self.confirmation else {}),
        }

    @classmethod
    def from_record(cls, record: Record) -> DonePin:
        """The done pin a stored record describes; ValueError unless done is set and review is not true. A
        confirmation is lifted only whole - confirmed_by an object and confirmed_at a string."""
        core = PinCore.from_record(record)
        close = _close_of(record)
        confirmation = _confirmation_of(record)
        lifted = {
            **core.stored(),
            **_close_stored(close),
            **(_confirmation_stored(confirmation) if confirmation else {}),
        }
        return cls(core, close, confirmation, _others(record, lifted), tuple(record), lifted)

    @property
    def record(self) -> dict[str, object]:
        """The pin as stored: a new dict in stored field order, the core, close and confirmation written back where
        they were."""
        return _copied(self._written, self.core)


Pin: TypeAlias = OpenPin | ReviewPin | DonePin


def state_of(record: Record) -> type[OpenPin] | type[ReviewPin] | type[DonePin]:
    """The state type a stored record is in - the one rule of a pin's state, never stored: not done is open; done
    with review true is awaiting review; any other done (a legacy done:true without review too) is done. Reads only
    done and review, so it is cheap enough for every pin of every read (limn.pins.listing.projection.pin_state)."""
    if not record.get("done"):
        return OpenPin
    if record.get("review") is True:
        return ReviewPin
    return DonePin


def parse_pin(record: Record) -> Pin:
    """The state type of a stored record, by the rule of state_of(), with that state's fields lifted. Never fails:
    any JSON object is some state, and whatever does not fit is kept as stored."""
    return state_of(record).from_record(record)


@dataclass(frozen=True)
class TrashedPin:
    """A deleted pin in the Trash (pins.dropped.jsonl): the pin as it was, and who dropped it when - restorable by id.

    dropped is lifted when dropped_at is a string (drop() always writes it with dropped_by, an object); a dropped_by
    that is not an object, or one without a dropped_at string, stays among the pin's kept fields as stored.
    """

    pin: Pin
    dropped: Dropped | None
    order: tuple[str, ...] = field(default=(), compare=False, repr=False)

    def __post_init__(self) -> None:
        """Reject a drop field that the pin also holds."""
        twice = self._drop().keys() & self.pin.record.keys()
        if twice:
            raise ValueError("TrashedPin lifts %s but the pin also keeps it" % sorted(twice))

    @classmethod
    def from_record(cls, record: Record) -> TrashedPin:
        """The Trash copy a stored entry describes: the drop lifted, the rest parsed as the pin it was."""
        dropped = _dropped_of(record)
        return cls(parse_pin(_others(record, _dropped_stored(dropped) if dropped else {})), dropped, tuple(record))

    def _drop(self) -> dict[str, object]:
        """The drop as stored fields."""
        return _dropped_stored(self.dropped) if self.dropped else {}

    @property
    def record(self) -> dict[str, object]:
        """The entry as stored: a new dict in stored field order, the drop written back where it was."""
        return _render(self.pin.record, self.order, self._drop())


@dataclass(frozen=True)
class Person:
    """A human actor as stored in pins: login, display name, and an optional avatar URL for thread entries."""

    login: str
    name: str
    pic: str | None = None


@dataclass(frozen=True)
class Agent:
    """A non-human actor: a headerless loopback request or an API-token principal."""

    login: str
    name: str


Actor: TypeAlias = Person | Agent


def is_region_pin(record: object) -> bool:
    """Is this a pin on a view-only PDF document - no file, but a pdf path? Told purely by the record's shape: even if the
    current configuration no longer has that document, the record is not broken (treating it as broken would delete
    the pin on the next write)."""
    return is_object(record) and record.get("file") is None and bool(_text(record, "pdf"))


@dataclass(frozen=True)
class PinNotFound:
    """No pin with this id is in the store; the API answers ok:false rather than an error."""

    pid: int


EventType: TypeAlias = Literal["mention", "review_requested", "replied", "reopened", "assigned", "dropped"]
