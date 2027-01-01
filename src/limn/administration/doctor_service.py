"""Collect what `limn doctor` decides on: installed tools, servers that hold the document, and the way to other devices.

It only reads. It starts no server, writes no file and sends no token: a server that wants one does not tell which
document it serves, and is then not found this way.
"""

import http.client
import os
import shutil
import socket
import subprocess
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from limn.administration.doctor_answer_parse import (
    Forwards,
    ServedDocument,
    documents_in,
    forwards_in,
    manuscript_of,
    state_folder,
    tailnet_identity,
)
from limn.administration.doctor_home_service import papers_here
from limn.administration.doctor_rules import DIGESTS, LATEXMK, POPPLER, WRITERS, place, tools_for
from limn.administration.doctor_scan_service import kind_of, sources_of
from limn.administration.doctor_values import (
    Address,
    BehindProxy,
    BrowserText,
    Candidate,
    CanForward,
    CannotPublish,
    CanPublish,
    ClaimedElsewhere,
    ClaimsUnreadable,
    CommandLine,
    ContainerToMake,
    DockerImage,
    DockerRefuses,
    DocKey,
    FigureMap,
    Hangul,
    Host,
    InstanceName,
    Latex,
    MainBelow,
    MainFile,
    MainInHome,
    NameRefused,
    OffTailnet,
    OnlyHere,
    OnTailnet,
    Option,
    PaperOfHome,
    Place,
    Port,
    Publishing,
    Reach,
    ReadsTooFarUp,
    Reason,
    RunningByHand,
    RunningInstance,
    Serving,
    SingleDoc,
    StateFolder,
    StoppedInstance,
    Tool,
    Tools,
    ToolsInContainer,
    ToolsMissing,
    ToolsReady,
    TranslationPair,
    Typst,
    ViewOnlyPdf,
    Word,
)
from limn.administration.document_claims_parse import ClaimsMalformed, origin_text, parse_origin
from limn.administration.document_claims_rules import DocumentPath, Origin
from limn.administration.document_claims_service import (
    ClaimsRead,
    ClaimsUnusable,
    DocumentsOf,
    NoClaimsFile,
    NoRepository,
    claims_file,
    read_claims,
    repository_root,
)
from limn.administration.instance_config_store import INSTANCE_RE, config_dir, env_get, xdg
from limn.administration.skill_refresh_service import AGENT_FOLDERS
from limn.administration.skill_service import ENTRY
from limn.platform.server_call import call
from limn.runtime.startup import StartupRefused, state_dir

ASK_S = 5.0  # seconds a program or a server on this machine may take to answer
SERVE_PORTS = range(18300, 18400)  # where `limn serve` chooses a port (limn.runtime.startup.free_port)
FORWARD_PORTS = range(18200, 18300)  # tailnet ports for a server started by hand; `limn add` takes 18005 to 18099
ASKED_AT_ONCE = 8  # ports
PROGRAMS = (
    *(Tool("latexmk"), Tool("synctex"), Tool("limn-typst")),
    *(Tool("rhwp"), Tool("pdfunite"), *DIGESTS, *WRITERS, Tool("pdftohtml")),
    *POPPLER,
    Tool("tailscale"),
)

OwnListener = Callable[[int], bool]


@dataclass(frozen=True)
class NoDocker:
    """The answer where nobody asks Docker."""

    answers: bool = False
    image_present: bool = False
    refuses: bool = False


def said(*command: str) -> str | None:
    """What a program prints, or None when it is missing, fails or takes too long."""
    try:
        done = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=ASK_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def installed_programs() -> frozenset[Tool]:
    """The programs of PROGRAMS on PATH."""
    return frozenset(tool for tool in PROGRAMS if shutil.which(tool))


@dataclass(frozen=True)
class AskDocker:
    """How to learn about Limn's images: the one for TeX, the one for HWP and Word, and either for Poppler alone. An
    answer may take seconds."""

    tex: Callable[[], DockerImage]
    office: Callable[[], DockerImage]
    poppler: Callable[[], DockerImage]


def tools_here(document: Candidate, installed: frozenset[Tool], ask: AskDocker) -> Tools:
    """The tools for one document. Docker is asked only where its answer counts, because it takes time."""
    kind = document.kind
    without = tools_for(kind, installed, NoDocker())
    match without, kind:
        case ToolsMissing(missing), Latex() if LATEXMK in missing:
            return tools_for(kind, installed, ask.tex())
        case ToolsMissing(), (Hangul() | Word()):
            return tools_for(kind, installed, ask.office())
        case ToolsMissing(missing), (Typst() | ViewOnlyPdf() | FigureMap()) if set(missing) & set(POPPLER):
            return tools_for(kind, installed, ask.poppler())
        case (
            (ToolsReady() | ToolsInContainer() | ContainerToMake() | ToolsMissing() | DockerRefuses()),
            (Latex() | Typst() | Hangul() | Word() | ViewOnlyPdf() | FigureMap() | BrowserText()),
        ):
            return without


