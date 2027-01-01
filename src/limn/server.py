#!/usr/bin/env python3
"""Limn — a local viewer that maps a dragged region of a manuscript PDF back to .tex or .typ line numbers.

The goal is to hand an agent a "file:line-range" instead of a screenshot. A single
image runs 1-2 thousand tokens, while a line range is a few dozen, and more
importantly the agent can read and fix the line directly - a screenshot forces a
round trip just to relocate it.

For LaTeX, reverse mapping pits two paths against each other **on equal footing**. A SyncTeX
coordinate lookup is the primary path, and recovering the characters inside the
selected region from the source text is the secondary one. Treating either as a
conditional fallback leaves no way to catch SyncTeX being silently wrong - this
actually happens inside minipage/tabular (e.g. Nomenclature).

The server binds 127.0.0.1 by default and external exposure is handled by tailscale
serve. Who a request is comes from an identity provider (--auth): `tailscale` (the
default - the Tailscale-User-Login/Name/Profile-Pic headers tailscale serve adds,
trusted from a loopback peer only), `local` (a single user on their own machine) or
`trusted-proxy` (headers set by an authenticating reverse proxy). Agents authenticate
with API tokens (`limn token create`), and people.json roles decide what a person may
change. Binding anything but loopback requires `trusted-proxy` or an explicit
--i-know-this-is-insecure (docs/adr/0002-access-control.md, SECURITY.md).

Python 3.10 standard library only.
"""

import argparse
import os
import signal
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import ClassVar, TypeAlias

if __package__ in (None, ""):
    # Run as a file (python .../limn/server.py, how instances start): make the sibling modules importable as limn.*.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
# Capability implementations assemble their own routes; this entrypoint only wires what the run supplies.
from limn.administration import (
    doc_awaiting_map_line,
    doc_start_line,
    docs_of,
    earlier_lines,
    pick_documents,
    refresh_installed_skills,
    run_doc_builds,
    run_pairs,
    served_files,
    startup_claims,
    viewer_update_routes,
)
from limn.builds import (
    BuildMapCache,
    BuildSubsystem,
    PageFolderCache,
    TexContainers,
    assemble_builds,
    start_office,
    start_tex,
)
from limn.collaboration import CollaborationSubsystem, assemble_collaboration
from limn.documents import DocumentsSubsystem, HomeSummary, MetaSettings, assemble_documents
from limn.pins import (
    PinLines,
    PinSubsystem,
    SyncedCopies,
    TokenCache,
    assemble_pins,
    entry_marks,
    pin_tally,
    range_boxes,
)
from limn.platform.build_turns import BuildTurns, no_turns
from limn.platform.files import FolderHold, HeldElsewhere, hold_exclusively, hold_root, vendor_file as find_vendor_file
from limn.platform.git import git as _git, git_until
from limn.platform.lasting_output import lasting_output
from limn.platform.process import end_running
from limn.platform.readiness import start_readiness
from limn.platform.spare_memory import return_spare_memory
from limn.platform.tailnet import read_directory as read_tailnet_directory
from limn.platform.utf8_mode import enter_utf8_mode
from limn.revisions import (
    RevisionJobs,
    RevisionSubsystem,
    ScopeCache,
    assemble_revisions,
)
from limn.runtime import documents as runtime_documents, startup
from limn.runtime.activity import RequestActivity, StatusReporter
from limn.runtime.args import ServeOptions, serve_parser
from limn.runtime.config import AccessOptions, RunConfig
from limn.runtime.documents import DEFAULT_DOC_KEY, Doc
from limn.runtime.home_launch import HomeLaunch
from limn.runtime.home_start import way_in
from limn.runtime.paths import SERVE_LOCK_FILE
from limn.runtime.resources import RuntimeResources
from limn.runtime.startup import APP_NAME as APP_NAME, StartupRefused, app_version as app_version
from limn.runtime.state_copy import copy_state
from limn.security import access, routes as access_routes
from limn.security.access import (
    file_present,
    hdr_text as hdr_text,
)
from limn.security.application import SecurityApplication
from limn.security.audit import audit_action
from limn.security.http import AccessFacts, AccessWiring, TailnetDirectoryView, tailnet_rows
from limn.sync import MAIN, Confined, Followed, PullShare, SyncContext, SyncSubsystem, SyncWatch, assemble_sync, confine
from limn.viewer import (
    ServedViewer,
    assemble_viewer,
    default_pdfjs_dir as default_pdfjs_dir,
    read_viewer as read_viewer,
    serve_viewer as serve_viewer,
)
from limn.web.app import DocumentSelector, RouteRegistry, WebApplication
from limn.web.connections import BoundedServer, BoundedServer6, FatalConnectionStart
from limn.web.errors import HTTPError as HTTPError
from limn.web.handler import Handler as WebHandler, Server, Server6
from limn.web.home_handler import HomeCalls, HomeChildHandler
from limn.web.routes import merge_routes
from limn.web.unix_listener import UnixServer

