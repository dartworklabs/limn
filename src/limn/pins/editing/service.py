"""Adding a pin and editing one in place (docs/handbook/api.md §핀 만들기와 상태 바꾸기, §핀 수정).

The handler parses the body (limn.pins.editing.input); these shells read what only
the disk and the clock know under the pin lock, and leave the rules and the record to limn.pins.editing.rules. Each returns an
outcome value that the HTTP layer answers (limn.pins.editing.http).
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import TypeVar

from limn.pins.context import Event, PinContext, load_pin, typed_actor
from limn.pins.editing.moved_rules import AddOutcome, EditOutcome, MovedPin, moved_place
from limn.pins.editing.rules import (
    AddRefusal,
    AddRequest,
    Anchoring,
    AskedVerdict,
    EditRequest,
    LinePlace,
    Located,
    PinEdited,
    PinReplayed,
    RegionPlace,
    SourceChanged,
    SuggestFacts,
    UnreadLoc,
    VerdictFacts,
    decide_edit,
    decide_new_suggestion,
    decide_new_verdict,
    evolve_edit,
    file_after,
    new_line_pin,
    new_region_pin,
)
from limn.pins.editing.values import ASSIGNEE_AGENT, NOTE_MAX
from limn.pins.idem import keyed_pin
from limn.pins.location.line_anchors import anchor_of, comment_marker
from limn.pins.location.lookup import PinLocation, followed_from
from limn.pins.model import DonePin, LineSpan, OpenPin, Pin, PinNotFound, Record, Region, ReviewPin
from limn.pins.retention import unexpired
from limn.pins.store import pin_index
from limn.pins.suggestion import Suggestion
from limn.pins.verdict import verdict_of, whole_figure
from limn.platform.files import tex_lines
from limn.platform.values import is_int
from limn.runtime.documents import Doc, doc_by_key, document_authority_target
from limn.security.access import PostAuthority, require_authority

_SavedPin = TypeVar("_SavedPin", bound=Pin)


def located(loc: PinLocation | None) -> Located | None:
    """A pin location found on disk (PinContext.locate) as the value limn.pins.editing.rules records: absolute path and rel."""
    return None if loc is None else Located(str(loc.path), loc.rel)


def _on_lines_now(
    ctx: PinContext, place: LinePlace, location: PinLocation | None, lines: Sequence[str], mtime: float
) -> LinePlace | SourceChanged:
    """place on the lines of its file as just read (lines, at mtime): as sent when it does not say which version its
    numbers were counted in, or names this very one; else where the text they named is now
    (limn.pins.editing.moved_rules.moved_place). SourceChanged when that text is gone, the version is not among the
    run's copies (ctx.counted: never answered by this run, too many edits back, over the size it keeps), or the file is
    no longer in the tree.

    Two writes in one clock tick share an mtime, and the stamp then does not say which of the two texts was counted. The
    lines just read are put among the copies to find that out: a version they give up is SourceChanged too."""
    if place.counted_in is None:
        return place
    if location is None:
        return SourceChanged()
    path = str(location.source)
    if place.counted_in == mtime:
        ctx.counted.put(path, mtime, lines)
        ambiguous = ctx.counted.given_up(path, mtime)
        return SourceChanged() if ambiguous or place.hi > max(len(lines), 1) else place
    counted = ctx.counted.get(path, place.counted_in)
    return SourceChanged() if counted is None else moved_place(place, followed_from(counted, lines))


def _saved(pin: _SavedPin, place: LinePlace, mtime: float) -> _SavedPin | MovedPin:
    """pin as a save answers it: with the lines it was written on when its place was counted in another version of the
    file than the one read at mtime (MovedPin), alone otherwise. place is the place it was written with."""
    if place.counted_in is None or place.counted_in == mtime:
        return pin
    return MovedPin(pin, LineSpan(place.file, place.lo, place.hi))


@dataclass(frozen=True)
class _ReadPlace:
    """The place of a new pin on the lines its file has now, and the one read of that file: where it is, its lines and
    its mtime. A region is read from no file: location is None and there are no lines."""

    place: LinePlace | RegionPlace
    location: PinLocation | None = None
    lines: Sequence[str] = ()
    mtime: float = 0.0


def _read_place(ctx: PinContext, place: LinePlace | RegionPlace) -> _ReadPlace | SourceChanged:
    """Read the file a new pin's place names and put the place on its lines (_on_lines_now). A failed checked read
    propagates."""
    match place:
        case RegionPlace():
            return _ReadPlace(place)
        case LinePlace():
            location = ctx.locate({"file": place.file})
            lines, mtime = ([], 0.0) if location is None else location.source.snapshot_checked()
            match _on_lines_now(ctx, place, location, lines, mtime):
                case SourceChanged() as refusal:
                    return refusal
                case LinePlace() as now:
                    return _ReadPlace(now, location, lines, mtime)


@dataclass(frozen=True)
class _Settled:
    """What the transaction settles of a new pin before its record is made: its id, the time, whom its note tags, the
    build on screen it is recorded with and the verdict it was accepted with, None without one."""

    pid: int
    at: str
    mentions: Sequence[str]
    on_screen: str
    verdict: str | None


def _new_pin(
    ctx: PinContext, D: Doc, request: AddRequest, read: _ReadPlace, actor: PostAuthority, new: _Settled
) -> tuple[OpenPin, OpenPin | MovedPin]:
    """The record of a new pin at the place read, and the pin as the save answers it. A line pin gets its anchor from
    the lines read, and where its file is now is looked up again."""
    place = read.place
    match place:
        case LinePlace():
            line_pin = new_line_pin(
                place,
                request,
                new.pid,
                new.at,
                actor,
                new.mentions,
                Anchoring(anchor_of(read.lines, place.lo, place.hi, comment_marker(place.file)), read.mtime),
                new.on_screen,
                D.key,
                located(ctx.locate({"file": place.file})),
                new.verdict,
            )
            return line_pin, _saved(line_pin, place, read.mtime)
        case RegionPlace():
            region_pin = new_region_pin(
                place, request, new.pid, new.at, actor, new.mentions, new.on_screen, D.key, new.verdict
            )
            return region_pin, region_pin


def _assigned_person(assignee: str | None) -> str | None:
    """The login a pin is handed to when that is a person, None for an agent's pin and for one handed to nobody."""
    return None if assignee == ASSIGNEE_AGENT else assignee