def place_of(document: Candidate) -> Place:
    """How the command line names one document."""
    return place(document, sources_of(document).outside, repository_root(document.file.parent), Path.home())


# ── other devices ──


def service_manager() -> bool:
    """Whether this account has a systemd user service manager, which `limn add` needs."""
    return shutil.which("systemctl") is not None and said("systemctl", "--user", "show-environment") is not None


def forwards(installed: frozenset[Tool]) -> Forwards | None:
    """What `tailscale serve` leads to this machine, None when it does not say."""
    status = said("tailscale", "serve", "status", "--json") if Tool("tailscale") in installed else None
    return forwards_in(status) if status is not None else None


def skill_folders() -> tuple[Path, ...]:
    """The agent folders of this account that hold the limn skill."""
    return tuple(folder for name in AGENT_FOLDERS if ((folder := Path.home() / name) / ENTRY).is_file())


# ── where the document is open ──


@dataclass(frozen=True)
class Instance:
    """One instance of this account, as its config says. `documents` are the files it serves, `state` the folder with
    its pins, `tailnet_port` None for one that tailscale does not publish, `proxied` is set for one behind another
    proxy, and `public` are the addresses that PUBLIC_HOSTS gives it."""

    name: InstanceName
    port: int
    tailnet_port: int | None
    documents: frozenset[Path]
    state: Path | None
    proxied: BehindProxy | None
    public: tuple[Origin, ...]


def _port(text: str | None) -> int | None:
    """A port number as the configs hold it."""
    return int(text) if text and text.isascii() and text.isdigit() else None


def public_addresses(hosts: str) -> tuple[Origin, ...]:
    """The addresses that PUBLIC_HOSTS names, without entries `limn start` would refuse."""
    found: list[Origin] = []
    for host in filter(None, map(str.strip, hosts.split(","))):
        match parse_origin("https://" + host):
            case Origin() as origin:
                found.append(origin)
            case ClaimsMalformed():
                pass
    return tuple(found)


def read_instance(config: Path, documents_of: DocumentsOf) -> Instance | None:
    """The instance of one config file, or None for one that cannot run."""
    manuscript, port = env_get(config, "MANUSCRIPT"), _port(env_get(config, "PORT"))
    if not manuscript or port is None:
        return None
    docs = [doc for doc in (env_get(config, "DOCS") or "").split(";") if doc]
    builds = [build for build in (env_get(config, "DOC_BUILDS") or "").split(";") if build]
    served = documents_of(Path(manuscript).resolve(), docs, env_get(config, "MAIN") or None, builds)
    match served:
        case StartupRefused():
            documents: frozenset[Path] = frozenset()
        case list():
            documents = frozenset(file.resolve() for _, file in served)
    auth = env_get(config, "AUTH") or "tailscale"
    public = public_addresses(env_get(config, "PUBLIC_HOSTS") or "")
    state = env_get(config, "STATE_DIR")
    return Instance(
        InstanceName(config.stem),
        port,
        _port(env_get(config, "TS_PORT")) if auth == "tailscale" else None,
        documents,
        Path(state).resolve() if state else None,
        BehindProxy(Address(origin_text(public[0]) + "/") if public else None) if auth == "trusted-proxy" else None,
        public,
    )


def configs() -> list[Path]:
    """The config file of every instance and home of this account, in the order of their names."""
    own = config_dir()
    named: dict[str, Path] = {}
    for folder in (own, Path(os.environ.get("LIMN_SOURCE_DIR") or own)):
        for config in sorted(folder.glob("*.env")):
            if INSTANCE_RE.fullmatch(config.stem) and config.is_file():
                named.setdefault(config.stem, config)
    return [config for _, config in sorted(named.items())]


def instances(documents_of: DocumentsOf) -> list[Instance]:
    """Every instance this account has set up, in the order of their names."""
    found: list[Instance] = []
    for config in configs():
        try:
            instance = read_instance(config, documents_of)
        except OSError:
            continue
        if instance is not None:
            found.append(instance)
    return found


def listens(port: int) -> bool:
    """Whether anything accepts connections on this loopback port."""
    try:
        socket.create_connection(("127.0.0.1", port), timeout=ASK_S).close()
    except OSError:
        return False
    return True


