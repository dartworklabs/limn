"""Collect what `limn doctor` decides on: installed tools, servers that hold the document, and the way to other devices.

It only reads. It starts no server, writes no file and sends no token: a server that wants one does not tell which
document it serves, and is then not found this way.
"""

import http.client
import itertools
import os
import re
import shutil
import socket
import subprocess
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from limn.administration.api_client_service import call
from limn.administration.doctor_answer_parse import (
    document_paths,
    manuscript_of,
    published_ports,
    state_folder,
    tailnet_identity,
)
from limn.administration.doctor_rules import place, tools_for
from limn.administration.doctor_scan_service import sources_of
from limn.administration.doctor_values import (
    Address,
    Candidate,
    CanForward,
    CannotPublish,
    CanPublish,
    ClaimedElsewhere,
    DockerTex,
    Host,
    InstanceName,
    Machine,
    Place,
    Publishing,
    Reason,
    RunningByHand,
    RunningInstance,
    Serving,
    StoppedInstance,
    Tool,
    Tools,
)
from limn.administration.document_claims_parse import origin_text
from limn.administration.document_claims_rules import DocumentPath
from limn.administration.document_claims_service import (
    ClaimsRead,
    ClaimsUnusable,
    DocumentsOf,
    NoClaimsFile,
    NoRepository,
    read_claims,
    repository_root,
)
from limn.administration.instance_config_store import INSTANCE_RE, config_dir, env_get, xdg
from limn.administration.skill_refresh_service import AGENT_FOLDERS
from limn.administration.skill_service import ENTRY
from limn.runtime.startup import StartupRefused, state_dir

ASK_S = 5.0  # seconds a program or a server on this machine may take to answer
SERVE_PORTS = range(18300, 18401)  # where `limn serve` and `limn add` choose a port (limn.runtime.startup.free_port)
ASKED_AT_ONCE = 8  # ports
PROGRAMS = tuple(
    Tool(name) for name in ("latexmk", "synctex", "limn-typst", "pdfinfo", "pdftoppm", "pdftotext", "tailscale")
)

OwnListener = Callable[[int], bool]


@dataclass(frozen=True)
class NoDocker:
    """The answer where nobody asks Docker."""

    answers: bool = False
    image_present: bool = False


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


def tools_here(document: Candidate, installed: frozenset[Tool], ask_docker: Callable[[], DockerTex]) -> Tools:
    """The tools for one document. Docker is asked only on a machine without latexmk, because the answer takes time."""
    docker = NoDocker() if Tool("latexmk") in installed else ask_docker()
    return tools_for(document.kind, installed, docker)


def place_of(document: Candidate) -> Place:
    """How the command line names one document."""
    return place(document, sources_of(document).outside, repository_root(document.file.parent), Path.home())


# ── other devices ──


def service_manager() -> bool:
    """Whether this account has a systemd user service manager, which `limn add` needs."""
    return shutil.which("systemctl") is not None and said("systemctl", "--user", "show-environment") is not None


def publishing(installed: frozenset[Tool]) -> Publishing:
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
            return CanPublish(host, login) if service_manager() else CanForward(host, login)


def skill_folders() -> tuple[Path, ...]:
    """The agent folders of this account that hold the limn skill."""
    return tuple(folder for name in AGENT_FOLDERS if ((folder := Path.home() / name) / ENTRY).is_file())


def machine(installed: frozenset[Tool]) -> Machine:
    """What does not depend on the document."""
    return Machine(publishing(installed), skill_folders())


# ── what a new server would be called and where it would start ──


def unused_name(wanted: str) -> InstanceName:
    """An instance name made of `wanted` that this account never used: neither a config nor a state folder has it. A
    removed instance leaves its state folder, and its pins and members would come back under the old name."""
    base = re.sub(r"[^a-z0-9]+", "-", wanted.lower()).strip("-") or "paper"
    base = "paper" if base == "serve" else base
    configs, states = (
        config_dir(),
        Path(os.environ.get("LIMN_DATA_ROOT") or xdg("XDG_DATA_HOME", ".local/share") / "limn"),
    )
    for number in itertools.count(1):
        name = base if number == 1 else "%s-%d" % (base, number)
        if not (configs / (name + ".env")).exists() and not (states / name).exists():
            return InstanceName(name)
    raise AssertionError("itertools.count ended")


def kept_pins(manuscript: Path) -> Path | None:
    """The state folder that a plain `limn serve` of this manuscript folder left, when it holds pins."""
    state = state_dir(None, manuscript, xdg("XDG_DATA_HOME", ".local/share"))
    try:
        return state if (state / "pins.jsonl").stat().st_size else None
    except OSError:
        return None


# ── where the document is open ──


