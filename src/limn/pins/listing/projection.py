"""How the API shows stored pins: the computed fields of GET /api/pins and the Trash list (docs/handbook/api.md).

GET /api/pins returns each stored record plus fields computed on every read and never stored: `state` (the name of
the pin's state type), `rel` (its overlaps with other open line pins), `est` (whether its mark is only an estimate on
the PDF on screen), `doc`, `addressed` and `fyi` (who it is handed to or tags for reference), and for a claim written
before claim_ts existed the claim's start epoch - and, for a figure pin with an element, `mark`, `mark_page` and
`el_sync` on its document's current map (docs/handbook/api.md §그림 문서의 pick·핀), or, for a line pin of a document
a LaTeX build prints, `boxes`: where its own lines print on the build on screen, the same pieces a pick and a snippet
answer for those lines (docs/adr/0049-pin-marks-follow-the-range.md). A verdict pin that a newer
verdict pin about the same target supersedes also gets `superseded_by`, that pin's number (limn.pins.verdict.superseded_by,
ADR-0023): it follows `fyi` and is never stored. A pin with a suggested edit
also gets `suggest_state` (suggest_view), last, here and in every change response's `pin` (public_record).
GET /api/pins/dropped returns the Trash with `expires_ts`. Both answers are the agent contract: field names, order
and values must not change.

Everything here is pure. What only the instance knows arrives as arguments: how a record is shown (the composition
root's public(): public_record() with where the pin's file is on this machine now), which document a pin belongs to,
the estimation facts
of a document's builds (read at most once per document, only for documents with a listed pin), a figure document's
current map (asked at most once per document, only for one with a listed pin that carries an element), where a
document's line ranges print (asked the same way, only for one with a listed line pin), the overlaps
already computed over all rows, when a Trash entry expires, and the clock.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import TypeAlias

from limn.pins.element import element_of
from limn.pins.idem import IDEM_FIELD
from limn.pins.location.estimation import EstContext, epoch, pin_est
from limn.pins.location.line_anchors import anchor_stands
from limn.pins.location.mark_boxes import mark_wire
from limn.pins.location.overlaps import PinOverlap
from limn.pins.mentions import addressed_to, fyi_mentions_to
from limn.pins.model import OpenPin, Pin, StateName, TrashedPin, is_frac, is_list, is_object, state_of
from limn.pins.needs import BoxesFor, FollowedElement, FollowElement
from limn.pins.pairing.model import PinPlace as PairPlace
from limn.pins.pairing.place_answer import place_wire
from limn.pins.suggestion import SuggestState, lines_text, suggest_state, suggestion_of
from limn.pins.thread import claim_holds
from limn.platform.values import is_finite_num, is_int, is_num, wire_value

# One stored pin (or Trash entry) as the store read it, and one record as the API returns it: JSON objects.
Row: TypeAlias = Mapping[str, object]
Json: TypeAlias = dict[str, object]
# What limn.pins.location.overlaps.overlaps_by_id answers: every open pin's overlaps, by its id.
Overlaps: TypeAlias = Mapping[int, list[PinOverlap]]
# How the API shows a record before the computed fields: a copy placed on this machine (server.public()).
Show: TypeAlias = Callable[[Row], Json]
# When a Trash entry expires, in epoch seconds, or None when its age cannot be read (pin listing collaborator).
ExpiresTs: TypeAlias = Callable[[TrashedPin], float | None]


def pin_state(r: Row) -> StateName:
    """'open' | 'review' | 'done' - a computed field, never stored (docs/handbook/api.md §검토 대기): the name of the
    state type limn.pins.model.state_of gives r, so the API and the transitions read one rule.

    Awaiting review is the shape done=true plus review=true. Because done is still true, the legacy contract
    keeps working as-is - GET /api/pins (open pins only), the pins.md open table, claim (409 on done), line
    matching, and overlap computation all treat an awaiting-review pin as "the agent's part is finished".
    An old server or old viewer just sees it as done, and nothing breaks. A legacy done:true record with no
    review field stays plain done - reading it never triggers a migration write."""
    return state_of(r).state


def public_record(r: Row, place: tuple[str, str] | None, suggest: SuggestState | None = None) -> Json:
    """A record as the API returns it (docs/handbook/api.md §핀 파일의 위치, ADR-0006): a copy with rev defaulted to 0
    (a missing or non-integer rev) and without the stored `idem` (a new pin's idempotency key, limn.pins.idem: a
    write-side identity no reader is shown), the stored `file_rel` and any stored `rel_path` or `suggest_state` (both
    are this server's answers, never a value a hand edit or another version left behind). suggest is the
    suggestion's state the edge computed (suggest_view), appended last as `suggest_state` when given. place is where the
    composition root finds a line pin's file under the manuscript root now - (absolute path, path relative to the
    root) - and becomes `file` and `rel_path`; with None (a region pin, or a file it cannot locate) the stored file
    stays and there is no rel_path. rel_path is always this server's answer, never a value an older version left
    behind. The API never carries a NaN, an Infinity or an integer no float holds (the store keeps them in a
    hand-edited or legacy line): a `frac` or `el.frac` with any such entry is None as a whole (a mark drawn from the
    finite entries would sit at a made-up position; limn.pins.element.element_of and the viewer skip such a frac
    too), and every other stored number - synced_at, score, fill, claim_until, claim_ts, eta_ts, and any number inside an
    anchor, a thread entry or a field this version does not know - is None. The stored line is not touched. Never
    changes r."""
    out = dict(r)
    out["rev"] = out["rev"] if is_int(out.get("rev")) else 0
    out.pop(IDEM_FIELD, None)
    out.pop("file_rel", None)
    out.pop("rel_path", None)
    out.pop("suggest_state", None)
    if place is not None:
        out["file"], out["rel_path"] = place
    if "frac" in out:
        out["frac"] = _wire_frac(out["frac"])
    el = out.get("el")
    if is_object(el) and "frac" in el:
        out["el"] = {**el, "frac": _wire_frac(el["frac"])}
    shown = {k: wire_value(v) for k, v in out.items()}
    if suggest is not None:
        shown["suggest_state"] = suggest
    return shown


def suggest_view(r: Row, lines: Sequence[str] | None) -> SuggestState | None:
    """The `suggest_state` of record r (docs/adr/0020-suggested-edit-pins.md D2): None when r carries no well-formed
    suggestion (limn.pins.suggestion.suggestion_of); else whether its lines lo..hi of lines - the current lines of
    r's file as the edge read them, after the store's re-sync, or None when that file is not located - still read as
    its base (limn.pins.suggestion.suggest_state; a stale pin is "unknown"). Never stored; never changes r."""
    suggestion = suggestion_of(r.get("suggest"))
    if suggestion is None:
        return None
    lo, hi = r.get("lo"), r.get("hi")
    current = lines_text(lines, lo, hi) if lines is not None and is_int(lo) and is_int(hi) else None
    return suggest_state(suggestion, current, r.get("stale") is True)


def _wire_frac(frac: object) -> object:
    """A stored frac as the wire can carry it: None when it is a list with any non-finite number (the whole field: a
    box with one made-up coordinate would put the mark at a made-up position), else a copy of it. Anything that is
    not a list - a string, a missing value, a record the store keeps as it is - is unchanged. Finite numbers, 0.0 and
    1.0 included, pass exactly."""
    if not is_list(frac):
        return frac
    if any(is_num(v) and not is_finite_num(v) for v in frac):
        return None
    return list(frac)


# The box compared with when neither the element nor the pin recorded one. Its origin is off the page (-1, -1), so no
# element's box - x and y in 0..1 - is within FOLLOW_EPS of it, however small the element or near the page origin:
# such a pin is never "ok".
NO_FRAC: tuple[float, float, float, float] = (-1.0, -1.0, 0.0, 0.0)


def no_figure_maps(_key: str) -> None:
    """No element-position lookup for an instance without figure documents."""
    return None


def no_line_boxes(_key: str) -> None:
    """No mark lookup for an instance whose documents print no line pin's lines."""
    return None