@dataclass(frozen=True)
class Answering:
    """A Limn server on a loopback port as it describes itself: its manuscript folder, its documents, the files those
    are, and the folder with its pins."""

    port: int
    manuscript: Path
    served: tuple[ServedDocument, ...]
    documents: frozenset[Path]
    state: Path | None


def answering(port: int) -> Answering | None:
    """The Limn server on a loopback port on which only this account listens; None for another program and for a Limn
    that wants a token."""
    base = "http://127.0.0.1:%d" % port
    try:
        pins, docs, meta = (
            call(base, "GET", path, timeout=ASK_S, limit=3 * ASK_S)
            for path in ("/pins.md", "/api/docs", "/api/meta?light=1")
        )
    except (OSError, http.client.HTTPException):  # it ended meanwhile
        return None
    manuscript = manuscript_of(pins.body.decode("utf-8", "replace")) if pins.status == 200 else None
    if manuscript is None or docs.status != 200:
        return None
    served = documents_in(docs.body.decode("utf-8", "replace"))
    return Answering(
        port,
        manuscript,
        served,
        frozenset((manuscript / one.path).resolve() for one in served),
        state_folder(meta.body.decode("utf-8", "replace")),
    )


def options_of(server: Answering) -> tuple[Option, ...] | None:
    """The --doc options that serve the same documents under the same keys. A server does not tell the folder in which a
    document is built, so for a manuscript it is found again from what the main reads, and for a figure outside the
    manuscript folder itself, whose map may count from any folder, the answer is None."""
    options: list[Option] = []
    for one in server.served:
        file, where = server.manuscript / one.path, one.path
        kind = kind_of(file)
        if one.kind == "figure" and "/" in one.path:
            return None
        if one.kind in ("tex", "typst") and kind is not None:
            match place_of(Candidate(file, kind)):
                case MainBelow(folder) if folder.is_relative_to(server.manuscript):
                    root = folder
                case MainBelow() | ReadsTooFarUp():
                    root = server.manuscript
                case MainFile() | SingleDoc() | MainInHome() | NameRefused():
                    root = file.parent
            where = "%s::%s" % (root.relative_to(server.manuscript).as_posix(), file.relative_to(root).as_posix())
        options += [Option("--doc"), Option("%s=%s:%s" % (one.key, one.name, where))]
    return tuple(options)


def leads_to(target: str, port: int) -> bool:
    """Whether a target of `tailscale serve` is this loopback port, written either way."""
    return target.rstrip("/") in ("http://127.0.0.1:%d" % port, "http://localhost:%d" % port)


def by_hand(server: Answering, host: Host | None, leads: Forwards | None) -> RunningByHand:
    """A server that belongs to no instance. tailscale may lead to it all the same (CanForward)."""
    local = "http://127.0.0.1:%d" % server.port
    ports = leads.leads.items() if leads is not None else ()
    outside = next((port for port, target in ports if leads_to(target, server.port)), None)
    again: CommandLine | None = None
    options = options_of(server)
    if server.state is not None and options is not None:
        default = state_dir(None, server.manuscript, xdg("XDG_DATA_HOME", ".local/share"))
        pairs = tuple(
            TranslationPair(DocKey(one.key), DocKey(one.translation)) for one in server.served if one.translation
        )
        again = CommandLine(server.manuscript, options, StateFolder(server.state, default, holds_pins=True), pairs)
    published = host is not None and outside is not None
    reach = OnTailnet(Address("https://%s:%d/" % (host, outside))) if published else OnlyHere()
    return RunningByHand(Address(local + "/"), reach, again)


def reach_of(instance: Instance, host: Host | None, leads: Forwards | None) -> Reach:
    """How other devices get to a running instance."""
    if instance.proxied is not None:
        return instance.proxied
    if host is None or instance.tailnet_port is None:
        return OnlyHere()
    address = Address("https://%s:%d/" % (host, instance.tailnet_port))
    target = leads.leads.get(instance.tailnet_port, "") if leads is not None else ""
    return OnTailnet(address) if leads_to(target, instance.port) else OffTailnet(address)


def claims_on(file: Path, mine: Sequence[Instance], host: Host | None) -> ClaimedElsewhere | ClaimsUnreadable | None:
    """What the repository's claims file says of the document, None when it leaves it to this account: no claim, or one
    of an instance here that serves the document (`mine`), by its tailnet port or a public host of its own. Without
    tailscale the name of this machine is unknown, and the port alone tells."""
    ports = {one.tailnet_port for one in mine}
    public = {origin for one in mine for origin in one.public}
    match read_claims(file.parent):
        case ClaimsRead(root, claims):
            claim = claims.claim_of(DocumentPath(file.relative_to(root).as_posix()))
            if claim is None or claim.origin in public:
                return None
            if claim.origin.port in ports and host in (None, claim.origin.host):
                return None
            return ClaimedElsewhere(Address(origin_text(claim.origin)))
        case ClaimsUnusable(root, reason):
            return ClaimsUnreadable(claims_file(root), Reason(reason))
        case NoRepository() | NoClaimsFile():
            return None