def add_pin(ctx: PinContext, D: Doc, request: AddRequest, actor: PostAuthority) -> AddOutcome:
    """Saves a new pin in document D from a parsed POST /api/pin body (limn.pins.editing.input.parse_add) -> the new open pin. A
    LaTeX document gets a line pin with its anchor (which skips the comment lines of the file's kind,
    comment_marker), the author and - since 0.3.2 (ADR-0006) - file_rel next to the absolute file; a view-only
    document gets a region pin, and so does a figure document for a region pick (a drag that found no lines). Queues
    mention/assigned notices and emits them after the write.

    A line place that says which version of the file it was counted in (LinePlace.counted_in) is put on the lines read
    here first (_on_lines_now), and everything below - the suggestion's base, the anchor, the record - is of those
    lines. When its text cannot be found, the answer is SourceChanged and nothing is written: no id, no transaction,
    not even a re-sync - unless the request's idempotency key is already held, which is answered as below. A pin put on
    lines other than the version it was counted in is answered with them (MovedPin).

    A request with a suggested edit is decided next (limn.pins.editing.rules.decide_new_suggestion): only a line pin
    of a document that takes suggestions (D.takes_suggestions) takes one, within its limits, and
    its base must be what the pin's lines read in the same snapshot the anchor is taken from. A refusal is returned and nothing is written - no id is
    allocated and no transaction runs.

    A request with a verdict is decided inside the transaction, before an id is allocated
    (limn.pins.editing.rules.decide_new_verdict), against facts read just before the pin lock is taken (_read_verdict):
    the keys D declares then (ctx.verdict_keys), whether the principal may make one (Principal.authors_verdicts) and -
    for a figure document's pin that names its page's whole figure (el.path == [el.id]) - whether the map of the pin's
    build (the pdf_build it sent, else the build on screen, read once and recorded, so the pin records the build that
    was checked) has that element as the root of the pin's page (ctx.builds.page_root). Reading them outside the lock
    keeps a word file or map copy that stalls from holding up every other pin operation. Its suggestion, if it sent
    one, is never decided - the verdict decision refuses every such request - so the verdict's refusals come in their
    own order. A refusal writes nothing of its own (a re-sync of the stored pins may still be written, as for any
    transaction). A failed checked manuscript read propagates before any anchor or pin is saved.

    A request with an idempotency key (request.idem, limn.pins.idem) first looks, under the pin lock it then keeps
    through the transaction that would create the pin, for a pin of this instance that already holds the key - a live
    pin of any state or document, as stored, or a Trash entry still restorable. If one does, the result is PinReplayed
    with its id and no transaction runs: nothing is decided or written - no id, record, re-sync, notice, pins.md or
    pins_rev change - whatever its body says. Otherwise its suggestion is decided inside the transaction, against the
    snapshot of lines read before the lock; a refusal there writes nothing of its own (a re-sync may still be written,
    as for a verdict's refusal). A request without a key takes exactly the path it always has."""
    require_authority(actor, ctx.authority_scope, "add", document_authority_target(D))
    # Manuscript text is read before taking the pin lock, as it was for line pins before this shared transaction.
    match _read_place(ctx, request.place):
        case SourceChanged() as refusal:
            return _held_or(ctx, request.idem, refusal)
        case _ReadPlace() as read:
            request = replace(request, place=read.place)
    suggests = request.suggest is not None and request.verdict is None
    if suggests and request.idem is None:
        refused = _suggestion_refused(request, D, read.lines)
        if refused is not None:
            return refused
    author = actor.principal.authors_verdicts()
    # A verdict's facts are read before taking the pin lock, so a word file or map copy that stalls holds up only
    # this request.
    reads = None if request.verdict is None else _read_verdict(ctx, D, read.place, request.verdict, author)
    evs: list[Event | None] = []

    def fn(pins: list[Pin]) -> tuple[AddOutcome, bool]:
        """Decide a keyed request's suggestion and the verdict, if one was asked for, then allocate one id, build
        either location kind, and queue notices in the same transaction.
        The build on screen is read once: a pin without pdf_build records the build its whole figure was checked on
        (read with that check, before the lock), not one published in between."""
        if request.idem is not None and suggests:
            refused = _suggestion_refused(request, D, read.lines)
            if refused is not None:
                return refused, False
        # The viewer echoes pdf_build from pick; an agent request without it uses the current build.
        checked_on = None if reads is None else reads.on_screen
        on_screen = ctx.builds.heading(D).build if checked_on is None else checked_on
        verdict = None
        if reads is not None:
            judged = decide_new_verdict(reads.asked, request, reads.facts)
            if not isinstance(judged, str):
                return judged, False
            verdict = judged
        at = ctx.now()
        pid = ctx.store.next_id(pins)
        tags = ctx.note_tags(request.note, "", pins, request.hints, actor, pid)
        pin, answer = _new_pin(ctx, D, request, read, actor, _Settled(pid, at, tags.mentions, on_screen, verdict))
        pins.append(pin)
        if read.location is not None:
            ctx.synced.put(str(read.location.path), read.mtime, read.lines)
        evs.append(ctx.make_event("mention", pin, actor, tags.notify, text=request.note))
        if (person := _assigned_person(request.assignee)) is not None:
            evs.append(ctx.make_event("assigned", pin, actor, [person], text=request.note))
        return answer, True

    with ctx.store.lock:  # re-entrant: the key lookup and the transaction that creates the pin hold it together
        if request.idem is not None:
            held = _key_holder(ctx, request.idem)
            if held is not None:
                return PinReplayed(held)
        out = ctx.store.transact(fn)[1]
        ctx.emit_events(evs)
    return out