# Where the line pins of one document stand in the other document of its translation pair: bound per document by the
# pins assembly (limn.pins.pairing.service.PairService.placer), None for a document none of whose pins has a place.
PairPlacer: TypeAlias = Callable[[Pin], PairPlace | None]


def no_pair_placer(_key: str) -> None:
    """No pair place lookup for an instance that declares no translation pair."""
    return None


def _shown_file(value: object) -> str | None:
    """The file a shown record names, when it names one. public_record keeps a line pin's stored file or replaces it
    with where this machine holds it now (ADR-0006), and both are strings; anything else is a record whose place was
    never lifted whole, and there is no file to ask about.

    The second case is `object()` and not `_`: an irrefutable case needs assert_never (tools/check_fitness.py), and
    the type checker wants the match to exhaust `object` rather than fall out of it."""
    match value:
        case str() as file:
            return file
        case object():
            return None


def line_marks(anchor: Row | None, shown: Json, boxes: BoxesFor | None) -> Json:
    """Where the lines of line pin `shown` print on the build its document has on screen: {} unless boxes answers
    pieces for the file the record names and its lo..hi - which it does only while the pin's stored anchor (the parsed
    record's, None when it has none) still stands on those lines of the file as boxes reads it; else {"boxes": [...]}
    as mark_wire shapes them.

    boxes runs the anchor check (limn.pins.location.line_anchors.anchor_stands: its head at lo, its tail at hi) on the very
    lines it measures, before it measures. Line matching follows open pins alone and a lost anchor keeps its old
    numbers, so a closed or lost pin's lo..hi can name text it never held, and the mark of those numbers would sit on
    that text. A pin whose text is not on its lines gets no key and costs no process. Every state follows this one
    rule (docs/adr/0057-line-boxes-where-the-anchor-stands.md).

    The file is the one the answer itself names, not the one the record stores: a pin written in another checkout
    carries that checkout's path, and the mark must describe the file this answer points the reader at. A range with
    no pieces leaves the key out rather than carrying [], the same rule as a pick's default rung and a snippet's
    (limn.pins.location.mark_boxes.mark_wire). Never stored; never changes shown."""
    file, lo, hi = _shown_file(shown.get("file")), shown.get("lo"), shown.get("hi")
    if boxes is None or file is None or not is_int(lo) or not is_int(hi):
        return {}
    pieces = boxes(file, lo, hi, lambda lines: anchor_stands(anchor, lo, hi, lines))
    return {"boxes": mark_wire(pieces)} if pieces else {}