@dataclass(frozen=True)
class Surroundings:
    """What this account runs and has set up, whatever the document. `servers` are the Limn servers that describe
    themselves, by port; `ours` the ports, of those Limn uses, on which this account listens."""

    instances: tuple[Instance, ...]
    ours: tuple[int, ...]
    servers: dict[int, Answering]
    leads: Forwards | None

    def states(self) -> frozenset[Path]:
        """The folders that keep the pins of something else."""
        used = [one.state for one in (*self.instances, *self.servers.values())]
        return frozenset(state.resolve() for state in used if state is not None)


def surroundings(installed: frozenset[Tool], own_listener: OwnListener, documents_of: DocumentsOf) -> Surroundings:
    """Look at the configs, at the ports Limn uses, and at what tailscale leads here."""
    known = instances(documents_of)
    ports = sorted({*SERVE_PORTS, *(instance.port for instance in known)})

    def is_ours(port: int) -> bool:
        """Whether this account, and no other, listens on the port. own_listener starts a shell, so it is asked last."""
        return listens(port) and own_listener(port)

    with ThreadPoolExecutor(ASKED_AT_ONCE) as pool:
        asked = pool.map(is_ours, ports)
        ours = tuple(port for port, yes in zip(ports, asked, strict=True) if yes)
        servers = {server.port: server for server in pool.map(answering, ours) if server is not None}
    return Surroundings(tuple(known), ours, servers, forwards(installed))


def publishing(installed: frozenset[Tool], around: Surroundings) -> Publishing:
    """Whether a phone could reach a server on this machine."""
    if Tool("tailscale") not in installed:
        return CannotPublish(Reason("tailscale is not installed on this machine"))
    status = said("tailscale", "status", "--json")
    if status is None:
        return CannotPublish(Reason("tailscale does not answer; a person starts it and signs in"))
    match tailnet_identity(status):
        case CannotPublish() as no:
            return no
        case (host, login):
            if service_manager():
                return CanPublish(host, login)
    if login is None:
        # Without --allow the server would let in every login of the tailnet.
        return CannotPublish(Reason("tailscale has no login for this machine, a tagged one, that Limn could let in"))
    if around.leads is None:
        return CannotPublish(Reason("`tailscale serve status` does not say which ports are in use"))
    own = {port for instance in around.instances for port in (instance.port, instance.tailnet_port)}
    local = next((port for port in SERVE_PORTS if port not in own and not listens(port)), None)
    outside = next((port for port in FORWARD_PORTS if port not in own | around.leads.taken), None)
    if local is None or outside is None:
        return CannotPublish(Reason("every port that Limn would use is taken"))
    return CanForward(host, login, Port(local), Port(outside))


def serving(document: Path, reach: Publishing, around: Surroundings, documents_of: DocumentsOf) -> tuple[Serving, ...]:
    """Every server that holds this document, as far as this account can tell. Of one that is a paper of a home only
    that is said: an instance it was before is off for good, and its old address leads to the home."""
    file = document.resolve()
    host: Host | None = None
    match reach:
        case CanPublish(name) | CanForward(name):
            host = name
        case CannotPublish():
            pass
    homes = [config for config in configs() if env_get(config, "KIND") == "home"]
    for paper in papers_here(homes, host, documents_of):
        if file in paper.documents:
            return (PaperOfHome(paper.home, paper.address),)
    found: list[Serving] = []
    of_instances: set[int] = set()
    mine = [instance for instance in around.instances if file in instance.documents]
    for instance in mine:
        server = around.servers.get(instance.port)
        # A server that wants a token does not say what it serves; one that does may be another than the instance.
        if instance.port not in around.ours or (server is not None and file not in server.documents):
            found.append(StoppedInstance(instance.name))
            continue
        of_instances.add(instance.port)
        found.append(
            RunningInstance(
                instance.name,
                Address("http://127.0.0.1:%d/" % instance.port),
                reach_of(instance, host, around.leads),
                token_saved=(config_dir() / ("%s.token" % instance.name)).is_file(),
            )
        )
    found.extend(
        by_hand(server, host, around.leads)
        for port, server in sorted(around.servers.items())
        if file in server.documents and port not in of_instances
    )
    claim = claims_on(file, mine, host)
    return (*found, claim) if claim is not None else tuple(found)
