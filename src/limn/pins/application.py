"""Public pin reads and capability-owned composition values."""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, TypeAlias

from limn.pins.contracts import PinCountQueries, RevisionPinQuery
from limn.pins.location import other_files, tex_blocks, tex_lines, tex_words
from limn.pins.maintenance import PinMaintenance
from limn.pins.model import Pin, Record, is_list, is_object
from limn.pins.pairing.reading_service import LatexParser
from limn.pins.revision import RevisionPin, revision_pin as project_revision_pin

if TYPE_CHECKING:
    from limn.pins.editing.http import EditingRequests
    from limn.pins.location.copies_store import SyncedCopies
    from limn.pins.location.source import TokenCache
    from limn.pins.needs import BuildAnswers, DocumentBoxes, VerdictKeys
    from limn.pins.notice import PinNotice
    from limn.pins.runtime import PinCommands
    from limn.pins.store import PinLines
    from limn.runtime.config import RunConfig
    from limn.runtime.documents import Doc
    from limn.runtime.resources import RuntimeResources
    from limn.security.access import IdentitySource, Principal, Role
    from limn.security.audit import AuditAction
    from limn.web.routes import PinAction, RouteBundle

Json: TypeAlias = dict[str, object]


def _stored_path(stored: str, _record: Record) -> Path:
    """Default locator for isolated projection tests: the stored path as it is. Production supplies the run's
    (limn.pins.location.lookup.recorded_place)."""
    return Path(stored)


def people_facts(record: Record) -> tuple[Json, ...]:
    """Project attribution for collaboration, detaching every actor and discarding other fields."""

    def actor(value: object) -> Json:
        """Copy only the identity facts needed to discover and exclude people."""
        if not is_object(value):
            return {}
        return {key: deepcopy(value[key]) for key in ("login", "name", "pic") if key in value}

    actors = [actor(value) for key, value in record.items() if key == "author" or key.endswith("_by")]
    thread = record.get("thread")
    actors.extend(actor(post.get("by")) for post in (thread if is_list(thread) else ()) if is_object(post))
    return tuple(actors)


def change_token(path: Path, mark_rounds: int = 0) -> str:
    """Return the live-file polling signature "<mtime_ns>:<size>:<inode>", or '0' before any pins were written, with
    ":<mark_rounds>" behind it once there was such a round: the list then answers boxes it went without before.

    The pins file is only ever written by atomic replace, and the new file is created while the old one still holds
    its inode, so two consecutive writes always differ in the inode even when the second lands in the first one's
    timestamp tick with the same size.
    """
    try:
        st = path.stat()
    except OSError:
        return "0"
    token = "%d:%d:%d" % (st.st_mtime_ns, st.st_size, st.st_ino)
    return "%s:%d" % (token, mark_rounds) if mark_rounds else token


# The level of each sectioning command, as translation pair alignment numbers headings: \part 0 ... \subparagraph 6.
HEADING_LEVELS = {"part": 0, "chapter": 1, "section": 2, "subsection": 3, "subsubsection": 4, "paragraph": 5}


def heading_level(line: str) -> int | None:
    """The level of the heading a line of LaTeX code starts (HEADING_LEVELS; \\subparagraph 6), read by the pick
    path's own patterns (tex_lines.SECTION_RE, tex_lines.RUN_IN_HEADING_RE), or None for a line that starts none."""
    sectioning = tex_lines.SECTION_RE.match(line)
    if sectioning is not None:
        return HEADING_LEVELS[sectioning.group(1)]
    if tex_lines.RUN_IN_HEADING_RE.match(line) is not None:
        return 6 if line.lstrip().startswith("\\subparagraph") else 5
    return None


def latex_parser() -> LatexParser:
    """The existing LaTeX line parser (limn.pins.location's tex_blocks, tex_words and other_files) bound for the translation pair reader
    (limn.pins.pairing.reading_service), which may not import it itself."""
    return LatexParser(
        env_spans=tex_blocks.env_spans,
        document_body=tex_blocks.document_body,
        candidate_lines=tex_words.text_candidate_lines,
        input_names_by_line=other_files.input_names_by_line,
        heading_level=heading_level,
        is_item=lambda line: tex_lines.ITEM_RE.match(line) is not None,
        is_comment=tex_lines.is_comment,
    )


