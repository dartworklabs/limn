"""Pure editing commands, decisions and stored-record transitions.

All external facts arrive as values; records preserve their field insertion order.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from posixpath import isabs
from typing import Literal, TypeAlias

from limn.pins.editing.values import (
    ASSIGNEE_AGENT,
    KIND_MAX,
    NOTE_APPEND_MAX,
    NOTE_MAX,
    PDF_QUOTE_MAX,
    SUGGEST_LINES_MAX,
    SUGGEST_MAX,
    Scope,
    is_scope,
)
from limn.pins.element import element_of
from limn.pins.idem import IDEM_FIELD, is_idem
from limn.pins.location.range_choice import VIAS
from limn.pins.model import Actor, DonePin, KindReq, LineSpan, OpenPin, Pin, Record, ReviewPin, is_kind_req
from limn.pins.pages import PAGE_FIELDS, page_fields_kept
from limn.pins.suggestion import Suggestion, lines_text, reads_as
from limn.pins.thread import PinT, author, rev_after, signature, thread_message, with_entry
from limn.pins.verdict import verdict_of
from limn.platform.values import is_finite_num, is_int

# A line re-placement replaces these fields as a whole; unnamed fields are dropped (a figure pin's el too).
LOC_FIELDS = (
    "file",
    "name",
    "page",
    "lo",
    "hi",
    "raw_lo",
    "raw_hi",
    "kind",
    "via",
    "score",
    "fill",
    "rival",
    "frac",
    "scope",
    "quote",
    "el",
)


# A region without a quote or an el drops the previous one.
REGION_PLACE_FIELDS = ("page", "frac", "quote", "pdf_build", "el")


@dataclass(frozen=True)
class _Object:
    """A JSON object frozen inside a place: its members, keys in the order they came."""

    members: tuple[tuple[str, object], ...]


def _freeze(v: object) -> object:
    """A JSON value as an immutable one that gives back exactly what it was given: an object as an _Object (members
    in order), a list as a tuple, a scalar as it is. Nothing is normalised - not the key order, not an integer, not a
    key the contract does not know - so a place never rewrites an el it carries."""
    if isinstance(v, dict):
        return _Object(tuple((key, _freeze(member)) for key, member in v.items()))
    if isinstance(v, list):
        return tuple(_freeze(member) for member in v)
    return v


def _thaw(v: object) -> object:
    """_freeze's inverse: a new dict for an _Object, a new list for a tuple, a scalar as it is."""
    if isinstance(v, _Object):
        return {key: _thaw(member) for key, member in v.members}
    if isinstance(v, tuple):
        return [_thaw(member) for member in v]
    return v


def _is_placeable_el(v: object) -> bool:
    """An el a place may carry: one the record check accepts (limn.pins.element.is_element_record) whose frac, when it
    has one, is four finite numbers - a place is written as JSON, where NaN and Infinity are not valid and an integer
    too large for a float cannot be read back."""
    el = element_of(v)
    return el is not None and (not isinstance(v, dict) or v.get("frac") is None or el.frac is not None)


def _place_record(items: tuple[tuple[str, object], ...]) -> Record:
    """Rebuild ordered JSON fields from a frozen place: a new list for its fractional coordinates, a new copy of the
    el exactly as it was frozen."""
    return {key: _thawed(key, value) for key, value in items}


def _thawed(key: str, value: object) -> object:
    """A frozen place value back as JSON: a list for frac, the el as it was given."""
    if key == "frac" and isinstance(value, tuple):
        return list(value)
    if key == "el":
        return _thaw(value)
    return value


def _place_items(fields: Record) -> tuple[tuple[str, object], ...]:
    """Freeze a place's fields in their order: frac as a tuple, el as an immutable copy of itself."""
    return tuple((key, _frozen(key, value)) for key, value in fields.items())


def _frozen(key: str, value: object) -> object:
    """A place value frozen for its snapshot: a tuple for frac, an exact immutable copy for el."""
    if key == "frac" and isinstance(value, list):
        return tuple(value)
    if key == "el":
        return _freeze(value)
    return value