DEFAULT_ENVS = "figure,table,algorithm,equation,align,itemize,enumerate,minipage"

RunResources: TypeAlias = RuntimeResources[
    ServedViewer,
    ScopeCache,
    RevisionJobs,
    PullShare,
    SyncWatch,
    TokenCache,
    BuildMapCache,
    PinLines,
    PageFolderCache,
    SyncedCopies,
]


def new_runtime(viewer: ServedViewer) -> RunResources:
    """A process's resources, all fresh: new locks, empty caches and registries, no threads, serving viewer."""
    return RuntimeResources(
        viewer,
        ScopeCache(),
        RevisionJobs(),
        PullShare(),
        SyncWatch(),
        TokenCache(),
        BuildMapCache(),
        PinLines(),
        PageFolderCache(),
        SyncedCopies(),
        SyncedCopies(versions=SyncedCopies.COUNTED_VERSIONS),
    )


# ---------------------------------------------------------------- HTTP handler wiring (the handler is limn/web/handler.py)


class Handler(WebHandler):
    """Base handler for a server copy; each listener binds its own subclass to one application."""

    app: ClassVar[WebApplication]


# ---------------------------------------------------------------- Entry point


def build_arg_parser() -> argparse.ArgumentParser:
    """The `limn serve` argument parser (limn.runtime.args) with this server's one-line description, version and --float-envs
    default. The environment default of --agent-token-file is read here, i.e. at startup in main()."""
    return serve_parser((__doc__ or "limn serve").splitlines()[0], "%s %s" % (APP_NAME, app_version()), DEFAULT_ENVS)


def parsed_options(argv: Sequence[str] | None = None) -> ServeOptions:
    """The options of a `limn serve` command line (this process's own without argv). A wrong one ends the process with
    argparse's message."""
    return build_arg_parser().parse_args(argv, ServeOptions(DEFAULT_ENVS))


@dataclass(frozen=True)
class RunStart:
    """A command line configure_run lets start: its run settings and the --doc documents over their paths (None
    without --doc: prepare() makes the single document)."""

    config: RunConfig
    docs: list[Doc] | None


def claims_of(
    a: ServeOptions, src: Path, served: list[tuple[str, Path]], access_opts: AccessOptions
) -> StartupRefused | None:
    """Judge the repository's document claims for a server of its own and print what they say, or refuse the start."""
    claims = startup_claims(src, served, a, access_opts.public_hosts, access_opts.auth == "tailscale")
    for line in claims.warnings:
        print(line, file=sys.stderr)
    if claims.refusal is not None:
        return StartupRefused(claims.refusal, claims.status)
    for line in claims.notes:
        print(line)
    return None


