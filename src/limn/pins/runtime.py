"""Pin-owned storage, location and command composition for one run."""

import contextlib
import sys
import time
import traceback
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from pathlib import Path

from limn.pins.application import people_facts
from limn.pins.claims.service import PinClaims
from limn.pins.context import Identity, Json, LocalPublication, PinContext, typed_actor, who
from limn.pins.editing.http import EditingRequests
from limn.pins.editing.service import EditScope, PinEditing
from limn.pins.lifecycle.service import PinLifecycle
from limn.pins.listing.markdown import PinMarkdown
from limn.pins.listing.projection import Shown, pin_state, public_record as view_public_record, suggest_view
from limn.pins.listing.service import PinListing
from limn.pins.location import line_anchors
from limn.pins.location.copies_store import SyncedCopies
from limn.pins.location.estimation import EstContext, pin_est
from limn.pins.location.figure import PickedElement
from limn.pins.location.input import PickRequest
from limn.pins.location.lookup import (
    Locations,
    Locator as locate_Locator,
    LostFile,
    PinLocation,
    TextElsewhere,
    est_context,
    located_file,
    overlaps_by_id as locate_overlaps_by_id,
    overlaps_for_range as locate_overlaps_for_range,
    pin_location as locate_pin_location,
    stamp_location as locate_stamp_location,
    sync_all as locate_sync_all,
)
from limn.pins.location.missing_rules import Gone, MovedTo
from limn.pins.location.missing_service import MissingFiles, PinnedFile
from limn.pins.location.moved_service import MovedTexts, PinnedText, ReadDocument
from limn.pins.location.overlaps import PinOverlap, RangeOverlap
from limn.pins.location.resolve import (
    GeneratedCode,
    GeneratedFile,
    GeneratedGlossary,
    GeneratedIndex,
    NoSourceHere as PickNoSource,
    PickContext,
    Picked,
    PickedRegion,
    SourceNotNamed,
    SourceUnreadable as PickUnreadable,
    SynctexOutside,
)
from limn.pins.location.service import PinLocationService
from limn.pins.location.source import PageGeometryCache, PageWordsCache, TokenCache
from limn.pins.location.synced_rules import Stood
from limn.pins.location.synced_service import MatchedPin, recall
from limn.pins.mentions import note_tags as pin_note_tags
from limn.pins.model import (
    DonePin,
    EventType,
    LineSpan,
    OpenPin,
    Pin,
    PinCore,
    Record,
    Region,
    ReviewPin,
    StateName,
    ThreadEntry,
    TrashedPin,
)
from limn.pins.needs import BoxesFor, BuildAnswers, DocumentBoxes, FollowElement, VerdictKeys
from limn.pins.notice import PinNotice
from limn.pins.pairing import model as pair_model
from limn.pins.pairing.block_rules import FLOAT_ENVS
from limn.pins.pairing.model import LinkFile, PairsMd, PinPlace as PairPlace
from limn.pins.pairing.reading_service import LatexParser
from limn.pins.pairing.service import LinkWriter, PairPlacing, PairService, pair_docs
from limn.pins.record import Broken, parse_record as record_parse_record, parse_trashed as record_parse_trashed
from limn.pins.retention import TRASH_DAYS
from limn.pins.store import KeptPinReader, OwnWrite, PinFiles, PinLines, PinReader, PinStore, Row
from limn.pins.suggestion import suggestion_of
from limn.pins.thread import signature
from limn.pins.trash.service import PinTrash
from limn.pins.verdict import (
    FigurePlacement,
    LinesPlacement,
    PagePlacement,
    Placement,
    superseded_by,
    whole_page_target,
)
from limn.platform.files import tex_lines, tree_part
from limn.platform.sharing import SharedAnswers
from limn.platform.text import SourceLine
from limn.platform.traced_pages import TracedPages
from limn.runtime import documents
from limn.runtime.config import RunConfig
from limn.runtime.documents import DOC_KEY_RE, Doc, document_authority_target
from limn.runtime.resources import RuntimeResources
from limn.security.access import IdentitySource, Principal, Role, checked_authority
from limn.security.audit import AuditAction
from limn.security.people_parse import is_actor as _is_actor
from limn.web.parse import DocumentFacts

THREAD_MAX = 200
# How many times pair_printed makes its asker again when a rebuild lands while it is made (GET /api/pair-place).
PRINT_TRIES = 3