def _on_screen_as_drawn(shown: Json, est: bool) -> bool:
    """Whether pin `shown` is a bibliography entry's and still on the page it was drawn on: its mark is then the
    rectangle that was dragged, and only a build after that asks where the entry prints (docs/adr/0099)."""
    file = _shown_file(shown.get("file"))
    return file is not None and file.lower().endswith(".bib") and not est


def followed_element(r: Row, fmap: FollowElement | None) -> FollowedElement | None:
    """Where pin r's element is on its figure document's current map: None unless r carries a well-formed el
    (limn.pins.element) and fmap answers its current position. Where the element was when pinned is el.frac (its box
    then); a pin without it is compared by its own frac, and a pin with neither by NO_FRAC, so it is never "ok". The
    page is the pin's page. Never changes r."""
    el = element_of(r.get("el"))
    if el is None or fmap is None:
        return None
    frac = r.get("frac")
    then = el.frac
    if then is None and is_frac(frac) and all(is_finite_num(v) for v in frac):
        then = (float(frac[0]), float(frac[1]), float(frac[2]), float(frac[3]))
    page = r.get("page")
    return fmap(el.id, page if is_int(page) else 0, then or NO_FRAC)


def element_marks(r: Row, fmap: FollowElement | None) -> Json:
    """The read-time position of pin r's element (followed_element) as the API answers it: {} when it has none, else
    el_sync and, when the element still exists, mark ([x, y, w, h]) and mark_page before it. Never stored."""
    got = followed_element(r, fmap)
    if got is None:
        return {}
    if got.page is None or got.frac is None:
        return {"el_sync": got.sync}
    return {"mark": list(got.frac), "mark_page": got.page, "el_sync": got.sync}