def configure_run(
    a: ServeOptions, access_opts: AccessOptions, home: HomeLaunch | None = None
) -> RunStart | StartupRefused:
    """The run settings of the arguments, with the access options the access step decided, in the order that decides
    which refusal a bad command line gets: the manuscript, the documents (--doc) or the main file, the repository's
    document claims (limn.administration.startup_claims: refused when another instance claims a document, a claims
    file that cannot be used warned about on stderr; docs/adr/0058-document-claims.md), the state folder
    (refused when no answer can tell its name, when it holds a served document or when it cannot be made, warned about on
    stderr when it lies inside the manuscript, and created here, before the label and accent are checked), the figure documents' build commands (--doc-build, judged against
    the manuscript tree and that state folder), the translation pairs (--pair, judged against the documents), build
    settings, the port, access lists, the label and accent. Under a home (docs/handbook/home.md) the claims are not asked
    again, since the home judged them for its own address, and the port is the home's. The manuscript is then named
    without links, settled there for the life of the process (hold_root), and refused when it has a link. The rules are limn.runtime.startup's and
    limn.administration.serve_documents'; this applies their answers and makes the --doc documents once the paths are
    known.
    """
    src = Path(a.manuscript).expanduser().resolve()
    if home is not None and src != Path(a.manuscript):  # a link came after the home had looked
        return StartupRefused("the manuscript folder %s leads elsewhere: %s" % (a.manuscript, src))
    if home is not None:  # before anything of the manuscript is read
        hold_root(src)
    picked = pick_documents(src, a.doc, a.main, a.doc_build)
    if isinstance(picked, StartupRefused):
        return picked
    served = served_files(picked)
    if home is None and (claimed := claims_of(a, src, served, access_opts)) is not None:
        return claimed
    state = startup.state_dir(a.state_dir, src, startup.data_home(os.environ))
    if (unnamed := startup.name_refusal("the state folder", state)) is not None:
        return unnamed
    placed = startup.state_placement(state, src, [file for _key, file in served])
    if isinstance(placed, StartupRefused):
        return placed
    if isinstance(placed, startup.StateInManuscript):
        print(placed.warning(), file=sys.stderr)
    try:
        state.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        return startup.state_refusal(state, error)
    match run_doc_builds(a.doc_build, picked.docs, src, state):
        case StartupRefused() as refused:
            return refused
        case dict() as builds:
            pass
    match run_pairs(a.pair, picked.docs):
        case StartupRefused() as refused:
            return refused
        case tuple() as pairs:
            pass
    port = home.port if home is not None else a.port or startup.free_port()
    if isinstance(port, StartupRefused):
        return port
    repo = startup.git_remote_url(src)
    label = startup.run_label(a.label, src, repo)
    if isinstance(label, StartupRefused):
        return label
    accent = startup.run_accent(a.accent, label)
    if isinstance(accent, StartupRefused):
        return accent
    config = RunConfig(
        src=src,
        main=picked.main,
        state=state,
        port=port,
        max_connections=a.max_connections,
        dpi=a.dpi,
        envs=tuple(e.strip() for e in a.float_envs.split(",") if e.strip()),
        timeout=a.build_timeout,
        allow=frozenset(x.strip() for x in a.allow.split(",") if x.strip()),
        origin_check=not a.no_origin_check,
        git_pull=a.git_pull,
        pdfjs_dir=Path(a.pdfjs_dir).expanduser().resolve() if a.pdfjs_dir else default_pdfjs_dir(),
        label=label,
        accent=accent,
        repo=repo,
        access=access_opts,
        ui_lang=a.ui_lang,
        pairs=pairs,
        base="" if home is None else home.base,
        home=home,
    )
    return RunStart(config, docs_of(picked.docs, config.paths, builds) if picked.docs else None)


@dataclass
class RunEnvironment:
    """Configuration and resources read by one assembled run's deferred bindings."""

    C: RunConfig
    RT: RunResources
    docs: list[Doc] = field(default_factory=list)
    confined: Confined | None = None  # what no pull of a home's paper may lead elsewhere; prepare() settles it


@dataclass(frozen=True)
class ServerAssembly:
    """Capability results and the concrete HTTP application owned by one run."""

    environment: RunEnvironment
    pins: PinSubsystem
    builds: BuildSubsystem
    collaboration: CollaborationSubsystem
    documents: DocumentsSubsystem
    revisions: RevisionSubsystem
    sync: SyncSubsystem
    security: SecurityApplication
    web: WebApplication


def timestamp() -> str:
    """Return the local wall-clock timestamp stored on build and pin actions."""
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")