@dataclass(frozen=True)
class PinPlaces:
    """One computation's answers about where the pins' files are, all read from one Locations memo.

    A listing, a rendering of pins.md, a re-sync or a maintenance pass asks about every pin, and each answer here
    - how a record is shown, the overlaps, the supersessions, a pin's location - starts from where the pin's file
    is now. Sharing one memo makes that one judgment per file for the whole computation instead of one per pin and
    per answer (limn.pins.location.lookup.Locations). PinCommands.places() makes a fresh value for each computation;
    a value is never kept past it, since nothing here sees the tree change afterwards. The answers themselves are
    the ones PinCommands gave pin by pin. Which document a pin belongs to, the document a key names and a
    document's estimation facts are the run's answers, bound by places().
    """

    at: Locations
    doc_key: Callable[[Record], str]
    doc_by_key: Callable[[object], Doc | None]
    est_context: Callable[[str], EstContext | None]
    missing: MissingFiles
    moved: MovedTexts
    builds: BuildAnswers

    def pin_location(self, r: Record) -> PinLocation | None:
        """Where line pin r's file is under the manuscript root on this machine now (Locations.record, the tail guess
        limited to the folder of the pin's own document, never in the state folder), or None."""
        return self.at.record(r, self.doc_by_key(self.doc_key(r)))

    def pin_file(self, pin: Pin) -> PinLocation | None:
        """Where stored line pin pin's file is under the manuscript root on this machine now (Locations.pin, the
        tail guess limited to the folder of the pin's own document, never in the state folder), or None."""
        return self.at.pin(pin, self.doc_by_key(self.doc_key(pin.record)))

    def missing_file(self, pin: Pin) -> PinnedFile | None:
        """The file of open line pin pin and where the pin could follow it to (limn.pins.location.missing_service), there
        or not. None for a pin without lines, one whose file the tree does not place, and one of a document this run does
        not serve."""
        match pin:
            case OpenPin():
                doc = self.doc_by_key(self.doc_key(pin.record))
            case ReviewPin() | DonePin():  # its lines are a record of when it was closed
                doc = None
        if doc is None:
            return None
        there = self.at.pin(pin, doc)
        path = self.at.missing(pin, doc) if there is None else there.path
        if path is None:
            return None
        alone = doc.renders_in_browser or doc.numbers_paragraphs
        only = doc.main if alone else None
        return PinnedFile(path, self.at.root, self.at.state, doc.src, only, pin.core.synced_at)

    def matched_pin(self, pin: Pin, file: PinnedFile) -> MatchedPin | None:
        """Where the text of pin, whose file is file (missing_file), stood when the pin was last matched. None when the
        re-sync could not follow it from there: a lost pin, or one without an anchor or never matched, or one of a
        document this run does not serve."""
        doc = self.doc_by_key(self.doc_key(pin.record))
        stood, core = _stood(pin), pin.core
        if doc is None or stood is None or core.stale or core.synced_at is None:
            return None
        built = partial(self.builds.built_versions, doc, file.path)
        return MatchedPin(file.path, file.root, core.synced_at, stood, built)

    def pinned_text(self, pin: Pin, file: PinnedFile) -> PinnedText | None:
        """The text of pin, whose file is file (missing_file), to be looked for in the other files of its document when it
        left that one, or in the file its document is now. None for a pin of a figure, and for one without an anchor."""
        doc = self.doc_by_key(self.doc_key(pin.record))
        stood, core = _stood(pin), pin.core
        if doc is None or doc.has_element_map or stood is None or core.id is None:
            return None
        document = ReadDocument(
            main=doc.main,
            folder=doc.src,
            root=self.at.root,
            state=self.at.state,
            alone=file.only is not None,
            built=partial(self.builds.built_documents, doc),
        )
        return PinnedText(core.id, document, file.path, stood, core.synced_at, bool(core.stale))

    def elsewhere(self, pin: Pin) -> TextElsewhere | None:
        """The other file of its document where the upkeep's last look found the text of open line pin pin (MovedTexts.
        place), or None."""
        doc = self.doc_by_key(self.doc_key(pin.record))
        there = self.at.pin(pin, doc)
        path = self.at.missing(pin, doc) if there is None else there.path
        stood, core = _stood(pin), pin.core
        if path is None or stood is None or core.id is None:
            return None
        found = self.moved.place(core.id, path, stood, core.synced_at)
        location = None if found is None else self.at.file(str(found.path), None, doc)
        return None if found is None or location is None else TextElsewhere(location, found.text, found.left_behind)

    def lost_file(self, pin: Pin) -> LostFile | None:
        """What the upkeep's last look found out about the file of a pin that pin_file() does not find (MissingFiles.
        whereabouts): where it was, and the file it became or None. None when it was not looked for."""
        doc = self.doc_by_key(self.doc_key(pin.record))
        was = None if doc is None else self.at.missing(pin, doc)
        if doc is None or was is None:
            return None
        match self.missing.whereabouts(was, doc.src):
            case MovedTo(path=path):
                return LostFile(was, self.at.file(str(path), None, doc))
            case Gone():
                return LostFile(was, None)
            case None:
                return None

    def public(self, r: Record) -> Json:
        """A record as the API returns it (limn.pins.listing.projection.public_record), placed where pin_location() finds its file under
        the manuscript root now: `file` the absolute path on this machine, `rel_path` relative to the root (ADR-0006).
        A pin with a suggested edit also gets its `suggest_state` (limn.pins.listing.projection.suggest_view): only
        then is its file read, through the checked handle the location gives. Never changes r."""
        shown = self.shown(r)
        return view_public_record(r, shown.place, shown.suggest)

    def shown(self, r: Record) -> Shown:
        """What public() finds out about r now: its file's place, and its suggested edit's state when it has one."""
        loc = self.pin_location(r)
        place = None if loc is None else (str(loc.path), loc.rel)
        if suggestion_of(r.get("suggest")) is None:
            return Shown(place, None)
        return Shown(place, suggest_view(r, None if loc is None else tex_lines(loc.source)))

    def public_trashed(self, r: Record) -> Json:
        """A Trash entry as GET /api/pins/dropped returns it: public_record placed like public(), without the computed
        pin fields - a dropped pin's suggestion state is not answered. Never changes r."""
        loc = self.pin_location(r)
        return view_public_record(r, None if loc is None else (str(loc.path), loc.rel))

    def overlaps_by_id(self, pins: Sequence[Pin]) -> dict[int, list[PinOverlap]]:
        """The relationship of every pair of open line pins on the same file, each counted where pin_file() places it
        now (limn.pins.location.lookup.overlaps_by_id), never stored."""
        return locate_overlaps_by_id(pins, self.pin_file)

    def superseded_by_id(self, pins: Sequence[Pin]) -> dict[int, int]:
        """The verdict pins of `pins` (the full live set) that a newer verdict pin about the same target supersedes,
        {pin id: current verdict's id} (limn.pins.verdict.superseded_by, ADR-0023), never stored. Each verdict pin
        is placed in its own document as the viewer places it, by the document's capabilities: a pin of a document
        with an element map on its figure; a pin of any other document that takes line pins (LaTeX, Markdown) by the
        file pin_file() finds for it now; a view-only document's whole-page pin by whether its mark is only an
        estimate (pin_est, the document's estimation facts read at most once per call). A pin of a document this
        instance does not serve has no target."""
        contexts: dict[str, EstContext | None] = {}

        def placement(pin: Pin) -> Placement | None:
            """The pin's document and the facts its target reads, chosen by the document's capabilities, or None for
            an unserved document. Only a view-only document's whole-page pin reads estimation facts."""
            key = self.doc_key(pin.record)
            doc = self.doc_by_key(key)
            if doc is None:
                return None
            if doc.has_element_map:
                return FigurePlacement(key)
            if doc.takes_line_pins:
                return LinesPlacement(key, file=located_file(pin, self.pin_file))
            if not whole_page_target(pin.record, figure_document=False, view_only_document=doc.view_only):
                return PagePlacement(key)
            if key not in contexts:
                contexts[key] = self.est_context(key)
            ctx = contexts[key]
            return PagePlacement(key, estimated=True if ctx is None else pin_est(pin.record, ctx))

        return superseded_by(pins, placement)