@dataclass(frozen=True, init=False)
class LinePlace:
    """A line pin's location with required local fields; the boundary also checks file existence and line count.

    named is the set of fields the request itself sent. An edit keeps the pin's page and frac when the request did
    not name them, and forgets the legacy frac_build only when it re-placed frac. A figure pin's el
    (limn.pins.element) is checked and carried as given. pages says the pin's document has pages: a place on one
    without (the browser draws it from its source) needs no page and may hold none of page, frac and pdf_build
    (PAGE_FIELDS). The record snapshot cannot be changed through the caller's dict or the fields property after
    construction.

    counted_in is the version of the file, by its mtime, that lo, hi, raw_lo and raw_hi were counted in; None when the
    request did not say, and the numbers are then taken as they are. It says how to read the place and is no part of
    it: the record never holds it.
    """

    _items: tuple[tuple[str, object], ...]
    named: frozenset[str]
    file: str
    lo: int
    hi: int
    pages: bool
    counted_in: float | None

    def __init__(
        self, fields: Record, named: frozenset[str], pages: bool = True, *, counted_in: float | None = None
    ) -> None:
        """Keep the field order and reject a place that would fail the service's required field reads (a via outside
        range_choice.VIAS or a scope outside edit.SCOPES included), or a page field on a document without pages."""
        if not isinstance(fields, dict):
            raise ValueError("line place fields must be a record")
        if not fields.keys() <= set(LOC_FIELDS + ("pdf_build",)):
            raise ValueError("line place contains fields outside its location")
        if "frac" in named and "frac" not in fields:
            raise ValueError("a named frac requires replacement coordinates")
        if not isinstance(pages, bool):
            raise ValueError("line place pages must be true or false")
        if counted_in is not None and not is_finite_num(counted_in):
            raise ValueError("line place counted_in must be a finite number")
        if not pages and fields.keys() & set(PAGE_FIELDS):
            raise ValueError("a line place on a document without pages has no page, frac or pdf_build")
        file, name, lo, hi, page = (fields.get(key) for key in ("file", "name", "lo", "hi", "page"))
        if not (
            isinstance(file, str)
            and isabs(file)
            and isinstance(name, str)
            and bool(name)
            and is_int(lo)
            and is_int(hi)
            and 1 <= lo <= hi
            and (not pages or (is_int(page) and page >= 1))
        ):
            raise ValueError("line place requires an absolute file, name, ordered positive lines and page")
        for key in ("raw_lo", "raw_hi"):
            if key in fields and not is_int(fields[key]):
                raise ValueError(f"line place {key} must be an integer")
        if "kind" in fields and (not isinstance(fields["kind"], str) or len(fields["kind"]) > KIND_MAX):
            raise ValueError("line place kind must be a short string")
        if "via" in fields and fields["via"] not in VIAS:
            raise ValueError("line place via must name a location method")
        if "score" in fields and not is_finite_num(fields["score"]):
            raise ValueError("line place score must be a finite number")
        if "fill" in fields and not is_finite_num(fields["fill"]):
            raise ValueError("line place fill must be a finite number")
        if "rival" in fields and not isinstance(fields["rival"], bool):
            raise ValueError("line place rival must be true or false")
        if "frac" in fields:
            frac = fields["frac"]
            if not (isinstance(frac, list) and len(frac) == 4 and all(is_finite_num(x) for x in frac)):
                raise ValueError("line place frac must contain four finite numbers")
        if "scope" in fields and not is_scope(fields["scope"]):
            raise ValueError("line place scope must name a range level")
        if "quote" in fields and (not isinstance(fields["quote"], str) or len(fields["quote"]) > PDF_QUOTE_MAX):
            raise ValueError("line place quote must be a short string")
        if "pdf_build" in fields and (not isinstance(fields["pdf_build"], str) or not fields["pdf_build"]):
            raise ValueError("line place pdf_build must be a nonempty string")
        if "el" in fields and not _is_placeable_el(fields["el"]):
            raise ValueError("line place el must be a figure element")
        object.__setattr__(self, "_items", _place_items(fields))
        object.__setattr__(self, "named", frozenset(named))
        object.__setattr__(self, "file", file)
        object.__setattr__(self, "lo", lo)
        object.__setattr__(self, "hi", hi)
        object.__setattr__(self, "pages", pages)
        object.__setattr__(self, "counted_in", counted_in)

    @property
    def fields(self) -> Record:
        """A fresh stored-shape record, preserving field order without exposing mutable request state."""
        return _place_record(self._items)


@dataclass(frozen=True, init=False)
class RegionPlace:
    """A region pin's locally valid region (a view-only PDF's, or a figure element drawn without code, which carries
    its el); the boundary also checks the document's page count."""

    _items: tuple[tuple[str, object], ...]

    def __init__(self, fields: Record) -> None:
        """Reject missing PDF coordinates and keep an isolated snapshot of the ordered record fields."""
        if not isinstance(fields, dict):
            raise ValueError("region place fields must be a record")
        if not fields.keys() <= {"pdf", "name", "kind", "page", "frac", "quote", "pdf_build", "el"}:
            raise ValueError("region place contains fields outside its location")
        pdf, name, page, frac = (fields.get(key) for key in ("pdf", "name", "page", "frac"))
        if not (
            isinstance(pdf, str)
            and isabs(pdf)
            and isinstance(name, str)
            and bool(name)
            and is_int(page)
            and page >= 1
            and fields.get("kind") == "region"
            and isinstance(frac, list)
            and len(frac) == 4
            and all(is_finite_num(value) for value in frac)
        ):
            raise ValueError("region place requires an absolute PDF, name, page and four finite coordinates")
        x, y, w, h = frac
        eps = 1e-6
        if not (
            0 <= x <= 1
            and 0 <= y <= 1
            and 0 < w <= 1 + eps
            and 0 < h <= 1 + eps
            and x + w <= 1 + eps
            and y + h <= 1 + eps
        ):
            raise ValueError("region place must have positive area inside the page")
        if "quote" in fields and (not isinstance(fields["quote"], str) or len(fields["quote"]) > PDF_QUOTE_MAX):
            raise ValueError("region place quote must be a short string")
        if "pdf_build" in fields and (not isinstance(fields["pdf_build"], str) or not fields["pdf_build"]):
            raise ValueError("region place pdf_build must be a nonempty string")
        if "el" in fields and not _is_placeable_el(fields["el"]):
            raise ValueError("region place el must be a figure element")
        object.__setattr__(self, "_items", _place_items(fields))

    @property
    def fields(self) -> Record:
        """A fresh stored-shape record, preserving field order without exposing mutable request state."""
        return _place_record(self._items)


Place: TypeAlias = LinePlace | RegionPlace


@dataclass(frozen=True)
class UnreadLoc:
    """An edit's `loc` sent for a verdict pin and left unread (limn.pins.editing.input.parse_edit_place): a verdict
    pin keeps its place, so decide_edit refuses the edit (VerdictFixed) whatever the loc says, and reading it first
    would answer with the location's own refusal - or open the file it names - instead. It carries nothing: no place
    is ever made from it."""