def assemble_application(config: RunConfig, runtime: RunResources) -> ServerAssembly:
    """Wire the capabilities and a fresh request clock for this run without reading or writing application files."""
    environment = RunEnvironment(config, runtime)

    def settings() -> RunConfig:
        """Read the settings bound to this run."""
        return environment.C

    def resources() -> RunResources:
        """Read the resources owned by this run."""
        return environment.RT

    docs = environment.docs
    sync: SyncSubsystem
    collaboration: CollaborationSubsystem
    security: SecurityApplication
    documents_subsystem: DocumentsSubsystem
    builds = assemble_builds(
        settings,
        lambda: sync.service.checkout(),
        lambda: docs,
        timestamp,
        maps=lambda: resources().figure_maps,
        pages=lambda: resources().page_folders,
        figure_shown=lambda: pins.commands.refresh_pins_md(),
        marks=lambda doc, file, built, now, pdf, pages, names, line_boxes, built_lines: range_boxes(
            doc,
            file,
            built,
            now,
            pdf,
            pages,
            names,
            line_boxes,
            built_lines,
            geometry_cache=pins.commands.geometry,
            page_words=pins.commands.page_words,
            traced_pages=pins.commands.traced_pages,
        ),
        entry_marks=lambda references, pdf, pages: entry_marks(
            references, pdf, pages, geometry_cache=pins.commands.geometry
        ),
        remember_geometry=lambda pdf, report: pins.commands.geometry.remember(pdf, report),
        rebuild_asked=lambda: resources().pull_share.ask(),
        turn=no_turns if config.home is None else BuildTurns(config.home.turns_folder, config.home.turns).turn,
        sealed=config.home is not None,
    )
    pins = assemble_pins(
        settings=settings,
        resources=resources,
        docs=docs,
        builds=builds.pins,
        known_people=lambda records: collaboration.people.known(records),
        reachable_people=lambda records: collaboration.people.reachable(records),
        notice_sink=lambda notice: collaboration.notices.make_event(notice),
        emit_events=lambda events: collaboration.notices.emit_events(events),
        recent_events=lambda: [dict(row) for row in collaboration.notices.read()[0]],
        role_of=lambda login: security.role_of(login),
        audit=lambda action, by, details: security.http_audit(action, by, details),
        now=timestamp,
        remote_base_for=lambda host: (
            access.remote_base_for(host, settings().access.public_hosts, settings().port) + settings().base
        ),
        identity_source=lambda principal: access.identity_source(principal, settings().provider),
        verdict_keys=lambda doc: documents_subsystem.verdict_keys(doc),
        refresh_watched=lambda key: sync.service.refresh_watched(key),
        document_boxes=builds.boxes,
        mark_rounds=builds.mark_rounds,
    )
    collaboration = assemble_collaboration(
        state=lambda: settings().access_dir,
        people_file=lambda: settings().people_file,
        people_lock=lambda: resources().people_lock,
        seen=lambda: resources().people_seen,
        warning=lambda: resources().people_warning,
        participants=pins.participants,
        roles=lambda: security.people_roles(),
        row_admits=lambda login: security.row_admits(login),
        sees=lambda login: security.shows_this_run_to(login),
        events_path=lambda: settings().events_file,
        events_lock=lambda: resources().events_lock,
        clock=lambda: time.time(),
        stamp=lambda: pins.commands.now_str(),
        docs=lambda: docs,
    )
    security = SecurityApplication(settings, resources, collaboration.people.load)
    sync = assemble_sync(
        lambda: SyncContext(
            manuscript=settings().src,
            enabled=settings().git_pull,
            docs=docs,
            share=resources().pull_share,
            watch=resources().sync_watch,
            start_build=builds.commands.build_async,
            command_due=builds.commands.command_due,
            worth_building=builds.commands.worth_building,
            last_failed=builds.last_failed,
            built_head=builds.published_head,
            refresh_now=builds.commands.refresh_now,
            git=_git,
            git_until=git_until,
            writing=resources().writing_checkout,
            build_timeout=settings().timeout,
            followed=followed_branch(settings()),
            confined=environment.confined,
        )
    )
    documents_subsystem = assemble_documents(
        settings=lambda: MetaSettings(
            state=settings().state,
            pins_md=settings().pins_md,
            label=settings().label,
            accent=settings().accent,
            repo=settings().repo,
            dpi=settings().dpi,
        ),
        docs=docs,
        sync_status=sync.service.status,
        pins=pins.counts,
        events_since=collaboration.notices.since,
        now=lambda: time.time(),
        builds=builds.documents,
        pair_of=pins.pairs,
        keep_counted=lambda path, mtime, lines: resources().counted_copies.put(path, mtime, lines),
    )
    revisions = assemble_revisions(
        timeout=lambda: settings().timeout,
        pins=pins.revision,
        cache=lambda: resources().scope_cache,
        jobs=lambda: resources().revision_jobs,
        history_files=builds.revisions.history_files,
        overlay=builds.revisions.overlay,
        history_apart=builds.revisions.history_apart,
        asked_engine=builds.asked_engine,
    )
    viewer = assemble_viewer(settings, lambda: resources().viewer)

    def people_scope() -> access.AuthorityScope:
        """The people store: its process lock owns it, and its folder names it."""
        return access.AuthorityScope(resources().people_lock, str(settings().access_dir.resolve()))

    def access_facts() -> AccessFacts:
        """The access flag with its stamp."""
        read = security.access_file()
        return AccessFacts(read.managed, read.at, read.by)

    def tailnet_directory(members: frozenset[str]) -> TailnetDirectoryView:
        """The tailnet people who are not members yet, as the screen's rows; partial, and why when there are none."""
        read = read_tailnet_directory(time.time(), resources().tailnet_cache)
        rows = tailnet_rows(read.users, members)
        return TailnetDirectoryView(rows, read.partial, read.reason)

    def authorize_member_change(authority: object, operation: str) -> None:
        """Refuse anything but an authority minted at the HTTP boundary for this member operation on this instance."""
        if type(authority) is not access.PostAuthority:
            raise HTTPError(403, "요청 권한이 올바르지 않습니다.", reason="invalid_authority")
        access.require_authority(authority, people_scope(), operation, None)

    def admitted_without_people(authority: object) -> bool:
        """Does admission let the principal that pressed in whatever people.json says? Decided here, where the
        principal is known and the auth mode need not be guessed (access.admitted_without_people)."""
        if type(authority) is not access.PostAuthority:
            raise HTTPError(403, "요청 권한이 올바르지 않습니다.", reason="invalid_authority")
        return access.admitted_without_people(authority.principal)

    def principal_admitted_without_people(principal: object) -> bool:
        """The same question about a read's own principal, which GET /api/access needs to say before the press whether
        turning management off would shut the reader out. A GET carries a principal and no authority, so the type is
        checked here too, where access.Principal lives."""
        if type(principal) is not access.Principal:
            raise HTTPError(403, "요청 권한이 올바르지 않습니다.", reason="invalid_authority")
        return access.admitted_without_people(principal)

    access_wiring = AccessWiring(
        settings,
        authorize_member_change,
        admitted_without_people,
        principal_admitted_without_people,
        lambda text: print(text, file=sys.stderr),
        access_facts,
        security.member_rows,
        tailnet_directory,
        lambda action, by, details: security.http_audit(audit_action(action), dict(by), dict(details)),
        time.time,
    )
    activity = RequestActivity()
    routes = merge_routes(
        viewer_update_routes(settings, activity, app_version, authorize_member_change),
        viewer.routes,
        builds.routes,
        revisions.routes,
        documents_subsystem.routes,
        collaboration.routes,
        pins.routes,
        access_routes.routes(access_wiring),
    )

    def authority_scope(operation: str) -> access.AuthorityScope:
        """Select the effect owner whose resources authorize this operation."""
        if operation in ("rebuild", "hold"):
            return builds.commands.authority_scope
        if operation == "revision-build":
            return revisions.requests.authority_scope
        if operation in access.MEMBER_OPERATIONS.values() or operation in access.UPDATE_OPERATIONS.values():
            return people_scope()  # not the pin store the fall-through below would authorize a member change against
        return pins.commands.pin_context().authority_scope

    web = WebApplication(
        settings,
        security.guards(lambda: docs, authority_scope, pins.commands.retention_days),
        DocumentSelector(
            lambda key, hint: runtime_documents.request_doc(docs, settings().src, key, hint, builds.source_reads)
        ),
        RouteRegistry(routes),
        collaboration.people,
        lambda: resources().viewer.messages,
        hdr_text,
        routes.policies,
        activity,
    )
    return ServerAssembly(environment, pins, builds, collaboration, documents_subsystem, revisions, sync, security, web)