def _stood(pin: Pin) -> Stood | None:
    """The lines of a line pin with the first and last line of its text; None for a pin without lines or anchor."""
    match pin.core:
        case PinCore(place=LineSpan(lo=lo, hi=hi), anchor={"head": str(head), "tail": str(tail)} as anchor):
            head_at = SourceLine(lo + line_anchors.anchor_offset(anchor.get("head_off")))
            tail_at = SourceLine(hi - line_anchors.anchor_offset(anchor.get("tail_off")))
            if min(lo, tail_at) >= 1:
                return Stood(SourceLine(lo), SourceLine(hi), head, head_at, tail, tail_at)
        case PinCore():
            pass
    return None


@dataclass
class PinCommands:
    """Bind pin transactions, source placement and HTTP adapters to what the run supplies."""

    settings: Callable[[], RunConfig]
    resources: Callable[
        [], RuntimeResources[object, object, object, object, object, TokenCache, object, PinLines, object, SyncedCopies]
    ]
    docs: list[Doc]
    build_view: BuildAnswers
    known_people: Callable[[Sequence[Json] | None], Mapping[str, Record]]
    reachable_people: Callable[[Sequence[Json] | None], Mapping[str, Record]]
    notice_sink: Callable[[PinNotice], Json | None]
    emit_events: Callable[[list[Json | None]], None]
    recent_events: Callable[[], Sequence[Json]]
    role_of: Callable[[str], Role]
    http_audit: Callable[[AuditAction, Json, Json], bool]
    now_str: Callable[[], str]
    # Where a principal's identity came from (limn.security.access.identity_source bound to the instance's identity
    # provider), the composition root's answer for GET /pins.md's requester line; no default, so no run names a
    # requester by a guess.
    identity_source: Callable[[Principal], IdentitySource]
    # The composition root's effect that brings a watched document's files up to date (pull, then import) by its key,
    # run before a close awaiting review is written; by default nothing.
    refresh_watched: Callable[[str], Mapping[str, object]] = lambda key: {}
    # The verdict keys a document declares now (limn.pins.needs.VerdictKeys), the document owner's answer the
    # composition root wires; by default no document declares any.
    verdict_keys: VerdictKeys = lambda doc: ()
    # Where a line range of one document prints on the build it has on screen (limn.pins.needs.DocumentBoxes), the
    # build owner's answer the composition root wires behind its own cache; by default no document answers any, so a
    # run assembled without it lists the pins it always listed.
    document_boxes: DocumentBoxes = lambda doc, by: None
    # The existing LaTeX line parser bound for the translation pair reader (limn.pins.application.latex_parser), which
    # reads a document's files in reading order (limn.pins.pairing.reading_service).
    latex_parser: LatexParser = field(kw_only=True)
    pin_lifecycle: PinLifecycle = field(init=False)
    pin_claims: PinClaims = field(init=False)
    pin_trash: PinTrash = field(init=False)
    pin_editing: PinEditing = field(init=False)
    editing_requests: EditingRequests = field(init=False)
    pin_listing: PinListing = field(init=False)
    # GET /api/pins answers given to the requests that waited for them together (limn.pins.listing.http.pins).
    shared_lists: SharedAnswers[bytes] = field(init=False, default_factory=SharedAnswers)
    # The last write of the pins that was this run's own (limn.pins.store.OwnWrite).
    own_write: OwnWrite = field(init=False, default_factory=OwnWrite)
    pin_markdown: PinMarkdown = field(init=False)
    geometry: PageGeometryCache = field(default_factory=PageGeometryCache, init=False)
    page_words: PageWordsCache = field(default_factory=PageWordsCache, init=False)
    traced_pages: TracedPages = field(default_factory=TracedPages, init=False)
    location_service: PinLocationService = field(init=False)
    # The run's translation pairs and the memory of their alignments (limn.pins.pairing.service), made once per run.
    pairs: PairService = field(init=False)
    # What the upkeep knows of the pinned files that are gone (limn.pins.location.missing_service), made once per run.
    missing: MissingFiles = field(init=False)
    # Where the upkeep found the texts that left their file (limn.pins.location.moved_service), made once per run.
    moved: MovedTexts = field(init=False)

    @property
    def C(self) -> RunConfig:
        """Read current settings when an operation begins."""
        return self.settings()

    @property
    def retention_days(self) -> int:
        """Return the pin-owned Trash retention used in permission refusal messages."""
        return TRASH_DAYS

    @property
    def RT(
        self,
    ) -> RuntimeResources[object, object, object, object, object, TokenCache, object, PinLines, object, SyncedCopies]:
        """Read the run's shared transaction and cache resources."""
        return self.resources()

    def __post_init__(self) -> None:
        """Bind pin services after all deferred collaborators are supplied."""
        self.pin_lifecycle = PinLifecycle(self.pin_context)
        self.pin_claims = PinClaims(self.pin_context)
        self.pin_trash = PinTrash(self.pin_context)
        self.pin_editing = PinEditing(self.pin_context)
        self.editing_requests = EditingRequests(
            self.pin_editing,
            lambda: self.reachable_people(None),
            self.document_facts,
            EditScope(self.read_pins, lambda: self.docs, self.pin_doc_key, self.has_pages),
            self.public,
        )
        self.missing = MissingFiles(lambda: self.RT.pin_copies)
        self.moved = MovedTexts(lambda: self.RT.pin_copies)
        self.pin_listing = PinListing(self, TRASH_DAYS)
        self.pin_markdown = PinMarkdown(self, self.known_pin_people, self.build_view, self.identity_source)
        self.pairs = PairService(
            lambda: pair_docs(self.C.pairs, self.doc_by_key),
            lambda: self.C.pairs_file,
            lambda: self.C.src,
            lambda: self.C.state,
            lambda: FLOAT_ENVS,
            self.latex_parser,
            time.monotonic,
            lambda pin: self.pin_doc_key(pin.record),
            LinkWriter(
                self.pin_store,
                self.pair_link_by,
                lambda pins, links: self.pin_markdown.pins_md_text(pins, links=links),
                lambda: time.time(),
            ),
            PairPlacing(
                lambda doc, point: self.pair_locate(doc, point),
                lambda doc, span, lines: self.pair_printed(doc, span, lines),
            ),
        )
        self.location_service = PinLocationService(
            lambda: PickContext(
                self.C.src,
                self.C.envs,
                self.C.state,
                self.RT.token_cache,
                self.overlaps_for_range,
                self.build_view,
                self.geometry,
                self.page_words,
                self.RT.counted_copies,
                self.traced_pages,
            )
        )

    @staticmethod
    def pin_state(record: Record) -> StateName:
        """The name of a stored pin's state (limn.pins.listing.projection.pin_state)."""
        return pin_state(record)

    def element_follower(self, key: str) -> FollowElement | None:
        """Query current element positions without exposing a map to pin services."""
        doc = self.doc_by_key(key)
        return None if doc is None else self.build_view.elements(doc)

    def line_boxes(self, key: str, by: float | None = None) -> BoxesFor | None:
        """Query where a document's line ranges print without exposing a PDF or a page folder to pin services; None
        for a document this instance no longer serves, as for one nothing could print a mark for. by is the
        time.monotonic() after which nothing more is measured for this answer (limn.pins.needs.DocumentBoxes)."""
        doc = self.doc_by_key(key)
        return None if doc is None else self.document_boxes(doc, by)

    def refresh_pins_md(self) -> None:
        """Refresh derived markdown after publication without resynchronizing pins. The pins are read as a writer
        reads them (pin_store(): every line parsed from the file), never from the lines the run's readers keep, so
        what is written to pins.md comes from pins.jsonl alone."""
        with self.RT.pin_lock:
            self.render_pins_md(self.pin_store().read_pins()[0])

    def watches_files(self, r: Record) -> bool:
        """Whether the document pin record r belongs to (pin_doc_key) has its files watched (Doc.watches_files: a figure
        document or a view-only PDF); False for a document this run does not serve."""
        doc = self.doc_by_key(self.pin_doc_key(r))
        return doc is not None and doc.watches_files

    def has_pages(self, r: Record) -> bool:
        """Whether the document pin record r belongs to (pin_doc_key) has pages: False for one the browser draws from
        its source (Doc.renders_in_browser), True otherwise - also for a document this run does not serve, whose kind
        is unknown, so its pins are written as they are."""
        doc = self.doc_by_key(self.pin_doc_key(r))
        return doc is None or not doc.renders_in_browser

    def refresh_files(self, r: Record) -> LocalPublication | None:
        """Refresh before taking the pin lock. Report local publication for figures only, even on a failed refresh."""
        key = self.pin_doc_key(r)
        doc = self.doc_by_key(key)
        try:
            publication = self.refresh_watched(key).get("publication")
        except Exception:  # A failed pull or import must not prevent the close. The watch can catch up later.
            with contextlib.suppress(OSError, ValueError):
                traceback.print_exc(file=sys.stderr)
            publication = None
        if doc is None or not doc.has_element_map:
            return None
        if publication == "current":
            return "current"
        if publication == "pending":
            return "pending"
        return "unknown"

    def doc_by_key(self, key: object) -> Doc | None:
        """The document of this instance whose key is `key`, or None (limn.runtime.documents.doc_by_key)."""
        return documents.doc_by_key(self.docs, key)

    def pin_doc_key(self, r: Record) -> str:
        """The document key a pin belongs to; a legacy record without a doc field is the first document's
        (limn.runtime.documents.pin_doc_key)."""
        return documents.pin_doc_key(r, self.docs)

    def parse_record(self, r: object) -> Pin | Broken:
        """The store's parse of a pins.jsonl line (limn.pins.record.parse_record) with DOC_KEY_RE and
        limn.security.people_parse.is_actor: the pin r holds, or Broken for a record the store may not trust."""
        return record_parse_record(r, DOC_KEY_RE.fullmatch, _is_actor)

    def parse_trashed(self, r: object) -> TrashedPin | Broken:
        """The store's parse of a Trash line (limn.pins.record.parse_trashed), with the same two rules as parse_record."""
        return record_parse_trashed(r, DOC_KEY_RE.fullmatch, _is_actor)

    def pin_location(self, r: Record, root: Path, state: Path) -> PinLocation | None:
        """Where line pin r's file is under the manuscript root on this machine now (limn.pins.location.lookup.pin_location, the tail
        guess limited to the folder of the pin's own document, never in the state folder), or None."""
        return locate_pin_location(r, root, state, self.doc_by_key(self.pin_doc_key(r)))

    def stamp_location(self, r: Row, root: Path, state: Path) -> PinLocation | None:
        """Records in r where its file is now (limn.pins.location.lookup.stamp_location, the pin's own document). Mutates r."""
        return locate_stamp_location(r, root, state, self.doc_by_key(self.pin_doc_key(r)))

    def places(self) -> PinPlaces:
        """A fresh view of where the pins' files are, over this instance's manuscript root and state folder read now,
        for one computation: every answer taken from the returned value judges each file once (PinPlaces). The caller
        drops it when that computation ends - a listing, a rendering, a re-sync, a maintenance pass - so the next
        one judges the tree as it is then. A home's paper whose manuscript leads elsewhere now has no pin anywhere."""
        at = Locations(self.C.src, self.C.state, None if self.C.home is None else self.docs[0].registered_manuscript)
        return PinPlaces(
            at, self.pin_doc_key, self.doc_by_key, self.doc_est_context, self.missing, self.moved, self.build_view
        )

    def pin_locator(self) -> locate_Locator:
        """Where a stored pin's file is, bound to this instance's manuscript root and state folder read now, for one
        computation over many pins: a fresh PinPlaces.pin_file, which judges each file once."""
        return self.places().pin_file

    def record_locator(self) -> Callable[[Record], PinLocation | None]:
        """pin_location() bound to this instance's manuscript root and state folder, read now: where the file a record's
        location fields name is (the services locate a new pin's file, or an edit's, this way)."""
        root, state = self.C.src, self.C.state
        return lambda r: self.pin_location(r, root, state)

    def sync_all(self, pins: list[Pin]) -> bool:
        """The store's re-sync (PinStore.sync): stored pins' lines follow their anchors in the .tex files as this instance
        finds them now (limn.pins.location.lookup.sync_all), a re-matched pin of a document without pages written
        without page fields (has_pages). A pin whose file is gone goes where the last look_for_files() found it, and
        a pin whose text is gone from its file where that found the text."""
        places = self.places()
        copies = self.RT.pin_copies
        return locate_sync_all(pins, places.pin_file, self.has_pages, copies, places.lost_file, places.elsewhere)

    def look_for_files(self) -> None:
        """Get ready what the re-sync that follows cannot look for itself: the version each open line pin was matched on,
        when this run did not keep it (limn.pins.location.synced_service), where the files that are gone went
        (limn.pins.location.missing_service), and where the texts went that left their file
        (limn.pins.location.moved_service). The upkeep calls it before it takes the pin lock: it may run git and read
        files."""
        places = self.places()
        files = [(pin, file) for pin in self.read_pins()[0] if (file := places.missing_file(pin)) is not None]
        recall((at for pin, file in files if (at := places.matched_pin(pin, file)) is not None), self.RT.pin_copies)
        self.missing.look(file for _, file in files)
        self.moved.look(text for pin, file in files if (text := places.pinned_text(pin, file)) is not None)

    def led_astray(self) -> bool:
        """Whether this is a home's paper and one of its documents leads elsewhere now than it did at startup
        (limn.runtime.documents.Doc.strays): another paper's files may be there."""
        return self.C.home is not None and any(doc.strays() for doc in self.docs)

    def maintenance_files(self) -> set[Path]:
        """Find sources of pins in served documents and their main files using metadata only.

        Called under the pin lock during a pass, never on an idle check. Retain safe stored names when a file
        disappears so its recreation is noticed. Content reads still require the usual checked manuscript handle.
        """
        root, state = self.C.src, self.C.state
        paths = {doc.main for doc in self.docs if tree_part(doc.main, root, state) is not None}
        places = self.places()
        for pin in self.read_pins()[0]:
            if self.doc_by_key(self.pin_doc_key(pin.record)) is None:
                continue
            location = places.pin_file(pin)
            if location is not None:
                paths.add(location.path)
            else:
                file = pin.record.get("file")
                if isinstance(file, str) and tree_part(Path(file), root, state) is not None:
                    paths.add(Path(file))
                # A moved checkout whose pinned source is not there yet: watch it where its stored relative name puts it
                # under this root (ADR-0006), so recreating it there is noticed within a tick, not only on the 60 s pass.
                rel = pin.core.file_rel
                if isinstance(rel, str) and rel and tree_part(root / rel, root, state) is not None:
                    paths.add(root / rel)
        return paths | self.pairs.watched()

    def anchor_stands(self, pin: Pin, lines: Sequence[str]) -> bool:
        """Whether a stored line pin's anchor stands on its stored lines in lines (line_anchors.anchor_stands); False for a
        pin that is not a line pin."""
        match pin.core.place:
            case LineSpan(lo=lo, hi=hi):
                return line_anchors.anchor_stands(pin.core.anchor, lo, hi, lines)
            case Region() | None:
                return False

    def pair_placer(self, key: str) -> Callable[[Pin], PairPlace | None] | None:
        """Where the line pins of the document keyed key stand in its translation pair's other document
        (limn.pins.pairing.service.PairService.placer, with this run's anchor check), or None. May align the pair."""
        return self.pairs.placer(key, self.anchor_stands)

    def pair_facts(self, pins: Sequence[Pin], links: LinkFile | None = None) -> PairsMd | None:
        """What pins.md says of the translation pairs for pins (PairService.md_facts with anchor_stands)."""
        return self.pairs.md_facts(pins, self.anchor_stands, links)

    def pin_reader(self) -> PinReader:
        """Issue saved-record reads without a sync collaborator or any save operations: a keeping reader over the
        run's kept lines (RT.pin_lines), so a stored line is parsed once per run while its text stays the same. Its
        pins are shared with every other reader of the run - a caller reads them and changes nothing in them
        (limn.pins.store.KeptPinReader); a caller that writes what it reads takes pin_store() instead."""
        return KeptPinReader(
            PinFiles(self.C.state),
            self.RT.pin_lock,
            self.parse_record,
            self.parse_trashed,
            self.RT.pin_lines,
        )

    def pin_store(self) -> PinStore:
        """The pin store (limn.pins.store) over the current run arguments - where the composition root wires it.

        Made per call, like the build service's config(), so a test that replaces this application's C is seen at once; the lock is the one
        application-wide RT.pin_lock. The collaborators are looked up at call time: parse_record and parse_trashed read stored
        records into pins, sync_all re-matches their anchors, and pins_md_text renders the result."""
        return PinStore(
            PinFiles(self.C.state),
            self.RT.pin_lock,
            self.parse_record,
            self.parse_trashed,
            self.sync_all,
            self.pin_markdown.pins_md_text,
            self.RT.pin_numbers,
            self.own_write,
        )

    def read_pins(self) -> tuple[list[Pin], list[int]]:
        """The live pins, parsed, and pins.jsonl's broken line numbers, lock-free and not re-synced, for a caller that
        only reads them (pin_reader(): the pins are the run's shared ones)."""
        return self.pin_reader().read_pins()

    def read_dropped(self) -> tuple[list[TrashedPin], list[int]]:
        """The Trash entries, parsed, and the Trash file's broken line numbers, lock-free, for a caller that only reads
        them (pin_reader(): the entries are the run's shared ones)."""
        return self.pin_reader().read_dropped()

    def write_pins(self, pins: list[Pin], bad: list[int] | None = None) -> None:
        """Rewrites pins.jsonl then pins.md; nothing if rendering fails (PinStore.write_pins). Callers hold RT.pin_lock."""
        self.pin_store().write_pins(pins, bad)

    def snapshot_pins(self) -> list[Pin]:
        """Return saved positions and revisions without re-syncing or saving (PinReader.snapshot)."""
        return self.pin_reader().snapshot()

    def public(self, r: Record) -> Json:
        """One record as the API returns it, judged now (PinPlaces.public over a fresh view): what a change response
        carries as its `pin`. A listing asks one PinPlaces value for all its records instead. Never changes r."""
        return self.places().public(r)

    def doc_est_context(self, key: str) -> EstContext | None:
        """What estimation reads of the builds of the document key names (limn.pins.location.lookup.est_context), or None when this
        instance no longer serves that document."""
        D = self.doc_by_key(key)
        return None if D is None else est_context(D, self.build_view)

    def overlaps_by_id(self, pins: Sequence[Pin]) -> dict[int, list[PinOverlap]]:
        """The relationship of every pair of open line pins on the same file, judged now (PinPlaces.overlaps_by_id
        over a fresh view), never stored."""
        return self.places().overlaps_by_id(pins)

    def overlaps_for_range(self, file: str, lo: int, hi: int) -> list[RangeOverlap]:
        """The overlap relationships between a not-yet-saved range of file and that file's open pins at their saved positions
        (limn.pins.location.lookup.overlaps_for_range). Nothing is saved."""
        return locate_overlaps_for_range(file, lo, hi, self.snapshot_pins(), self.pin_locator())

    def init_seq(self) -> None:
        """Raise pins.seq to the largest id on disk when it records none or a lower one (PinStore.init_seq)."""
        self.pin_store().init_seq()

    def _person_name(self, login: str, pins: Sequence[Pin]) -> str:
        """A known person's display name, or the login itself for someone not known: known from people.json and
        from the people on `pins` alone. A transaction passes the pins it read from the file, because the name is
        written into a thread; the people on the run's shared pins (known_people(None)) are not asked."""
        return str((self.known_pin_people(pins).get(login) or {}).get("name") or login)

    def known_pin_people(self, pins: Sequence[Pin] | None = None) -> Mapping[str, Record]:
        """Return known people, optionally including actor facts from the supplied pins."""
        return self.known_people(
            None if pins is None else [actor for pin in pins for actor in people_facts(pin.record)]
        )

    def reachable_pin_people(self, pins: Sequence[Pin]) -> Mapping[str, Record]:
        """Return the people a reply can mention, the actors of the supplied pins among them."""
        return self.reachable_people([actor for pin in pins for actor in people_facts(pin.record)])

    def reachable_record_people(self, records: Sequence[Record]) -> Mapping[str, Record]:
        """Return the people a note can mention, the actors of detached record facts among them."""
        return self.reachable_people([actor for record in records for actor in people_facts(record)])

    def document_facts(self, doc: Doc) -> DocumentFacts:
        """The parsing facts of document doc (limn.runtime.documents.DocumentFacts) with this instance's manuscript root, state
        folder and dpi - made per request like pin_store(), so a test that replaces this application's C is seen at once."""
        return self.build_view.document_facts(doc, self.C.src, self.C.state, self.C.dpi)

    def make_event(
        self,
        typ: EventType,
        pin: Pin,
        actor: Identity,
        to: Iterable[str | None],
        msg: ThreadEntry | None = None,
        text: str | None = None,
    ) -> Json | None:
        """The notice MakeEvent describes: the injected sink receives only completed facts, never a pin."""
        quoted = msg.text if msg is not None else None
        return self.notice_sink(
            PinNotice(
                typ,
                pin.core.id,
                self.pin_doc_key(pin.record),
                actor.get("login", "local"),
                actor.get("name", ""),
                tuple(to),
                pin.core.kind_req,
                msg is not None,
                None if msg is None else msg.id,
                text if text is not None else quoted or "",
            )
        )

    def pair_locate(self, doc: Doc, point: pair_model.PointRequest) -> pair_model.LocateResult:
        """Where one point of doc's build traces to, in today's lines (GET /api/pair-place): the point becomes a pick
        whose box has no width and no height (SyncTeX is asked at that point) and goes the way a pin's location goes
        (PinLocationService.resolve), the build's line record included; the answer is the traced raw lines. A build
        that is gone is BuildGone; a page that build does not have, a picture, a region, a generated file or a file
        outside the manuscript is NoTextHere; NoSourceHere stays so only when SyncTeX names a line there (its lines
        are not in today's manuscript), else it is NoTextHere. A stale pick - the manuscript is newer than the build
        and its lines were not found through the build's own record of what it read - is NoSourceHere: a build without
        that record has its lines used as they are only while the manuscript has not changed since (spec §4)."""
        found = self.document_facts(doc).pick_pages(point.pdf_build)
        if found is None:
            return pair_model.BuildGone()
        pdir, pages = found
        if not 1 <= point.page <= len(pages):
            return pair_model.NoTextHere()
        width, height = pages[point.page - 1]
        x, y = point.x * width, point.y * height
        request = PickRequest(pdir, point.page, (x, y, x, y), (width, height), None, tuple(pages))
        match self.location_service.resolve(doc, request):
            case Picked(stale=True):
                return pair_model.NoSourceHere()
            case Picked(file=file, traced=traced):
                try:
                    rel = file.relative_to(self.C.src).as_posix()
                except ValueError:
                    return pair_model.NoTextHere()
                lo, hi = pair_model.LineNo(traced.raw_lo), pair_model.LineNo(traced.raw_hi)
                return pair_model.Located(pair_model.FileRel(rel), lo, hi)
            case PickUnreadable() | SourceNotNamed():
                return pair_model.SourceUnreadable()
            case PickNoSource():
                if self.location_service.synctex_answers(doc, request):
                    return pair_model.NoSourceHere()
                return pair_model.NoTextHere()
            case (
                PickedElement()
                | PickedRegion()
                | GeneratedFile()
                | GeneratedIndex()
                | GeneratedGlossary()
                | GeneratedCode()
                | SynctexOutside()
            ):
                return pair_model.NoTextHere()

    def pair_printed(
        self, doc: Doc, span: pair_model.Span, lines: Sequence[pair_model.SourceLine]
    ) -> pair_model.PrintResult:
        """Where lines of span print on the build doc has on screen (GET /api/pair-place), as a pin's mark is measured
        (line_boxes): no_build when doc has no build with pages, not_in_build when that build prints no piece of them
        (lines it did not read, a build that kept no record of them, a range past the mark's line cap). The page and
        top are those of the first piece. lines is span's file as the alignment read it: the build measures today's
        file, and when that is not lines the range asked is not the range the alignment placed, so nothing is
        measured (not_in_build) - the check a pin's mark makes of its anchor (line_boxes' LinesHold).

        The boxes and the build named are of one build: the asker takes the build on screen when it is made, so that
        build is read just before and just after; when a rebuild landed in between, the asker is made again, at most
        PRINT_TRIES times, and a build that never held still answers not_in_build. Builds only move on, so a name read
        the same both times is the asker's."""
        facts = self.document_facts(doc)
        asker: BoxesFor | None = None
        build: str | None = None
        for _ in range(PRINT_TRIES):
            before = facts.pick_pages(None)
            asker = self.line_boxes(doc.key)
            after = facts.pick_pages(None)
            if asker is None or before is None or after is None or not after[1]:
                return pair_model.NotPrinted("no_build")
            if before[0] == after[0]:
                build = after[0].name
                break
        if asker is None or build is None:
            return pair_model.NotPrinted("not_in_build")
        expected = tuple(lines)
        pieces = asker(str(self.C.src / span.file), span.lo, span.hi, lambda today: tuple(today) == expected)
        if not pieces:
            return pair_model.NotPrinted("not_in_build")
        boxes = tuple(pair_model.Piece(pair_model.PageNo(page), x, y, w, h) for page, (x, y, w, h) in pieces)
        return pair_model.Printed(boxes[0].page, boxes[0].y, pair_model.BuildName(build), boxes)

    def pair_link_by(self, authority: object, doc: Doc) -> dict[str, str]:
        """Who pressed POST /api/pair-link on doc ({login, name}), once authority is this run's for "pair-link" on doc;
        else 403 invalid_authority (limn.security.access.checked_authority)."""
        checked = checked_authority(
            authority, self.pin_context().authority_scope, "pair-link", document_authority_target(doc)
        )
        return signature(typed_actor(checked))

    def pin_context(self) -> PinContext:
        """The pin services' view of this instance (limn.pins.context.PinContext), made per call like pin_store(), so a
        test that replaces this application's C, patches THREAD_MAX or TRASH_DAYS, or freezes now_str or time.time, is seen at once."""
        return PinContext(
            store=self.pin_store(),
            now=self.now_str,
            epoch=time.time,
            hm=lambda: datetime.now().astimezone().strftime("%H:%M"),
            make_event=self.make_event,
            emit_events=self.emit_events,
            who=who,
            audit=self.http_audit,
            known_people=self.reachable_pin_people,
            note_tags=lambda note, old_note, pins, hints, actor, pid: pin_note_tags(
                note,
                old_note,
                pins,
                hints,
                actor,
                pid,
                self.reachable_record_people,
                self.recent_events,
                time.time,
            ),
            role_of=self.role_of,
            person_name=self._person_name,
            locate=self.record_locator(),
            stamp=lambda r: self.stamp_location(r, self.C.src, self.C.state),
            thread_max=THREAD_MAX,
            trash_days=TRASH_DAYS,
            builds=self.build_view,
            watches_files=self.watches_files,
            refresh_files=self.refresh_files,
            verdict_keys=self.verdict_keys,
            has_pages=self.has_pages,
            counted=self.RT.counted_copies,
            synced=self.RT.pin_copies,
        )

    def render_pins_md(self, pins: Sequence[Pin]) -> None:
        """Rewrites pins.md from pins alone (PinStore.render_md). Callers hold RT.pin_lock."""
        self.pin_store().render_md(pins)