@dataclass(frozen=True)
class Instance:
    """One instance of this account, as its config says. `documents` are the files it serves."""

    name: InstanceName
    port: int
    tailnet_port: int | None
    documents: frozenset[Path]


def _port(text: str | None) -> int | None:
    """A port number as the configs hold it."""
    return int(text) if text and text.isascii() and text.isdigit() else None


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
    on_tailnet = env_get(config, "AUTH") in (None, "", "tailscale")
    return Instance(
        InstanceName(config.stem), port, _port(env_get(config, "TS_PORT")) if on_tailnet else None, documents
    )


def instances(documents_of: DocumentsOf) -> list[Instance]:
    """Every instance this account has set up, in the order of their names."""
    own = config_dir()
    configs: dict[str, Path] = {}
    for folder in (own, Path(os.environ.get("LIMN_SOURCE_DIR") or own)):
        for config in sorted(folder.glob("*.env")):
            if INSTANCE_RE.fullmatch(config.stem) and config.is_file():
                configs.setdefault(config.stem, config)
    found: list[Instance] = []
    for _, config in sorted(configs.items()):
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


def documents_served_on(port: int) -> frozenset[Path]:
    """The documents a Limn server on this loopback port says it serves; none for another server or one that wants a
    token. OSError or HTTPException when there is no answer."""
    base = "http://127.0.0.1:%d" % port
    pins, docs = call(base, "GET", "/pins.md", timeout=ASK_S), call(base, "GET", "/api/docs", timeout=ASK_S)
    manuscript = manuscript_of(pins.body.decode("utf-8", "replace")) if pins.status == 200 else None
    if manuscript is None or docs.status != 200:
        return frozenset()
    return frozenset((manuscript / path).resolve() for path in document_paths(docs.body.decode("utf-8", "replace")))


def claimed_address(file: Path, own_ports: frozenset[int], host: Host | None) -> Address | None:
    """The address that the repository's claims file gives the document to, unless that is an instance of this account.
    Without tailscale the name of this machine is unknown, and the port alone tells."""
    match read_claims(file.parent):
        case ClaimsRead(root, claims):
            claim = claims.claim_of(DocumentPath(file.relative_to(root).as_posix()))
            if claim is None or (claim.origin.port in own_ports and host in (None, claim.origin.host)):
                return None
            return Address(origin_text(claim.origin))
        case NoRepository() | NoClaimsFile() | ClaimsUnusable():
            return None


def by_hand(port: int, file: Path, own_listener: OwnListener) -> RunningByHand | None:
    """The server on this loopback port when this account runs it and it is a Limn that says it serves the document."""
    if not listens(port) or not own_listener(port):
        return None
    base = "http://127.0.0.1:%d" % port
    try:
        if file not in documents_served_on(port):
            return None
        meta = call(base, "GET", "/api/meta?light=1", timeout=ASK_S)
    except (OSError, http.client.HTTPException):  # it ended meanwhile
        return None
    return RunningByHand(Address(base + "/"), state_folder(meta.body.decode("utf-8", "replace")))


def serving(file: Path, reach: Publishing, own_listener: OwnListener, documents_of: DocumentsOf) -> tuple[Serving, ...]:
    """Every server that holds this document, as far as this account can tell."""
    host: Host | None = None
    match reach:
        case CanPublish(name) | CanForward(name):
            host = name
        case CannotPublish():
            pass
    known = instances(documents_of)
    found: list[Serving] = []
    ports: dict[int, str] | None = None
    for instance in known:
        if file not in instance.documents:
            continue
        if not (listens(instance.port) and own_listener(instance.port)):
            found.append(StoppedInstance(instance.name))
            continue
        local = "http://127.0.0.1:%d" % instance.port
        address = None
        leads_here = False
        if host is not None and instance.tailnet_port is not None:
            if ports is None:
                ports = published_ports(said("tailscale", "serve", "status", "--json") or "")
            address = Address("https://%s:%d/" % (host, instance.tailnet_port))
            leads_here = ports.get(instance.tailnet_port) == local
        found.append(
            RunningInstance(
                instance.name,
                Address(local + "/"),
                shared=address if leads_here else None,
                expected=None if leads_here else address,
                token_saved=(config_dir() / ("%s.token" % instance.name)).is_file(),
            )
        )
    taken = {instance.port for instance in known}
    with ThreadPoolExecutor(ASKED_AT_ONCE) as pool:  # own_listener starts a shell for each port that listens
        others = pool.map(
            partial(by_hand, file=file, own_listener=own_listener), [p for p in SERVE_PORTS if p not in taken]
        )
        found.extend(server for server in others if server is not None)
    own_tailnet_ports = frozenset(one.tailnet_port for one in known if one.tailnet_port is not None)
    claim = claimed_address(file, own_tailnet_ports, host)
    return (*found, ClaimedElsewhere(claim)) if claim is not None else tuple(found)