def followed_branch(config: RunConfig) -> Followed:
    """The branch the remote watch fast-forwards: the one a home's own checkout follows, else main."""
    branch = None if config.home is None else config.home.pull_branch
    return MAIN if branch is None else Followed("refs/heads/" + branch)


def single_document(config: RunConfig) -> Doc:
    """The one document of a run without --doc, over the run's own paths."""
    return Doc(DEFAULT_DOC_KEY, "본문", legacy=True, paths=config.paths)


def prepare(app: ServerAssembly, documents: list[Doc] | None, no_build: bool) -> StartupRefused | None:
    """Initialize pin files, builds and watches before rendering markdown and tightening state permissions. What a
    killed run left half written goes first, while this run has no other thread (startup.drop_unfinished_writes). The
    watches are the file-document watch (with --doc), the manuscript watch, the remote watch (with --git-pull) and the
    pin upkeep. The pin records' folders written through another path to the manuscript are translated right after
    the pin sequence, before the first thread starts and long before the server listens
    (limn.pins.location.lookup.recorded_folders). A figure document with a build command whose map is not there yet
    (a fresh clone) gets a note under its startup line (doc_awaiting_map_line). The single document's first build is
    waited for, and refuses the start when it fails, except under a home: its list shows the build, and the reason. Under
    a home a document that was registered elsewhere than in the settled manuscript refuses the start, before anything of
    it is read."""
    environment = app.environment
    wait = not documents and environment.C.home is None
    environment.docs[:] = documents or [single_document(environment.C)]
    if environment.C.home is not None:
        # A link may have come after the folder was settled, and be gone by now: what was registered meanwhile tells.
        if not all(doc.registered_in(environment.C.src) for doc in environment.docs):
            return StartupRefused("the manuscript folder %s led elsewhere during the start" % environment.C.src)
        places = tuple(path for doc in environment.docs for path in (doc.src, doc.main))
        environment.confined = confine(environment.C.src, places)
    # Before any build can start: the locks each document's writers hold fence the state folder when the run stops
    # (RuntimeResources.stop), even when a later step of this startup fails.
    environment.RT.write_fences.extend(fence for doc in environment.docs for fence in doc.write_fences())
    startup.drop_unfinished_writes(environment.C.state, [environment.C.state, *(doc.dir for doc in environment.docs)])
    app.pins.startup.initialize_sequence()
    app.pins.startup.learn_record_folders()
    for doc in environment.docs:
        awaiting_map = doc.runs_build_command and not doc.main.is_file()  # before its startup build can write it
        result = app.builds.commands.initialize(doc, no_build, wait=wait)
        if wait and result.refusal is not None:
            return result.refusal
        if documents:
            print(doc_start_line(doc.key, doc.kind, doc.rel_path(), result.started))
            if awaiting_map:
                print(doc_awaiting_map_line(doc.key, doc.rel_path()))
    if documents:
        environment.RT.start_thread(app.builds.commands.watch, environment.RT.stopping)
    # The manuscript watch runs for every run, with or without --doc: a poll of any run asks for manuscript mtimes.
    environment.RT.start_thread(app.builds.commands.watch_sources, environment.RT.stopping)
    if environment.C.git_pull:
        environment.RT.start_thread(app.sync.service.watch, environment.RT.stopping)
    app.pins.startup.maintain()
    environment.RT.start_thread(app.pins.startup.watch, environment.RT.stopping)
    startup.tighten_state_perms(environment.C.people_file)
    return None