@dataclass(frozen=True)
class PinNow:
    """What one GET /api/pins record says beside the pin itself (pin_view): its overlaps, whether its mark is an
    estimate, its document, the verdict pin that supersedes it, the fields of its element on the current map
    (element_marks), those of its lines (line_marks), its place in a translation pair's other document as the wire has
    it, and the start of a claim that holds now and was written without one. All of it is found out again for every
    answer; with the pin and where its file is now, it decides every byte of the record."""

    rel: list[PinOverlap]
    est: bool
    doc: str
    superseded_by: int | None
    element: Json
    lines: Json
    pair: Json | None
    claim_ts: float | None

    @classmethod
    def of(
        cls,
        pin: Pin,
        r: Row,
        shown: Json,
        rel: list[PinOverlap],
        est: bool,
        doc: str,
        now: float,
        fmap: FollowElement | None,
        superseded_by: int | None,
        boxes: BoxesFor | None,
        pair: PairPlace | None,
    ) -> PinNow:
        """The facts of pin at epoch now, as pin_view() takes them. Of shown, the record as the API shows it, only its
        file, lo and hi are read."""
        return cls(
            rel=rel,
            est=est,
            doc=doc,
            superseded_by=superseded_by,
            element=element_marks(r, fmap),
            lines=line_marks(pin.core.anchor, shown, None if _on_screen_as_drawn(shown, est) else boxes),
            pair=None if pair is None else {"doc": pair.doc, **place_wire(pair.place)},
            claim_ts=epoch(r.get("claimed_at")) if claim_holds(r, now) and not is_num(r.get("claim_ts")) else None,
        )


def pin_view(
    pin: Pin,
    r: Row,
    shown: Json,
    rel: list[PinOverlap],
    est: bool,
    doc: str,
    now: float,
    fmap: FollowElement | None = None,
    superseded_by: int | None = None,
    boxes: BoxesFor | None = None,
    pair: PairPlace | None = None,
) -> Json:
    """One GET /api/pins record of pin: r is its stored record (pin.record), rendered once by the caller, who also
        needs it, and the answer is shown (r as the API shows it) followed by rel, est, doc, state, addressed and fyi, in
        that order, then superseded_by - only when a newer verdict pin supersedes this one, the number of the pin that is
        its target's current verdict (limn.pins.verdict.superseded_by) - then, for a figure pin with an element on fmap,
        its document's current map, mark, mark_page and el_sync (element_marks), and for a line pin whose anchor stands on
        its lines and whose lines boxes answers for, `boxes` (line_marks). The two never meet: a figure's mark comes from
        its element map and a line pin's from where its lines print. pair, the place a line pin of a linked translation pair
    has in the other document (spec §5: given only while its anchor stands on its lines), follows as `pair` - the other
    document's key and the place's line facts (limn.pins.pairing.place_answer.place_wire). A claim that holds at epoch now but was
        written before claim_ts existed also gets claim_ts, its start epoch read from claimed_at (the viewer's "since
        20:02 (23 min in)"); none when claimed_at is not a readable time. A suggest_state that shown carries
        (public_record) moves to the very end, so it is the last field here as in a change response's pin. Never changes r
        or shown."""
    return _with_facts(pin, shown, PinNow.of(pin, r, shown, rel, est, doc, now, fmap, superseded_by, boxes, pair))