def _held_or(ctx: PinContext, key: str | None, refusal: SourceChanged) -> PinReplayed | SourceChanged:
    """refusal, unless the request's idempotency key is already held: a repeat of a save that landed is answered with
    its pin whatever happened to the manuscript since. Reads the stored pins under the pin lock; writes nothing."""
    if key is None:
        return refusal
    with ctx.store.lock:
        held = _key_holder(ctx, key)
    return refusal if held is None else PinReplayed(held)


def _suggestion_refused(request: AddRequest, D: Doc, lines: Sequence[str]) -> AddRefusal | None:
    """Why the request's suggestion keeps the pin from being written (decide_new_suggestion against the lines read
    before the lock), or None when it is accepted."""
    assert request.suggest is not None
    decided = decide_new_suggestion(request.suggest, request.place, D.takes_suggestions, lines)
    return None if isinstance(decided, Suggestion) else decided


def _key_holder(ctx: PinContext, key: str) -> int | None:
    """The id of the pin that already holds idempotency key `key`: among the live pins as stored, then the Trash
    entries still restorable now (an expired entry, like a purged one, holds no key). Called under the pin lock every
    pin and Trash write also holds, so no create, drop, restore or purge lands between this lookup and the create. Only
    the stored lines that may hold the key are parsed (PinReader.read_holding)."""
    pins, trash = ctx.store.read_holding(key)
    return keyed_pin(key, pins, unexpired(trash, ctx.trash_days, ctx.epoch()))