def report(app: ServerAssembly, documents: list[Doc] | None) -> None:
    """Print the configured run summary after startup preparation succeeds."""
    config = app.environment.C
    pdfjs = config.pdfjs_dir or default_pdfjs_dir()
    pdfjs_found = all(find_vendor_file(pdfjs, name, (".mjs",)) for name in ("pdf.min.mjs", "pdf.worker.min.mjs"))
    access_lines = startup.access_log_lines(
        config.access,
        len(app.security.current_tokens()),
        file_present(config.access.agent_token_file),
        app.security.managed_access(),
        config.allow,
    )
    for line in startup.summary_lines(config, bool(documents), access_lines, pdfjs_found):
        print(line)
    for line in earlier_lines(config.state, config.src, startup.data_home(os.environ)):
        print(line)
    sys.stdout.flush()


def listen_for_home(app: ServerAssembly, home: HomeLaunch) -> Server | StartupRefused:
    """Listen on the socket of a paper server under home, for people's requests and for the home's own."""
    config, runtime = app.environment.C, app.environment.RT
    summary = HomeSummary(
        config.src,
        config.state,
        config.dpi,
        app.documents.views.docs,
        app.builds.documents,
        app.sync.service.status,
        lambda: pin_tally(app.pins.commands.read_pins()[0]),
        home.pull_branch is not None,
    )

    def snapshot(to: Path) -> None:
        """Copy the state folder to `to` while no pin and no notice is written."""
        with runtime.pin_lock, runtime.events_lock:
            copy_state(config.state, to)

    calls = HomeCalls(home.key, summary, snapshot)
    try:
        return UnixServer(home.socket, type("HomeRunHandler", (HomeChildHandler,), {"app": app.web, "calls": calls}))
    except OSError as error:
        return StartupRefused("limn serve: cannot listen on the socket %s: %s" % (home.socket, error))


def listen(app: WebApplication) -> Server | StartupRefused:
    """Bind the legacy listener unless a cap selects bounded admission; keep the existing port refusal."""
    config = app.settings()
    handler = type("RunHandler", (Handler,), {"app": app})
    try:
        if config.max_connections is None:
            return (Server6 if ":" in config.access.bind else Server)((config.access.bind, config.port), handler)
        listener = BoundedServer6 if ":" in config.access.bind else BoundedServer
        return listener((config.access.bind, config.port), handler, max_connections=config.max_connections)
    except OSError as error:
        return startup.listen_refusal(config.access.bind, config.port, error)