@dataclass(frozen=True)
class PinReadView:
    """Read-only pin projections for other capabilities."""

    _read: Callable[[], tuple[list[Pin], list[int]]]
    _snapshot: Callable[[], list[Pin]]
    _document_key: Callable[[Record], str]
    _locate: Callable[[str, Record], Path | None] = _stored_path

    def counts_by_document(self, known: set[str]) -> tuple[dict[str, int], int]:
        """Return open counts by document and the count outside ``known``."""
        counts: dict[str, int] = {}
        for pin in self._read()[0]:
            if pin.state != "open":
                continue
            key = self._document_key(pin.record)
            counts[key] = counts.get(key, 0) + 1
        return counts, sum(count for key, count in counts.items() if key not in known)

    def state_counts(self) -> dict[str, int]:
        """Return viewer counts from saved pin records."""
        states = [pin.state for pin in self._snapshot()]
        return {
            "n_open": states.count("open"),
            "n_done": states.count("done"),
            "n_review": states.count("review"),
        }

    def actors(self, *, refresh: bool = False) -> tuple[Json, ...]:
        """Return only detached actor facts, never source locations or pin workflow data."""
        pins = self._snapshot() if refresh else self._read()[0]
        return tuple(actor for pin in pins for actor in people_facts(pin.record))

    def revision_pin(
        self,
        pin_id: int,
        document_key: str,
        relative: Callable[[Path], str | None],
    ) -> RevisionPin | None:
        """Return one document-bound projection with every stored path placed in the run's registered coordinates
        (the locator assemble_pins binds: limn.pins.location.lookup.recorded_place) - a recorded change by its own
        record, so a moved checkout's change goes where the pin's file does."""
        record = next((pin.record for pin in self._read()[0] if pin.core.id == pin_id), None)
        if record is None or self._document_key(record) != document_key:
            return None

        def resolve(stored: object) -> str | None:
            """Place a stored path as the run registered its root, then let the revision owner name it in its repository."""
            path = self._locate(stored, record) if isinstance(stored, str) else None
            return relative(path) if path is not None else None

        def resolve_pin() -> str | None:
            """Prefer the placed location, retaining a repository-relative historical name after a rename."""
            stored = record.get("file")
            current = resolve(stored)
            return current if current is not None else relative(Path(stored)) if isinstance(stored, str) else None

        projection = project_revision_pin(
            record,
            relative_path=resolve_pin(),
        )
        changes = tuple(
            change._replace(file=resolved)
            for change in projection.changes
            if (resolved := resolve(change.file)) is not None
        )
        return replace(projection, changes=changes)


@dataclass(frozen=True)
class PinStartup:
    """Pin startup operations owned by the capability. learn_record_folders translates, once, the folders the stored
    records were written through under another path to the manuscript (limn.pins.location.lookup.recorded_folders);
    the composition root runs it before any thread starts or the server listens, and a run never learns them again."""

    initialize_sequence: Callable[[], None]
    render_markdown: Callable[[], None]
    maintain: Callable[[], None]
    watch: Callable[[threading.Event], None]
    learn_record_folders: Callable[[], None]


@dataclass(frozen=True)
class PinSubsystem:
    """The pin capability values used by composition."""

    counts: PinCountQueries
    participants: Callable[[bool], Sequence[Json]]
    revision: RevisionPinQuery
    commands: PinCommands
    routes: RouteBundle
    startup: PinStartup
    # The translation pair facts a document entry carries (limn.pins.pairing.service.PairService.brief): memory and
    # the link file only, so a poll can ask it.
    pairs: Callable[[str], dict[str, object] | None]