@dataclass(frozen=True)
class _VerdictReads:
    """What a new pin that asks for a verdict reads before the pin lock (_read_verdict): the verdict asked for, the
    facts decide_new_verdict checks it against inside the transaction, and the build on screen when the root check
    read it - for a whole-figure pin that sent no pdf_build, so the pin records the build its figure was checked on.
    on_screen is None when the check read no build on screen; the transaction then reads it itself."""

    asked: AskedVerdict
    facts: VerdictFacts
    on_screen: str | None


def _read_verdict(
    ctx: PinContext, D: Doc, place: LinePlace | RegionPlace, asked: AskedVerdict, author: bool
) -> _VerdictReads:
    """Read, before the pin lock is taken, what deciding a new pin's verdict needs
    (limn.pins.editing.rules.VerdictFacts): the keys D declares now (ctx.verdict_keys - the document owner's bounded
    read and parse of its word file) and whether the pin's page target holds. That is False only for a figure
    document's pin whose el names its page's whole figure (limn.pins.verdict.whole_figure) when the map of the pin's
    build - the pdf_build the request sent, else the build on screen, read here once - does not have that element as
    the root of the pin's page; only then is the build owner asked (ctx.builds.page_root, a stat of the map copy and
    its parse on a cache miss). Both facts are those of a moment just before the lock, not inside it. A build's map
    copy is written once, when the build is imported, so the root answer for the build the pin records is the same
    inside the lock; a word file changed in between is read by the next request. Reads no file itself."""
    keys = ctx.verdict_keys(D)
    fields = place.fields
    figure = whole_figure(fields) if D.has_element_map else None
    if figure is None:
        return _VerdictReads(asked, VerdictFacts(author, keys), None)
    sent, page = fields.get("pdf_build"), fields.get("page")
    if not is_int(page):
        raise AssertionError("a place on a figure document has its page")
    if isinstance(sent, str) and sent:
        holds = ctx.builds.page_root(D, sent, page, figure)
        return _VerdictReads(asked, VerdictFacts(author, keys, holds), None)
    on_screen = ctx.builds.heading(D).build
    holds = ctx.builds.page_root(D, on_screen, page, figure)
    return _VerdictReads(asked, VerdictFacts(author, keys, holds), on_screen)