def listen_on_free_port(app: ServerAssembly) -> Server | StartupRefused:
    """Listen for a run without --port. Its port was free when the run began (configure_run), but another server may
    have opened it during the first build: then take the next free one, and draw pins.md again first, whose addresses
    would send an agent to that server. With no free port left the refusal is the one of the last port tried;
    listening that fails for another reason is refused at once."""
    result = listen(app.web)
    match result:
        case startup.PortTaken():
            match startup.free_port(app.environment.C.port + 1):
                case int() as port:
                    app.environment.C = replace(app.environment.C, port=port)
                    app.pins.startup.maintain()
                    return listen_on_free_port(app)
                case StartupRefused():
                    pass
        case StartupRefused() | Server():
            pass
    return result


@dataclass(frozen=True)
class StartedServer:
    """One listening socket and the application whose runtime must stop when that socket closes."""

    server: Server
    app: WebApplication
    runtime: RunResources


def hold_state(state: Path) -> FolderHold | StartupRefused:
    """This process's hold on the state folder (its lock file, limn.runtime.paths.SERVE_LOCK_FILE), or the refusal to
    start when another run holds it: two servers writing one folder each rewrite pins.jsonl from what they read and
    lose the other's pins (docs/handbook/operations.md §상태 파일 배치). The refusal's status is 1, so a service manager
    restarts into it - a restart whose old process is still ending gets the folder on a later try. Makes the folder
    when it is not there; one that cannot be made or written refuses too."""
    lock = state / SERVE_LOCK_FILE
    try:
        state.mkdir(parents=True, exist_ok=True)
        held = hold_exclusively(lock)
    except OSError as error:
        return startup.state_refusal(state, error)
    match held:
        case FolderHold() as hold:
            return hold
        case HeldElsewhere():
            return StartupRefused(
                "another limn serve is using the state folder %s (it holds %s); stop that server, or give this one "
                "another --state-dir" % (state, lock.name)
            )


def open_listener(app: ServerAssembly, home: HomeLaunch | None, chosen_port: bool) -> Server | StartupRefused:
    """Listen where this run is reached: on the home's socket, on the port the command line chose, or on a free one."""
    if home is not None:
        return listen_for_home(app, home)
    return listen(app.web) if chosen_port else listen_on_free_port(app)


def start(a: ServeOptions) -> StartedServer | StartupRefused:
    """Every startup step, in order, until one refuses: the access options (limn.runtime.startup.access_options: main() stops
    before any build, so a misconfigured unit fails fast), the --port probe, the run settings and documents,
    the capability assembly with its resources and served viewer, the LaTeX tools (--tex, limn.builds.start_tex)
    and those for HWP and Word documents (limn.builds.start_office), the store and builds, the listening server, then the
    summary, which names the port it listens on. Only a run with a systemd notification address publishes activity from
    that listener.
    A refusal or failure after creating the application stops any watch threads it began, and a signal that ends the
    process meanwhile lets their writes end first (_end_serving). With --home (docs/handbook/home.md) the launch file
    gives the access options, the port and the socket to listen on, and the end of the home ends this process from here on."""
    way = way_in(a, ServeOptions(DEFAULT_ENVS))
    if isinstance(way, StartupRefused):
        return way
    if a.port:
        refused = startup.probe_port(way.access.bind, a.port)
        if refused is not None:
            return refused
    run = configure_run(a, way.access, way.home)
    if isinstance(run, StartupRefused):
        return run
    match hold_state(run.config.state):
        case StartupRefused() as refused:
            return refused
        case FolderHold() as hold:
            pass
    try:
        app = assemble_application(
            run.config,
            new_runtime(
                serve_viewer(read_viewer(), run.config.label, run.config.accent, run.config.ui_lang, run.config.base)
            ),
        )
    except BaseException:
        hold.release()
        raise
    app.environment.RT.folder_holds.append(hold)
    # From here on, before the first pull, whose files a stop must not leave half written.
    for name in (signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(name) is _end_tools:
            signal.signal(name, _end_serving(app.web.activity, app.environment.RT))
    try:
        served = run.docs or [single_document(run.config)]
        latex = [doc.build for doc in served if doc.kind == "tex"]
        sealed = way.home is not None  # a home's papers are built where no other paper and no token can be read
        match start_tex(a.tex, a.tex_image or None, run.config.state, latex, sealed=sealed):
            case StartupRefused() as refused:
                app.environment.RT.stop()
                return refused
            case None:
                pass
            case TexContainers() as containers:
                app.environment.RT.closers.append(containers.close)
        match start_office([doc.kind for doc in served], run.config.state, sealed=sealed):
            case StartupRefused() as refused:
                app.environment.RT.stop()
                return refused
            case None:
                pass
            case TexContainers() as reading:
                app.environment.RT.closers.append(reading.close)
        prepared = prepare(app, run.docs, a.no_build)
        if prepared is not None:
            app.environment.RT.stop()
            return prepared
        result = open_listener(app, way.home, bool(a.port))
        if isinstance(result, StartupRefused):
            app.environment.RT.stop()
            return result
        report(app, run.docs)
        if address := os.environ.get("NOTIFY_SOCKET"):
            result.report_activity = StatusReporter(
                address,
                app.web.activity,
                lambda: (
                    any(doc.lock.locked() for doc in app.environment.docs) or app.environment.RT.revision_jobs.busy()
                ),
            )
            if name := os.environ.get("LIMN_READINESS_INSTANCE"):
                try:
                    result.readiness = start_readiness(name, result.server_port)
                except (OSError, ValueError):
                    print("warning: managed version checks unavailable", file=sys.stderr)
        return StartedServer(result, app.web, app.environment.RT)
    except BaseException:
        app.environment.RT.stop()
        raise


def _terminate(_signum: int, _frame: object) -> None:
    """Let a managed stop unwind through normal listener and runtime cleanup."""
    raise SystemExit(0)


def _end_tools(signum: int, _frame: object) -> None:
    """End the tools of running builds, which the signal does not reach, and then this process as the signal does."""
    end_running()
    signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)