def assemble_pins(
    *,
    settings: Callable[[], RunConfig],
    resources: Callable[
        [], RuntimeResources[object, object, object, object, object, TokenCache, object, PinLines, object, SyncedCopies]
    ],
    docs: list[Doc],
    builds: BuildAnswers,
    known_people: Callable[[Sequence[Json] | None], Mapping[str, Record]],
    reachable_people: Callable[[Sequence[Json] | None], Mapping[str, Record]],
    notice_sink: Callable[[PinNotice], Json | None],
    emit_events: Callable[[list[Json | None]], None],
    recent_events: Callable[[], Sequence[Json]],
    role_of: Callable[[str], Role],
    audit: Callable[[AuditAction, Json, Json], bool],
    now: Callable[[], str],
    remote_base_for: Callable[[str], str],
    identity_source: Callable[[Principal], IdentitySource],
    verdict_keys: VerdictKeys,
    refresh_watched: Callable[[str], Mapping[str, object]] = lambda key: {},
    document_boxes: DocumentBoxes = lambda doc, by: None,
    mark_rounds: Callable[[], int] = lambda: 0,
) -> PinSubsystem:
    """Assemble pin reads, transactions, routes and startup using explicit deferred collaborators. known_people names the
    people on pins; reachable_people are those of them who may see this run's papers, whom a pin can be handed to or a
    note can mention. refresh_watched brings the
    files of a watched document (by key) up to date - the sync capability's pull and the builds' import, wired by the
    composition root - and reports a figure's local publication before an agent's close of one of its pins is written
    (docs/handbook/api.md §닫을 때 사유 남기기). verdict_keys answers the verdict words a document declares now - the
    document capability's answer, wired by the composition root - which a new verdict pin is checked against.
    document_boxes answers where a document's line ranges print on the build it has on screen - the build capability's
    answer behind its own cache, wired the same way - which the pin listing carries as each line pin's `boxes`
    (docs/adr/0049-pin-marks-follow-the-range.md); without it the listing answers the pins it always answered.
    mark_rounds counts how often the boxes some list went without were all measured since; the change token carries it.
    identity_source names where a request's identity came from (limn.security.access.identity_source bound to the
    instance's identity provider, wired by the composition root), for GET /pins.md's requester line."""
    from limn.pins.location.lookup import NO_RECORDED_FOLDERS, RecordedFolders, recorded_folders, recorded_place
    from limn.pins.runtime import PinCommands

    commands = PinCommands(
        settings,
        resources,
        docs,
        builds,
        known_people,
        reachable_people,
        notice_sink,
        emit_events,
        recent_events,
        role_of,
        audit,
        now,
        identity_source,
        refresh_watched,
        verdict_keys,
        document_boxes,
        latex_parser=latex_parser(),
    )

    # The folders stored records were written through, as startup translated them (learn_record_folders): this run's
    # one answer, an immutable mapping replaced as a whole, so a reader on any thread sees the startup's mapping or
    # (before it ran) none.
    folders: RecordedFolders = NO_RECORDED_FOLDERS

    def learn_record_folders() -> None:
        """Translate the folders of the live and trashed records' paths that rules 1 and 2 of recorded_place cannot
        place, resolving each once, now (recorded_folders); the composition root calls this at startup only. A file
        that cannot be read leaves its records untranslated - they place less, never elsewhere - and startup goes on,
        as it does when pin maintenance cannot read the Trash (the step that owns the file reports it)."""
        nonlocal folders
        config = settings()
        records: list[Record] = []
        reads: tuple[Callable[[], Sequence[Record]], ...] = (
            lambda: [pin.record for pin in commands.read_pins()[0]],
            lambda: [trashed.pin.record for trashed in commands.read_dropped()[0]],
        )
        for read in reads:
            try:
                records.extend(read())
            except OSError:
                continue
        folders = recorded_folders(records, config.src, config.state)

    def locate(stored: str, record: Record) -> Path | None:
        """Place a path pin record `record` stores - its file or a recorded change - for the changes view, in the
        coordinates the run registered (recorded_place): a folder replaced by a symlink after startup does not move it,
        a moved checkout's record is placed by its own file_rel, and a record written through another path to the
        manuscript by the folders startup translated, never by what the tree holds now."""
        config = settings()
        return recorded_place(stored, record, config.src, config.state, folders)

    def render() -> None:
        """Render current pins after acquiring this run's transaction lock. The pins are read as a writer reads them
        (the store's own parse of the file), never from the lines the run's readers keep: what is written to pins.md
        must come from pins.jsonl alone."""
        with resources().pin_lock:
            commands.render_pins_md(commands.pin_store().read_pins()[0])

    def before_lock() -> None:
        """What an upkeep pass reads before it holds the pin lock: where files that are gone went, and the pairs."""
        try:
            commands.look_for_files()
        finally:
            commands.pairs.refresh()

    view = PinReadView(commands.read_pins, commands.snapshot_pins, commands.pin_doc_key, locate)
    maintenance = PinMaintenance(
        commands.pin_store,
        commands.retention_days,
        commands.maintenance_files,
        before_lock=before_lock,
        before_lock_files=commands.pairs.watched,
        due=commands.pairs.lag_due,
        held_back=commands.led_astray,
    )
    startup = PinStartup(commands.init_seq, render, maintenance.run, maintenance.watch, learn_record_folders)
    counts = PinCountQueries(
        view.counts_by_document, view.state_counts, lambda: change_token(settings().pins_jsonl, mark_rounds())
    )
    return PinSubsystem(
        counts,
        lambda refresh: view.actors(refresh=refresh),
        view.revision_pin,
        commands,
        pin_route_bundle(commands, commands.editing_requests, remote_base_for),
        startup,
        commands.pairs.brief,
    )