@dataclass(frozen=True)
class RemoveSuggestion:
    """An edit's `suggest: null`: the pin's stored suggestion goes (an edit without a suggest key keeps it)."""


# What an edit does to a pin's suggested edit: set or replace it with a Suggestion, or remove it.
SuggestChange: TypeAlias = Suggestion | RemoveSuggestion

# The edit fields that fix a verdict pin's target and that read as absent when sent as null (EditRequest.sent_null).
# The other two such fields keep a null of their own: suggest null removes a suggestion and verdict null is sent.
NULLABLE_TARGETS = frozenset({"loc", "lo", "hi", "scope", "kind", "kind_req"})


@dataclass(frozen=True)
class EditRequest:
    """A validated edit: each field is None when the request did not send it (hints are empty then).

    note is the replacement note ("" for a JSON null); note_append is text to add under the note. place re-places the
    pin - UnreadLoc when the body sent a loc for a verdict pin, which no edit re-places; lo/hi move a line pin's range
    without re-placing it. kind_req and assignee are note-level and may change on a closed pin. suggest sets, replaces
    or removes the pin's suggested edit (docs/adr/0020-suggested-edit-pins.md) and is not note-level. base_rev is the
    rev the editor loaded; only a note_append without a suggest may leave it out. verdict_sent says the body named
    `verdict` at all (any value, null too): no edit sets or changes a verdict. sent_null names the target fields
    (NULLABLE_TARGETS) the body sent as null: their values above are None, as if absent - which they are on a pin
    without a verdict - but a verdict pin refuses them as it refuses a value (moves_verdict).
    """

    base_rev: int | None = None
    note: str | None = None
    note_append: str | None = None
    place: Place | UnreadLoc | None = None
    lo: int | None = None
    hi: int | None = None
    scope: Scope | None = None
    kind: str | None = None
    kind_req: KindReq | None = None
    assignee: str | None = None
    hints: tuple[str, ...] = ()
    suggest: SuggestChange | None = None
    verdict_sent: bool = False
    sent_null: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        """Reject locally invalid edit fields even when a caller bypasses the HTTP parser."""
        if self.suggest is not None and not isinstance(self.suggest, (Suggestion, RemoveSuggestion)):
            raise ValueError("suggest must set or remove a suggested edit")
        if not isinstance(self.verdict_sent, bool):
            raise ValueError("verdict_sent must be a boolean")
        if not isinstance(self.sent_null, frozenset) or not self.sent_null <= NULLABLE_TARGETS:
            raise ValueError("sent_null names target fields")
        values: dict[str, object] = {
            "loc": self.place,
            "lo": self.lo,
            "hi": self.hi,
            "scope": self.scope,
            "kind": self.kind,
            "kind_req": self.kind_req,
        }
        if any(values[name] is not None for name in self.sent_null):
            raise ValueError("a field sent as null carries no value")
        if self.base_rev is not None and not is_int(self.base_rev):
            raise ValueError("base_rev must be an integer")
        if self.note is not None and (not isinstance(self.note, str) or len(self.note) > NOTE_MAX):
            raise ValueError("note must be a short string")
        if self.note_append is not None and (
            not isinstance(self.note_append, str)
            or not self.note_append.strip()
            or len(self.note_append) > NOTE_APPEND_MAX
        ):
            raise ValueError("note_append must be a short nonblank string")
        if self.place is not None and not isinstance(self.place, (LinePlace, RegionPlace, UnreadLoc)):
            raise ValueError("place must be a pin location or an unread loc")
        if any(value is not None and not is_int(value) for value in (self.lo, self.hi)):
            raise ValueError("lo and hi must be integers")
        if self.scope is not None and not is_scope(self.scope):
            raise ValueError("scope must name a range level")
        if self.kind is not None and (not isinstance(self.kind, str) or len(self.kind) > KIND_MAX):
            raise ValueError("kind must be a short string")
        if self.kind_req is not None and not is_kind_req(self.kind_req):
            raise ValueError("kind_req must name a pin kind")
        if self.assignee is not None and (not isinstance(self.assignee, str) or not self.assignee):
            raise ValueError("assignee must be a nonempty string")
        if not isinstance(self.hints, tuple) or not all(isinstance(hint, str) for hint in self.hints):
            raise ValueError("hints must be login strings")

    def reshapes(self) -> bool:
        """Does the edit change where the pin points or what it spans (place - a loc, read or not - lines, scope,
        kind)? A closed pin refuses that, and so does a verdict pin (moves_verdict)."""
        return (
            self.place is not None
            or self.lo is not None
            or self.hi is not None
            or self.scope is not None
            or self.kind is not None
        )

    def moves_verdict(self) -> bool:
        """Does the edit change what a verdict pin fixed when it was made - its verdict, where it points (place, lines,
        scope, kind), what it asks (kind_req) or its suggested edit - or name one of those fields as null (sent_null)?
        A verdict pin refuses that (VerdictFixed); its note, note_append, assignee and @-tag hints remain editable."""
        return (
            self.verdict_sent
            or bool(self.sent_null)
            or self.reshapes()
            or self.kind_req is not None
            or self.suggest is not None
        )

    def sets_lines(self) -> bool:
        """Does the edit move the range by lo/hi alone? Then the new lines must fit the pin's file, which the shell counts."""
        return self.place is None and (self.lo is not None or self.hi is not None)

    def sets_suggestion(self) -> bool:
        """Does the edit set or replace a suggested edit? Then its base is checked against the lines it will replace,
        which the shell reads (SuggestFacts)."""
        return isinstance(self.suggest, Suggestion)