def edit_pin(
    ctx: PinContext,
    pid: int,
    request: EditRequest,
    actor: PostAuthority,
    region: bool = False,
    suggestions: bool = False,
    *,
    pages: bool = True,
) -> EditOutcome:
    """Edits pin pid's note, range, location and note-level fields in place; id/at/done never change.

    request is the parsed body with its loc already placed against the pin's own document (limn.pins.editing.input.parse_edit
    and parse_edit_place, with the EditTarget from EditScope - a verdict pin's loc is left unread); region says the
    pin is a region pin - a view-only document's, or a figure document's region pick - whose file is never located. The 'HH:MM' an appended note
    is stamped with is read before the lock. Under the pin lock the shell reads where the pin's file will be and - for a
    lo/hi edit - its line count, and limn.pins.editing.rules.decide_edit() refuses or accepts: a closed pin cannot be
    reshaped, a stale base_rev is a conflict (so a pin the agent closed, or one line matching moved, is never silently
    overwritten with stale lo/hi), a merged note_append must fit NOTE_MAX, lo/hi must fit the file. Refusals write
    nothing of their own. An accepted edit gets a new anchor when its range changed (which skips the comment lines of
    the file's kind, comment_marker), the note's @-tags, edited_at/by and rev (evolve_edit); mention/assigned notices
    are emitted after the write. An edit that sets a suggested edit also has the pin's file read under the lock - the
    file the pin will point at - so its base is compared with the lines it replaces after this edit; suggestions says
    the pin's document takes suggested edits (Doc.takes_suggestions), the only ones whose line
    pins take a suggestion. pages
    says the pin's document has pages (not Doc.renders_in_browser): on one without, the edit removes every page field
    the record carries (limn.pins.editing.rules.evolve_edit).

    A re-placement that says which version of the file its lines were counted in is put on the lines the file has under
    the lock (_edit_on_lines_now), and that one read serves the suggestion's base and the anchor too. The rules answer
    a closed or changed pin first and then SourceChanged, when its text cannot be found; a pin put on lines other than
    the version they were counted in is answered with them (MovedPin). A failed checked anchor read propagates before
    saving the edit."""
    require_authority(actor, ctx.authority_scope, "edit", pid)
    clock = ctx.hm() if request.note_append is not None else ""
    evs: list[Event | None] = []

    def fn(pins: list[Pin]) -> tuple[EditOutcome, bool]:
        """The transact() step: decide the edit on pin pid and, if accepted, put the edited pin in its place and queue
        its notices."""
        found = load_pin(pins, pid)
        if isinstance(found, PinNotFound):
            return found, False
        i, pin = found
        # ADR-0006: an edit records where the file is now
        read = _read_for_edit(ctx, request, None if region else ctx.locate(file_after(pin.record, request)))
        event = decide_edit(
            pin,
            read.asked,
            typed_actor(actor),
            ctx.now(),
            clock,
            read.line_count(),
            NOTE_MAX,
            read.suggest_facts(suggestions),
            pages=pages,
            source_changed=read.changed,
        )
        if not isinstance(event, PinEdited):
            return event, False
        anchoring = _anchored(ctx, event, read)
        tags = (
            None
            if event.note is None
            else ctx.note_tags(event.note, pin.core.note or "", pins, request.hints, actor, pid)
        )
        person = None if pin.core.assignee == request.assignee else _assigned_person(request.assignee)
        edited = _with_edit(
            pin,
            event,
            located(read.where),
            anchoring,
            None if tags is None else tags.mentions,
            None if person is None else ctx.person_name(person, pins),
        )
        pins[i] = edited
        if tags is not None:
            evs.append(ctx.make_event("mention", edited, actor, tags.notify, text=edited.core.note))
        if person is not None:
            evs.append(ctx.make_event("assigned", edited, actor, [person], text=edited.core.note))
        if read.counted is None:
            return edited, True
        return _saved(edited, read.counted.place, read.counted.mtime), True

    with ctx.store.lock:
        out = ctx.store.transact(fn)[1]
        ctx.emit_events(evs)
    return out