def _with_facts(pin: Pin, shown: Json, facts: PinNow) -> Json:
    """The record pin_view() describes, from pin, its record as the API shows it and its facts. A function of these
    three alone, which is what lets listed_text() keep what it made of them. Never changes any of them."""
    rec = dict(
        shown,
        rel=facts.rel,
        est=facts.est,
        doc=facts.doc,
        state=pin.state,
        addressed=addressed_to(pin),
        fyi=fyi_mentions_to(pin),
    )
    if facts.superseded_by is not None:
        rec["superseded_by"] = facts.superseded_by
    rec.update(facts.element)
    rec.update(facts.lines)
    if facts.pair is not None:
        rec["pair"] = facts.pair
    if facts.claim_ts is not None:
        rec["claim_ts"] = facts.claim_ts
    if "suggest_state" in rec:
        rec["suggest_state"] = rec.pop("suggest_state")
    return rec


@dataclass(frozen=True)
class _Listed:
    """One pin a list answers, with what the list asked its document for: the arguments of pin_view() but shown."""

    pin: Pin
    record: Row
    rel: list[PinOverlap]
    est: bool
    doc: str
    now: float
    fmap: FollowElement | None
    superseded_by: int | None
    boxes: BoxesFor | None
    pair: PairPlace | None


def pins_payload(
    pins: Sequence[Pin],
    allp: bool,
    rel: Overlaps,
    show: Show,
    doc_of: Callable[[Row], str],
    est_context: Callable[[str], EstContext | None],
    now: float,
    figure_map: Callable[[str], FollowElement | None] = no_figure_maps,
    superseded: Mapping[int, int] | None = None,
    line_boxes: Callable[[str], BoxesFor | None] = no_line_boxes,
    pair_placer: Callable[[str], PairPlacer | None] = no_pair_placer,
) -> list[Json]:
    """GET /api/pins: the open ones of pins in their order (every pin when allp), each as pin_view() gives it. The pins
    come parsed from the store and are not parsed again: this answer is the one every open viewer reads after every
    change, closed pins included.

    rel is the overlaps of all live pins (limn.pins.location.overlaps.overlaps_by_id; a listed pin without an entry has []).
    superseded is the supersession of all live pins (limn.pins.verdict.superseded_by: {pin id: current verdict's id}), so
    an open verdict pin is told it is superseded by a closed newer one that the default list does not show.
    doc_of names a pin's document and est_context gives the estimation facts of a document by key, or None when the
    instance no longer serves it - then est is True (placed on a PDF that is not on screen). est_context is asked
    once per document, and only for documents with a listed pin, since it reads that document's build history.
    figure_map binds a build-owned element-position query by document key, never a parsed map;
    it is asked at most once per document, and only for a document with a listed pin that carries an el.
    line_boxes binds a build-owned "where do these lines print" query by document key, never a PDF or a page folder;
    it is asked at most once per document too, and only for a document with a listed line pin that is not a figure's
    element - the answer costs one process per line of text, and this route answers every open pin at once. The asker
    is handed each pin's anchor check, which it runs on the lines it measures (line_marks).
    pair_placer binds where a document's line pins stand in its translation pair's other document; it is asked at most
    once per document too, and only for a document with a listed line pin - it may align the pair."""
    listed = _listed(pins, allp, rel, doc_of, est_context, now, figure_map, superseded, line_boxes, pair_placer)
    return [
        pin_view(x.pin, x.record, show(x.record), x.rel, x.est, x.doc, x.now, x.fmap, x.superseded_by, x.boxes, x.pair)
        for x in listed
    ]


def _listed(
    pins: Sequence[Pin],
    allp: bool,
    rel: Overlaps,
    doc_of: Callable[[Row], str],
    est_context: Callable[[str], EstContext | None],
    now: float,
    figure_map: Callable[[str], FollowElement | None],
    superseded: Mapping[int, int] | None,
    line_boxes: Callable[[str], BoxesFor | None],
    pair_placer: Callable[[str], PairPlacer | None],
) -> Iterator[_Listed]:
    """The pins a list answers, in their order, each document asked at most once as pins_payload() says."""
    ctxs: dict[str, EstContext | None] = {}
    maps: dict[str, FollowElement | None] = {}
    askers: dict[str, BoxesFor | None] = {}
    placers: dict[str, PairPlacer | None] = {}
    for pin in pins:
        if not (allp or state_of(pin.record) is OpenPin):
            continue
        r = pin.record
        k = doc_of(r)
        if k not in ctxs:
            ctxs[k] = est_context(k)
        ctx = ctxs[k]
        fmap = ask = place = None
        if element_of(r.get("el")) is not None:
            if k not in maps:
                maps[k] = figure_map(k)
            fmap = maps[k]
        elif is_int(r.get("lo")) and is_int(r.get("hi")):
            if k not in askers:
                askers[k] = line_boxes(k)
            if k not in placers:
                placers[k] = pair_placer(k)
            ask = askers[k]
            placer = placers[k]
            place = None if placer is None else placer(pin)
        est = pin_est(r, ctx) if ctx is not None else True
        pid = pin.core.pid
        yield _Listed(pin, r, rel.get(pid, []), est, k, now, fmap, (superseded or {}).get(pid), ask, place)