@dataclass(frozen=True)
class ClosedPinReshaped:
    """A closed pin keeps where it points and what it suggests: only its note and note-level fields may change. The
    pin goes into the 409 body."""

    pin: ReviewPin | DonePin


@dataclass(frozen=True)
class VerdictFixed:
    """The edit would change what a verdict pin fixed when it was made - its verdict, its place, range, scope, kind,
    kind_req or suggestion - or would give a pin a verdict (400 verdict_fixed). A person places a new verdict pin, or
    drops this one, instead."""


@dataclass(frozen=True)
class StaleEdit:
    """base_rev is not the pin's rev: an agent closed it or line matching moved it after the editor loaded it."""

    pin: Pin


@dataclass(frozen=True)
class NoteTooLong:
    """Appending would make the note longer than the limit; length is the merged note's."""

    length: int
    limit: int


@dataclass(frozen=True)
class PinOutsideTree:
    """The pin's file cannot be placed inside the manuscript tree, so a new lo/hi cannot be checked; loc re-places it."""


@dataclass(frozen=True)
class RangeOutsideFile:
    """The new lo..hi does not fit in the pin's file, which has `lines` lines."""

    lines: int
    lo: int
    hi: int


@dataclass(frozen=True)
class SuggestUnsupported:
    """Only a line pin of a document that takes suggestions (Doc.takes_suggestions)
    takes a suggested edit: a view-only PDF's or a figure document's pin, and a region pin, do not
    (docs/adr/0020-suggested-edit-pins.md D1, docs/adr/0025-html-document-surface.md D8)."""


@dataclass(frozen=True)
class SuggestRangeTooLong:
    """The lines a suggestion would replace are more than `limit` (SUGGEST_LINES_MAX): the range spans `lines` lines."""

    lines: int
    limit: int


@dataclass(frozen=True)
class SuggestTextTooLong:
    """The suggestion's `field` (base or text) holds `length` characters, more than `limit` (SUGGEST_MAX)."""

    field: Literal["base", "text"]
    length: int
    limit: int


@dataclass(frozen=True)
class SuggestNoop:
    """The suggestion's text is its base: it would change nothing."""


@dataclass(frozen=True)
class SuggestBaseChanged:
    """A new pin's suggestion was written against other text: the lines it would replace read `current` now (as
    limn.pins.suggestion.lines_text reads them, "" when they cannot be read). Nothing is written."""

    current: str


@dataclass(frozen=True)
class SourceChanged:
    """The lines a request points at were counted in a version of the file (LinePlace.counted_in) whose text cannot be
    found in the file now: it was rewritten or removed, or the server no longer has that version to compare with - it
    was restarted, or that version is too many edits back. Saving the numbers as they are would point the pin at other
    text, so nothing is written."""


@dataclass(frozen=True)
class NonStringVerdict:
    """A POST /api/pin body's verdict that is not a string (a JSON null is no verdict at all). It names no word, so it
    is refused as verdict_unknown in its turn (decide_new_verdict), after the checks that come before that one."""


# A new pin's verdict as its body sent it: the string, which decide_new_verdict checks against the document's keys,
# or a value that is not one.
AskedVerdict: TypeAlias = str | NonStringVerdict


@dataclass(frozen=True)
class VerdictByAgent:
    """An agent asked for a verdict pin (403 verdict_human): a verdict is a person's decision, as a confirmation is.
    A token, the headerless loopback agent and a person with the agent role are agents here."""


@dataclass(frozen=True)
class VerdictUnsupported:
    """The pin's document declares no verdict words it can use now (400 verdict_unsupported): no word file, or one
    that cannot be used."""


@dataclass(frozen=True)
class VerdictUnknown:
    """The verdict asked for is not one of the document's words (400 verdict_unknown); choices are the keys it
    declares now, in its word file's order, which the refusal lists."""

    choices: tuple[str, ...]


@dataclass(frozen=True)
class VerdictConflict:
    """A verdict pin asked to be a question, or to carry a suggested edit, too (400 verdict_conflict): a verdict is
    one request to act on its target, and mixing in a question or a replacement text makes it two."""


@dataclass(frozen=True)
class VerdictPageTarget:
    """A figure document's verdict pin names the whole figure of its page (el.path == [el.id]), but the map of the
    build it was made on does not show that element as the root of that page, or cannot be read (400
    verdict_page_target). The request's el is the request's own word; '(쪽 전체)' in pins.md must be true."""


# Why a new pin's verdict is refused, in the order decide_new_verdict checks them.
VerdictRefusal: TypeAlias = VerdictByAgent | VerdictUnsupported | VerdictUnknown | VerdictConflict | VerdictPageTarget


@dataclass(frozen=True)
class EditBaseChanged:
    """An edit's suggestion was written against other text: the lines it would replace - the range after this edit's
    own range change - read `current` now. pin is the pin as it stands (the 409 carries it, as a stale edit's does)."""

    pin: Pin
    current: str


# A suggestion's own refusals, before its base is compared with the file: the pin cannot take one, or it breaks a limit.
SuggestRefusal: TypeAlias = SuggestUnsupported | SuggestRangeTooLong | SuggestTextTooLong | SuggestNoop
# Why POST /api/pin is refused although its body parsed: the text its lines were counted on is gone, or its suggestion
# or its verdict is refused.
AddRefusal: TypeAlias = SourceChanged | SuggestRefusal | SuggestBaseChanged | VerdictRefusal