@dataclass(frozen=True)
class _CountedRead:
    """The one read of a file that an edit re-placing a pin on counted lines (LinePlace.counted_in) is made against:
    the lines and mtime of the file then, and the place the edit asks for on those lines."""

    lines: Sequence[str]
    mtime: float
    place: LinePlace


def _edit_on_lines_now(
    ctx: PinContext, request: EditRequest, where: PinLocation | None
) -> tuple[EditRequest, _CountedRead | None, SourceChanged | None]:
    """request with its re-placement on the lines the file has now, the read that says so, and SourceChanged when
    the re-placement's text cannot be found. (request, None, None), without a read, for an edit whose place does not
    say which version it was counted in, or that has no line place. Called under the pin lock."""
    place = request.place
    match place:
        case LinePlace():
            if place.counted_in is None:
                return request, None, None
            lines, mtime = where.source.snapshot_checked() if where is not None else ([], 0.0)
            match _on_lines_now(ctx, place, where, lines, mtime):
                case SourceChanged() as refusal:
                    return request, None, refusal
                case LinePlace() as now:
                    return replace(request, place=now), _CountedRead(lines, mtime, now), None
        case RegionPlace() | UnreadLoc() | None:
            return request, None, None


@dataclass(frozen=True)
class _EditRead:
    """What one edit is decided and written on, read under the pin lock: the request with its re-placement on the lines
    of now (asked), where the pin's file will be, the read its counted lines were found in, SourceChanged when they
    could not be, and the file's lines when the decision needs them (None: not read, or no file)."""

    asked: EditRequest
    where: PinLocation | None
    counted: _CountedRead | None
    changed: SourceChanged | None
    lines: Sequence[str] | None

    def line_count(self) -> int | None:
        """How many lines the file has, for an edit that sets lo or hi."""
        return len(self.lines) if self.lines is not None and self.asked.sets_lines() else None

    def suggest_facts(self, taken: bool) -> SuggestFacts | None:
        """What an edit that sets a suggested edit is judged by; taken: the pin's document takes such edits."""
        if not self.asked.sets_suggestion():
            return None
        return SuggestFacts(taken, None if self.lines is None else tuple(self.lines))


def _read_for_edit(ctx: PinContext, request: EditRequest, where: PinLocation | None) -> _EditRead:
    """Read the file at where as far as the edit needs it: once, for its counted lines or else for the line count and
    the suggestion's base."""
    asked, counted, changed = _edit_on_lines_now(ctx, request, where)
    if counted is not None:
        return _EditRead(asked, where, counted, changed, counted.lines)
    reads = where is not None and (asked.sets_lines() or asked.sets_suggestion())
    return _EditRead(asked, where, None, changed, tex_lines(where.source) if where is not None and reads else None)


def _anchored(ctx: PinContext, event: PinEdited, read: _EditRead) -> Anchoring | None:
    """The new anchor of an accepted edit that changed the pin's lines, kept with the version it was taken on for the
    next re-sync; None for another edit and for a pin without a file. A failed checked read propagates."""
    span, where = event.span(), read.where
    if span is None or where is None:
        return None
    lines, mtime = where.source.snapshot_checked() if read.counted is None else (read.counted.lines, read.counted.mtime)
    anchoring = Anchoring(anchor_of(lines, *span, comment_marker(str(where.path))), mtime)
    ctx.synced.put(str(where.path), mtime, lines)
    return anchoring


def _with_edit(
    pin: Pin,
    event: PinEdited,
    where: Located | None,
    anchoring: Anchoring | None,
    mentions: Sequence[str] | None,
    assignee_name: str | None,
) -> Pin:
    """evolve_edit() on a pin of any state: an edit keeps the state, so each state goes in as its own type."""
    match pin:
        case OpenPin():
            return evolve_edit(pin, event, where, anchoring, mentions, assignee_name)
        case ReviewPin():
            return evolve_edit(pin, event, where, anchoring, mentions, assignee_name)
        case DonePin():
            return evolve_edit(pin, event, where, anchoring, mentions, assignee_name)