@dataclass(frozen=True)
class Shown:
    """Where a record's file is now, absolute and under the root (None: public_record()), and the state of its
    suggested edit when it has one: what public_record() needs to know beside the record."""

    place: tuple[str, str] | None
    suggest: SuggestState | None


@dataclass(frozen=True)
class KeptText:
    """The JSON text of one listed pin and everything it was made of."""

    pin: Pin
    shown: Shown
    facts: PinNow
    text: str


def listed_text(
    pins: Sequence[Pin],
    allp: bool,
    rel: Overlaps,
    placed: Callable[[Row], Shown],
    doc_of: Callable[[Row], str],
    est_context: Callable[[str], EstContext | None],
    now: float,
    figure_map: Callable[[str], FollowElement | None],
    superseded: Mapping[int, int],
    line_boxes: Callable[[str], BoxesFor | None],
    pair_placer: Callable[[str], PairPlacer | None],
    kept: Mapping[int, KeptText],
    encode: Callable[[Json], str],
) -> list[KeptText]:
    """The records of pins_payload(), each as its JSON text: for the list every open viewer reads after every change of
    one pin. Only the text is not always made anew. Where the pin's file is and all its facts (PinNow) are found out
    for every pin of every list, and the text kept for the same pin object is used when they equal those it was made
    of; a text is a function of these alone, so it is the one that would be made now. kept is by id() of the pin; it is
    read, never changed. encode gives a record's JSON text, always the same for the same record."""
    out: list[KeptText] = []
    for x in _listed(pins, allp, rel, doc_of, est_context, now, figure_map, superseded, line_boxes, pair_placer):
        r, shown = x.record, placed(x.record)
        where: Json = {"file": r.get("file") if shown.place is None else shown.place[0]}
        where.update(lo=wire_value(r.get("lo")), hi=wire_value(r.get("hi")))
        facts = PinNow.of(x.pin, r, where, x.rel, x.est, x.doc, x.now, x.fmap, x.superseded_by, x.boxes, x.pair)
        had = kept.get(id(x.pin))
        if had is None or had.pin is not x.pin or had.shown != shown or had.facts != facts:
            record = _with_facts(x.pin, public_record(r, shown.place, shown.suggest), facts)
            had = KeptText(x.pin, shown, facts, encode(record))
        out.append(had)
    return out


def dropped_payload(entries: Iterable[TrashedPin], show: Show, expires_ts: ExpiresTs) -> list[Json]:
    """GET /api/pins/dropped: the Trash entries (already without expired ones) ordered by dropped_at, each as show
    gives its stored record plus `expires_ts` - when it leaves the Trash, rounded to milliseconds, for the viewer's
    "gone in N days" free of the browser's time zone - when expires_ts knows it. The order of entries with the same or
    no dropped_at is the entries' order."""
    out: list[Json] = []
    for entry in sorted(entries, key=_dropped_at):
        rec, exp = show(entry.record), expires_ts(entry)
        if exp is not None:
            rec["expires_ts"] = round(exp, 3)
        out.append(rec)
    return out


def _dropped_at(entry: TrashedPin) -> str:
    """The Trash list's sort key: the entry's dropped_at, "" when it has none."""
    return entry.dropped.at if entry.dropped is not None else ""