@dataclass(frozen=True)
class PinReplayed:
    """A new pin's idempotency key (AddRequest.idem) is already held by pin pid - open, closed or in the Trash - so
    nothing was written: no id was allocated, no record, event or pins.md changed. The first request with the key wins
    whatever this one's body says (limn.pins.idem)."""

    pid: int


EditRefusal: TypeAlias = (
    VerdictFixed
    | ClosedPinReshaped
    | StaleEdit
    | NoteTooLong
    | SourceChanged
    | PinOutsideTree
    | RangeOutsideFile
    | SuggestRefusal
    | EditBaseChanged
)


@dataclass(frozen=True)
class SuggestFacts:
    """What the shell read for an edit that sets a suggestion: whether the pin's document takes suggested edits
    (limn.runtime.documents.Doc.takes_suggestions), and the current lines of the file the pin will
    point at after the edit - None when that file is outside the manuscript tree (a region pin's has no file at all)."""

    takes_suggestions: bool
    lines: tuple[str, ...] | None


@dataclass(frozen=True)
class PinEdited:
    """The fact of an accepted edit: who and when, the note as it will read, and the location, range and fields it sets.

    note is None when the edit leaves the note alone (a note_append arrives here merged). lines is the lo/hi an edit
    without place writes; range_changed says whether the pin's lines moved (always for a line re-placement), which is
    when the shell re-reads the file for a new anchor. suggest is the suggestion it sets (its base checked against the
    file) or removes, None when it leaves the stored one as it is. pages says the pin's document has pages: on one
    without, the edit removes every page field the record carries (PAGE_FIELDS), whatever else it changes.
    """

    by: Actor
    at: str
    note: str | None
    place: Place | None
    lines: tuple[int, int] | None
    range_changed: bool
    scope: Scope | None
    kind: str | None
    kind_req: KindReq | None
    assignee: str | None
    suggest: SuggestChange | None = None
    pages: bool = True

    def span(self) -> tuple[int, int] | None:
        """The lines to re-anchor: the pin's new range when it changed, else None."""
        if not self.range_changed:
            return None
        if isinstance(self.place, LinePlace):
            return self.place.lo, self.place.hi
        return self.lines


@dataclass(frozen=True)
class Located:
    """Where a line pin's file is on this machine: its absolute path and its path relative to the manuscript root."""

    path: str
    rel: str


@dataclass(frozen=True)
class Anchoring:
    """A range's anchor captured from the file's current lines, and the file's mtime at that moment (synced_at)."""

    anchor: Record
    synced_at: float


def file_after(record: Record, request: EditRequest) -> Record:
    """The file fields the pin will carry after the edit - what the shell locates on disk before deciding.

    A line re-placement brings its own file; every other edit keeps the stored one. file_rel is never replaced here
    (it is not a location field), so the stored value goes along.
    """
    file = request.place.file if isinstance(request.place, LinePlace) else record.get("file")
    return {"file": file, "file_rel": record.get("file_rel")}


def decide_edit(
    pin: Pin,
    request: EditRequest,
    by: Actor,
    at: str,
    clock: str,
    line_count: int | None,
    note_max: int,
    suggest_facts: SuggestFacts | None = None,
    *,
    pages: bool = True,
    source_changed: SourceChanged | None = None,
) -> PinEdited | EditRefusal:
    """What an edit does to this pin, or why it is refused - checked in this order, before anything changes.

    First the pin as the edit would leave it: if it would be a verdict pin - it carries a verdict now (verdict_of) or
    the edit sends one - the edit may not change what it fixed (EditRequest.moves_verdict; a sent verdict always
    does, and so does a loc, read or not, and a target field sent as null): VerdictFixed. An unread loc (UnreadLoc)
    is sent only for a pin that carried a verdict when the request was read, and a verdict never leaves a pin; were
    this pin to have none, it is not the pin the request was read against: StaleEdit. Then a closed pin refuses a reshaping edit and any suggestion
    change; a base_rev other than the pin's rev is stale; a note_append is merged under the note (or under the note this request replaces it with)
    after a "(추가 HH:MM)" stamp - clock is HH:MM - and refused if the result exceeds note_max. Then source_changed,
    the shell's answer that a re-placement's lines cannot be found in the file now, refuses the edit: a pin somebody
    closed or changed is answered as that first, since the editor must load it again either way. A lo/hi edit needs line_count, the line count
    of the pin's file (None when the file is outside the manuscript tree), and a pin placed on lines (core.place a
    LineSpan): the range must lie in 1..max(line_count, 1). The range counts as changed when it differs from the
    stored one or the pin had lost its place (core.stale). Last, a suggestion the edit sets needs suggest_facts (the
    shell reads them only then; without them this raises, a caller's defect): it is checked on the range the pin will
    span after this edit (check_suggestion), refused when that file is outside the tree, and its base must be what
    those lines read now (EditBaseChanged otherwise). Removing a suggestion is always accepted on an open pin.

    pages says the pin's document has pages; the accepted edit carries it (PinEdited.pages). A line re-placement made
    for the other kind of document (LinePlace.pages differs) is a caller's defect and raises.
    """
    if isinstance(request.place, LinePlace) and request.place.pages != pages:
        raise ValueError("a line re-placement is decided on the document it was placed for")
    verdict_pin_after = verdict_of(pin.record) is not None or request.verdict_sent
    if verdict_pin_after and request.moves_verdict():
        return VerdictFixed()
    place = request.place
    if isinstance(place, UnreadLoc):
        return StaleEdit(pin)
    if (request.reshapes() or request.suggest is not None) and isinstance(pin, (ReviewPin, DonePin)):
        return ClosedPinReshaped(pin)
    if request.base_rev is not None and (pin.core.rev or 0) != request.base_rev:
        return StaleEdit(pin)
    note = request.note
    if request.note_append is not None:
        base = request.note if request.note is not None else pin.core.note or ""
        note = base + ("\n" if base else "") + "(추가 %s) " % clock + request.note_append
        if len(note) > note_max:
            return NoteTooLong(len(note), note_max)
    if source_changed is not None:
        return source_changed
    lines, changed = None, isinstance(place, LinePlace)
    if request.sets_lines():
        span = pin.core.place
        if line_count is None or not isinstance(span, LineSpan):
            return PinOutsideTree()
        lo = request.lo if request.lo is not None else span.lo
        hi = request.hi if request.hi is not None else span.hi
        if not 1 <= lo <= hi <= max(line_count, 1):
            return RangeOutsideFile(line_count, lo, hi)
        changed = (lo, hi) != (span.lo, span.hi) or bool(pin.core.stale)
        lines = (lo, hi)
    if isinstance(request.suggest, Suggestion):
        if suggest_facts is None:
            raise ValueError("an edit that sets a suggestion is decided with the facts the shell read (SuggestFacts)")
        after = _span_after(pin, place, lines)
        refused = check_suggestion(request.suggest, after, suggest_facts.takes_suggestions)
        if refused is not None:
            return refused
        assert after is not None  # check_suggestion refuses a pin without lines
        if suggest_facts.lines is None:
            return PinOutsideTree()
        current = lines_text(suggest_facts.lines, *after)
        if not reads_as(request.suggest, current):
            return EditBaseChanged(pin, current or "")
    return PinEdited(
        by,
        at,
        note,
        place,
        lines,
        changed,
        request.scope,
        request.kind,
        request.kind_req,
        request.assignee,
        request.suggest,
        pages,
    )