@dataclass(frozen=True)
class EditTarget:
    """What an edit's location is parsed against, read before the pin lock (EditScope): whether the pin is a region
    pin (a view-only document's, or a figure document's region pick - it has no lines), whether it carries a verdict
    (limn.pins.verdict.verdict_of - then no loc is read, limn.pins.editing.input.parse_edit_place), the document whose
    facts its loc is parsed against and whose capability decides a suggestion - the one it belongs to, or the first
    document for a pin whose document this run does not serve - and pages, whether the pin has pages. pages comes from
    the pin's own record by the rule every write of a pin uses (PinContext.has_pages, limn.pins.pages.keep_pages):
    False only for a document the browser draws, True for one this run does not serve - never from the first
    document that stands in for it. The edit is placed (parse_edit_place) and written (edit_pin) with it. A verdict
    never leaves a pin, and the editing rules check the pin again under the lock."""

    region: bool
    verdict: bool
    document: Doc
    pages: bool


@dataclass(frozen=True)
class EditScope:
    """Read a pin's region kind, verdict, owning document and pages before parsing an edit's location. has_pages is
    the run's answer for a pin record (PinContext.has_pages)."""

    read_pins: Callable[[], tuple[list[Pin], list[int]]]
    docs: Callable[[], Sequence[Doc]]
    pin_doc_key: Callable[[Record], str]
    has_pages: Callable[[Record], bool]

    def __call__(self, pid: int) -> EditTarget:
        """The pin's EditTarget. An id that is not among the live pins reads as a line pin without a verdict in the
        first document, with that document's pages; the pin transaction answers a pin that is still missing as not
        found."""
        pins, _ = self.read_pins()
        docs = self.docs()
        i = pin_index(pins, pid)
        if i is None:
            first = docs[0]
            return EditTarget(False, False, first, pages=not first.renders_in_browser)
        pin = pins[i]
        return EditTarget(
            isinstance(pin.core.place, Region),
            verdict_of(pin.record) is not None,
            doc_by_key(docs, self.pin_doc_key(pin.record)) or docs[0],
            pages=self.has_pages(pin.record),
        )


@dataclass(frozen=True)
class PinEditing:
    """Pin creation and editing bound to one application's context factory."""

    context: Callable[[], PinContext]

    def add_pin(self, D: Doc, request: AddRequest, actor: PostAuthority) -> AddOutcome:
        """Create one pin and emit notices after its transaction, answer the pin that already holds its idempotency
        key, or return why its lines, suggested edit or verdict are refused."""
        ctx = self.context()
        require_authority(actor, ctx.authority_scope, "add", document_authority_target(D))
        return add_pin(ctx, D, request, actor)

    def keyed_pin(self, D: Doc, key: str, actor: PostAuthority) -> int | None:
        """The id of the pin that already holds idempotency key `key`, or None - the question a viewer asks before it
        places a queued pin again (POST /api/pin with replay_only). Asked with the authority a new pin needs, and
        answered under the pin lock from the stored pins and the restorable Trash, as add_pin's own lookup is: nothing
        is decided or written, whichever way it is answered."""
        ctx = self.context()
        require_authority(actor, ctx.authority_scope, "add", document_authority_target(D))
        with ctx.store.lock:
            return _key_holder(ctx, key)

    def edit_pin(
        self,
        pid: int,
        request: EditRequest,
        actor: PostAuthority,
        region: bool = False,
        suggestions: bool = False,
        *,
        pages: bool = True,
    ) -> EditOutcome:
        """Edit one pin under the store lock and emit accepted notices; suggestions: the pin's document takes suggested
        edits (Doc.takes_suggestions); pages: it has pages (not one the browser draws)."""
        ctx = self.context()
        require_authority(actor, ctx.authority_scope, "edit", pid)
        return edit_pin(ctx, pid, request, actor, region, suggestions, pages=pages)