def _finish_requests(activity: RequestActivity, runtime: RunResources) -> None:
    """Let the pin write in progress end with its notice and start no other, then let what was written be answered, and
    let a pull that is writing the manuscript's files leave them whole."""
    runtime.finish_pin_write()
    activity.wait_answered()
    runtime.finish_merge()


def _end_serving(activity: RequestActivity, runtime: RunResources) -> Callable[[int, object], None]:
    """What a signal does once a run has its resources, while it starts too: _end_tools, after the pin write in progress
    has ended with its notice and its answer, and a pull with whole files (_finish_requests). The same signal again ends
    the process at once."""

    def end(signum: int, frame: object) -> None:
        """Let the write end, then end as the signal does."""
        signal.signal(signum, signal.SIG_DFL)
        end_running()
        _finish_requests(activity, runtime)
        _end_tools(signum, frame)

    return end


@lasting_output()
def serve(args: ServeOptions, listening: Callable[[int], None]) -> None:
    """The composition root: start() creates the application, prepares its documents, pin store and builds, starts the
    watch threads and opens the server. Then call listening with the server's port and serve until stopped. At the end
    close the listening socket and stop the application's watch threads, even if socket closure fails, and let the pin
    write in progress end with its notice and its answer. A serving error
    retains priority over cleanup errors; secondary cleanup errors are warned on stderr. Explicit fatal connection
    failures stay nonzero even if warning output fails.
    What it prints meanwhile may be lost without harm (limn.platform.lasting_output), and the memory it is done with goes
    back to the system (limn.platform.spare_memory).
    The one place the process exits on a refused start: its message on stderr, its status (1, or its own)."""
    return_spare_memory()
    started = start(args)
    if isinstance(started, StartupRefused):
        print(started.message, file=sys.stderr)
        sys.exit(started.status)
    serving_error: BaseException | None = None
    try:
        if started.server.readiness is not None:
            signal.signal(signal.SIGTERM, _terminate)
        listening(started.server.server_port)
        started.server.serve_forever()
    except BaseException as e:
        serving_error = e
        raise
    finally:
        try:
            cleanup_errors: list[BaseException] = []
            try:
                started.server.server_close()
            except BaseException as e:
                cleanup_errors.append(e)
            try:
                started.runtime.stop()
                _finish_requests(started.app.activity, started.runtime)
            except BaseException as e:
                cleanup_errors.append(e)
            if cleanup_errors:
                if serving_error is None:
                    for error in cleanup_errors[1:]:
                        print(f"warning: server cleanup failed: {str(error) or type(error).__name__}", file=sys.stderr)
                    raise cleanup_errors[0]
                for error in cleanup_errors:
                    print(f"warning: server cleanup failed: {str(error) or type(error).__name__}", file=sys.stderr)
        finally:
            if isinstance(serving_error, FatalConnectionStart):
                raise serving_error from serving_error.original


def main() -> None:
    """`limn serve`: parse the command line of this process, serve until stopped, and once the server listens bring the
    agent skills installed for this account to its version. SIGTERM and a closed terminal end the tools of a running
    build as well, unless the caller had the signal ignored (nohup)."""
    for name in (signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(name) is signal.SIG_DFL:
            signal.signal(name, _end_tools)
    serve(parsed_options(), lambda _port: refresh_installed_skills())


if __name__ == "__main__":
    enter_utf8_mode()
    main()