def _span_after(pin: Pin, place: Place | None, lines: tuple[int, int] | None) -> tuple[int, int] | None:
    """The lines lo..hi a pin spans once an edit applies: a line re-placement's, the edit's new lo/hi (lines), else the
    pin's own - None for a region pin or a region re-placement, which have no lines."""
    if isinstance(place, LinePlace):
        return place.lo, place.hi
    if isinstance(place, RegionPlace):
        return None
    if lines is not None:
        return lines
    span = pin.core.place
    return (span.lo, span.hi) if isinstance(span, LineSpan) else None


def check_suggestion(
    suggestion: Suggestion, span: tuple[int, int] | None, takes_suggestions: bool
) -> SuggestRefusal | None:
    """A suggestion's own rules on the lines it replaces, span (lo, hi), or None when they hold - in this order: only a
    line pin (span not None) of a document that takes suggestions (takes_suggestions, from Doc.takes_suggestions)
    takes one; the range spans at most SUGGEST_LINES_MAX lines; base, then text, holds at most SUGGEST_MAX
    characters; text differs from base. Whether base is what the lines read now is the caller's next step, since it
    needs the file (docs/adr/0020-suggested-edit-pins.md D1, D2; docs/adr/0025-html-document-surface.md D8)."""
    if not takes_suggestions or span is None:
        return SuggestUnsupported()
    lo, hi = span
    if hi - lo + 1 > SUGGEST_LINES_MAX:
        return SuggestRangeTooLong(hi - lo + 1, SUGGEST_LINES_MAX)
    texts: tuple[tuple[Literal["base", "text"], str], ...] = (("base", suggestion.base), ("text", suggestion.text))
    for field, value in texts:
        if len(value) > SUGGEST_MAX:
            return SuggestTextTooLong(field, len(value), SUGGEST_MAX)
    if suggestion.text == suggestion.base:
        return SuggestNoop()
    return None


def decide_new_suggestion(
    suggestion: Suggestion, place: Place, takes_suggestions: bool, lines: Sequence[str]
) -> Suggestion | AddRefusal:
    """A new pin's suggestion, accepted, or why the pin is refused: check_suggestion on the place's lines (a region
    place has none), then its base must be what those lines of the file read now - lines, the snapshot the shell also
    anchors the pin with (SuggestBaseChanged with what they read otherwise). takes_suggestions says the document takes
    suggested edits (Doc.takes_suggestions)."""
    span = (place.lo, place.hi) if isinstance(place, LinePlace) else None
    refused = check_suggestion(suggestion, span, takes_suggestions)
    if refused is not None:
        return refused
    assert span is not None  # check_suggestion refuses a place without lines
    current = lines_text(lines, *span)
    if not reads_as(suggestion, current):
        return SuggestBaseChanged(current or "")
    return suggestion