def pin_route_bundle(
    app: PinCommands,
    editing: EditingRequests,
    remote_base_for: Callable[[str], str],
) -> RouteBundle:
    """Bind all pin-owned reads and mutations without exposing their adapter modules."""
    from limn.pins.claims.routes import actions as claims_actions
    from limn.pins.editing.routes import POST_NEW_PIN, POST_PATH, actions as editing_actions, post as editing_post
    from limn.pins.lifecycle.routes import actions as lifecycle_actions
    from limn.pins.listing.routes import get as listing_get
    from limn.pins.location.routes import POST_PATH as PICK_PATH, get as location_get, post as location_post
    from limn.pins.pairing.routes import PAIR_LINK_PATH, get as pairing_get, post as pairing_post
    from limn.pins.trash.routes import actions as trash_actions, other_posts as trash_posts
    from limn.web.routes import PostDocRequest, PostDocRoute, RouteBundle

    actions: dict[str, PinAction] = {}
    for group in (lifecycle_actions(app), claims_actions(app), editing_actions(editing), trash_actions(app)):
        for name, action in group.items():
            if name in actions:
                raise ValueError("duplicate pin action route: %s" % name)
            actions[name] = action

    # Named, not lambdas: the checker cannot type a lambda's request here.
    def pick(request: PostDocRequest) -> tuple[dict[str, object], int]:
        """POST /api/pick: the place a drag names, in the run's document."""
        return location_post(request, app)

    def new_pin(request: PostDocRequest) -> tuple[dict[str, object], int]:
        """POST /api/pin through the run's editing requests."""
        return editing_post(request, editing)

    def pair_link(request: PostDocRequest) -> tuple[dict[str, object], int]:
        """POST /api/pair-link through the run's pair service."""
        return pairing_post(request, app.pairs)

    return RouteBundle(
        get=(
            lambda request: listing_get(request, app, remote_base_for),
            lambda request: location_get(request, app),
            lambda request: pairing_get(request, app.pairs, app.document_facts),
        ),
        post_documents=(
            PostDocRoute(PICK_PATH, pick),
            PostDocRoute(POST_PATH, new_pin, new_pin=POST_NEW_PIN),
            PostDocRoute(PAIR_LINK_PATH, pair_link),
        ),
        pin_actions=actions,
        other_posts=trash_posts(app),
    )