def evolve_edit(
    pin: PinT,
    event: PinEdited,
    where: Located | None,
    anchoring: Anchoring | None,
    mentions: Sequence[str] | None,
    assignee_name: str | None,
) -> PinT:
    """Apply an edit; the pin keeps its state. Fields keep their order in the record (new ones go to the end).

    A region re-placement sets page, frac, quote and el (each dropped if not sent) and pdf_build. A line re-placement
    replaces every location field, el included (a figure pin's element that the new place does not name is dropped),
    keeping page and frac the request did not name; kind defaults to the request's kind or "lines", scope comes from
    the request when the place has none. A lo/hi edit writes the range and, if it moved, forgets via/score/fill/rival (the range
    is no longer a matching result); it, and every edit without a place, leaves a stored el as it is, byte for byte.
    scope and kind are set directly when nothing is re-placed. Then the facts the shell read: where the file is now
    (file, file_rel), and - given only when the range changed and the file is located - the new anchor and synced_at,
    which also clear stale/sync. Last come the note, kind_req, the note's @-tags (mentions, None when the note is
    untouched), a changed assignee with an ev=assign thread entry naming them (assignee_name is the person's display
    name), the suggestion the edit sets (`suggest`, replacing a stored one in its place) or removes, edited_at/by, and
    rev. No re-placement touches `suggest`: a range edit without one keeps the stored suggestion, byte for byte.

    On a document without pages (event.pages false) a line pin keeps no page field: every edit - a re-placement or
    not - removes page, frac, pdf_build and frac_build (PAGE_FIELDS) last, the unnamed page and frac a re-placement
    kept included (docs/adr/0025-html-document-surface.md D2). A region pin keeps its region.
    """
    record = dict(pin.record)
    place = event.place
    if isinstance(place, RegionPlace):
        fields = place.fields
        for key in REGION_PLACE_FIELDS:
            if key in fields:
                record[key] = fields[key]
            elif key in ("quote", "el"):
                record.pop(key, None)
    elif isinstance(place, LinePlace):
        fields = place.fields
        keep = {key: record[key] for key in ("page", "frac") if key not in place.named and key in record}
        for key in LOC_FIELDS:
            record.pop(key, None)
        record.update(fields)
        record.update(keep)
        if "kind" not in fields:
            record["kind"] = event.kind if event.kind is not None else "lines"
        if event.scope is not None and "scope" not in fields:
            record["scope"] = event.scope
        if "frac" in place.named:  # build identity changes only when frac was re-placed
            record.pop("frac_build", None)  # legacy field name, superseded by pdf_build
    elif event.lines is not None:
        record["lo"], record["hi"] = event.lines
        if event.range_changed:
            record.pop("via", None)
            record.pop("score", None)
            record.pop("fill", None)
            record.pop("rival", None)
    if place is None:
        if event.scope is not None:
            record["scope"] = event.scope
        if event.kind is not None:
            record["kind"] = event.kind
    record = page_fields_kept(record, event.pages)
    if where is not None:
        record["file"], record["file_rel"] = where.path, where.rel
    if anchoring is not None:
        record["anchor"] = anchoring.anchor
        record["synced_at"] = anchoring.synced_at
        record.pop("stale", None)
        record.pop("sync", None)
    if event.note is not None:
        record["note"] = event.note
    if event.kind_req is not None:
        record["kind_req"] = event.kind_req
    if mentions is not None:
        _set_mentions(record, mentions)
    if event.assignee is not None and pin.core.assignee != event.assignee:
        record["assignee"] = event.assignee
        text = assignment_text(event.assignee, assignee_name)
        record["thread"] = with_entry(
            pin.core.thread, thread_message(pin.core.thread, author(event.by), event.at, text, ev="assign")
        )
    if isinstance(event.suggest, Suggestion):
        record["suggest"] = event.suggest.to_record()
    elif isinstance(event.suggest, RemoveSuggestion):
        record.pop("suggest", None)
    record["edited_at"] = event.at
    record["edited_by"] = signature(event.by)
    record["rev"] = rev_after(pin.core.rev)
    return type(pin).from_record(record)


def assignment_text(assignee: str, name: str | None) -> str:
    """The ev=assign thread entry's text: "담당: 에이전트", or "담당: @<name>" for a person (their login without a name)."""
    return "담당: " + ("에이전트" if assignee == ASSIGNEE_AGENT else "@" + (name or assignee))


@dataclass(frozen=True)
class AddRequest:
    """A validated new pin: where it is, its note, and the optional kind_req, assignee, @-tag hints, suggested edit and
    verdict.

    suggest has its shape checked only; whether this pin may carry it, and whether its base is what the lines read,
    is decided against the document and the file (decide_new_suggestion) before the pin is written. verdict is the
    one the body asked for, as sent: who may make a verdict pin and whether the document declares that word are
    decided inside the store transaction (decide_new_verdict). idem is the request's idempotency key
    (limn.pins.idem), None when it sent none: a pin already holding it is answered instead of a new one (PinReplayed)."""

    place: Place
    note: str
    kind_req: KindReq | None = None
    assignee: str | None = None
    hints: tuple[str, ...] = ()
    suggest: Suggestion | None = None
    verdict: AskedVerdict | None = None
    idem: str | None = None

    def __post_init__(self) -> None:
        """Keep an internally constructed add's place and local fields in the same shapes as parsed input."""
        if self.idem is not None and not is_idem(self.idem):
            raise ValueError("idem must be an idempotency key")
        if self.suggest is not None and not isinstance(self.suggest, Suggestion):
            raise ValueError("suggest must be a suggested edit")
        if self.verdict is not None and not isinstance(self.verdict, (str, NonStringVerdict)):
            raise ValueError("verdict must be the string sent or NonStringVerdict")
        if not isinstance(self.place, (LinePlace, RegionPlace)):
            raise ValueError("place must be a pin location")
        if not isinstance(self.note, str) or len(self.note) > NOTE_MAX:
            raise ValueError("note must be a short string")
        if self.kind_req is not None and not is_kind_req(self.kind_req):
            raise ValueError("kind_req must name a pin kind")
        if self.assignee is not None and (not isinstance(self.assignee, str) or not self.assignee):
            raise ValueError("assignee must be a nonempty string")
        if not isinstance(self.hints, tuple) or not all(isinstance(hint, str) for hint in self.hints):
            raise ValueError("hints must be login strings")


@dataclass(frozen=True)
class VerdictFacts:
    """What the shell read for a new pin that asks for a verdict, just before its store transaction takes the pin lock:
    whether the request's principal may make one (limn.security.access.Principal.authors_verdicts), the keys the pin's
    document declares then (limn.pins.needs.VerdictKeys - () without a usable word file), and whether its page target
    holds: False only when the pin names a figure document page's whole figure (el.path == [el.id]) that the map of
    the pin's build does not confirm as that page's root (limn.pins.needs.BuildAnswers.page_root). Every other pin's
    target holds."""

    author: bool
    keys: tuple[str, ...]
    page_target_holds: bool = True


def decide_new_verdict(asked: AskedVerdict, request: AddRequest, facts: VerdictFacts) -> str | VerdictRefusal:
    """The verdict a new pin stores - the key asked for, as the word file declares it - or why the pin is refused,
    checked in this order: an agent may not make one (VerdictByAgent); the document must declare words
    (VerdictUnsupported); the verdict must be a string that is one of them (VerdictUnknown, with the keys); the pin
    may not be a question or carry a suggested edit (VerdictConflict); and a whole figure it names must be its page's
    root on its build's map (VerdictPageTarget). A request with a suggestion therefore always gets a refusal here, so
    its suggestion is never decided or written."""
    if not facts.author:
        return VerdictByAgent()
    if not facts.keys:
        return VerdictUnsupported()
    if not isinstance(asked, str) or asked not in facts.keys:
        return VerdictUnknown(facts.keys)
    if request.kind_req == "question" or request.suggest is not None:
        return VerdictConflict()
    if not facts.page_target_holds:
        return VerdictPageTarget()
    return asked


def new_line_pin(
    place: LinePlace,
    request: AddRequest,
    pid: int,
    at: str,
    author_record: Record,
    mentions: Sequence[str],
    anchoring: Anchoring,
    pdf_build: str,
    doc: str,
    where: Located | None,
    verdict: str | None = None,
) -> OpenPin:
    """A new line pin's record, fields in the order the store has always written them.

    The location comes first (kind defaults to "lines"), then note, at, id (pid, allocated by the shell), author (the
    request's actor as given), kind_req, the note's @-tags, assignee, the anchor and synced_at the shell captured,
    pdf_build (the one the viewer sent, else the current build; none on a place without pages, LinePlace.pages), doc,
    rev 0, where the file is now (ADR-0006), the
    request's suggestion when it has one - the shell has accepted it (decide_new_suggestion) by then - then the
    verdict decide_new_verdict accepted, when there is one (never with a suggestion), and last the request's
    idempotency key, when it sent one (_set_idem).
    """
    record = dict(place.fields)
    record.setdefault("kind", "lines")
    record.update(note=request.note, at=at, id=pid, author=dict(author_record))
    if request.kind_req:
        record["kind_req"] = request.kind_req
    _set_mentions(record, mentions)
    if request.assignee is not None:
        record["assignee"] = request.assignee
    record["anchor"] = anchoring.anchor
    record["synced_at"] = anchoring.synced_at
    if place.pages:
        record.setdefault("pdf_build", pdf_build)
    record["doc"] = doc
    record["rev"] = 0
    if where is not None:
        record["file"], record["file_rel"] = where.path, where.rel
    if request.suggest is not None:
        record["suggest"] = request.suggest.to_record()
    if verdict is not None:
        record["verdict"] = verdict
    _set_idem(record, request)
    return OpenPin.from_record(record)


def new_region_pin(
    place: RegionPlace,
    request: AddRequest,
    pid: int,
    at: str,
    author_record: Record,
    mentions: Sequence[str],
    pdf_build: str,
    doc: str,
    verdict: str | None = None,
) -> OpenPin:
    """A new view-only PDF pin's record: the region, note, at, id, author, kind_req, pdf_build, doc, rev 0, then the
    note's @-tags and the assignee - the order this kind of pin has always been written in - then the verdict
    decide_new_verdict accepted, when there is one, and last the request's idempotency key (_set_idem). No lines, no anchor, and no suggestion: a request carrying one is
    a caller's defect (decide_new_suggestion refuses it first) and raises."""
    if request.suggest is not None:
        raise ValueError("a region pin takes no suggested edit")
    record = dict(place.fields)
    record.update(note=request.note, at=at, id=pid, author=dict(author_record))
    if request.kind_req:
        record["kind_req"] = request.kind_req
    record.setdefault("pdf_build", pdf_build)
    record["doc"] = doc
    record["rev"] = 0
    _set_mentions(record, mentions)
    if request.assignee is not None:
        record["assignee"] = request.assignee
    if verdict is not None:
        record["verdict"] = verdict
    _set_idem(record, request)
    return OpenPin.from_record(record)


def _set_idem(record: dict[str, object], request: AddRequest) -> None:
    """Store the request's idempotency key last, when it sent one; a request without one writes the record it always
    has, byte for byte."""
    if request.idem is not None:
        record[IDEM_FIELD] = request.idem


def _set_mentions(record: dict[str, object], mentions: Sequence[str]) -> None:
    """Store the note's resolved @-tags as mentions, or drop the field when there are none."""
    if mentions:
        record["mentions"] = list(mentions)
    else:
        record.pop("mentions", None)
