"""Read what tailscale and a running Limn server say, as far as `limn doctor` needs it."""

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

from limn.administration.doctor_values import CannotPublish, DocKey, Host, Login, Reason

MANUSCRIPT_RE = re.compile(r"^원고: `(.+)`$", re.MULTILINE)


def _is_object(value: object) -> TypeGuard[dict[str, object]]:
    """Whether a parsed JSON value is an object."""
    return isinstance(value, dict)


def _is_list(value: object) -> TypeGuard[list[object]]:
    """Whether a parsed JSON value is an array."""
    return isinstance(value, list)


def _object(value: object) -> dict[str, object]:
    """A JSON object, or an empty one for anything else."""
    return value if _is_object(value) else {}


def _decoded(text: str) -> dict[str, object]:
    """The JSON object in `text`, or an empty one."""
    try:
        return json.loads(text, object_pairs_hook=dict[str, object]) if text.lstrip().startswith("{") else {}
    except (ValueError, RecursionError):
        return {}


def tailnet_identity(status: str) -> tuple[Host, Login | None] | CannotPublish:
    """This machine's tailnet name and its user's login from `tailscale status --json`. A tagged machine has no user."""
    answer = _decoded(status)
    if answer.get("BackendState") != "Running":
        return CannotPublish(Reason("tailscale is installed but not connected; a person runs `tailscale up`"))
    own = _object(answer.get("Self"))
    name = own.get("DNSName")
    if not isinstance(name, str) or not name.rstrip("."):
        return CannotPublish(Reason("tailscale gives this machine no name; a person turns on MagicDNS for the tailnet"))
    user = _object(_object(answer.get("User")).get(str(own.get("UserID"))))
    login = user.get("LoginName")
    person = isinstance(login, str) and "@" in login and not own.get("Tags")
    return Host(name.rstrip(".")), Login(str(login)) if person else None


@dataclass(frozen=True)
class Forwards:
    """What `tailscale serve` does on this machine: the local address each tailnet port leads to with its first path,
    and every tailnet port that is in use for anything."""

    leads: dict[int, str]
    taken: frozenset[int]


def forwards_in(serve_status: str) -> Forwards:
    """The ports in `tailscale serve status --json`."""
    answer = _decoded(serve_status)
    leads: dict[int, str] = {}
    taken = {int(port) for port in _object(answer.get("TCP")) if port.isascii() and port.isdigit()}
    for address, site in _object(answer.get("Web")).items():
        port = address.rpartition(":")[2]
        if not (port.isascii() and port.isdigit()):
            continue
        taken.add(int(port))
        proxy = _object(_object(_object(site).get("Handlers")).get("/")).get("Proxy")
        if isinstance(proxy, str):
            leads[int(port)] = proxy
    return Forwards(leads, frozenset(taken))


def manuscript_of(pins_md: str) -> Path | None:
    """The manuscript folder a server's pins.md names in its first lines."""
    found = MANUSCRIPT_RE.search(pins_md[:4000])
    return Path(found[1]) if found else None


@dataclass(frozen=True)
class ServedDocument:
    """One document of a running server: its key, its name, its path below the manuscript folder and its kind, as the
    server names it, and the key of its translation when the server pairs it with one."""

    key: str
    name: str
    path: str
    kind: str
    translation: str | None


def documents_in(docs: str) -> tuple[ServedDocument, ...]:
    """The documents a server's GET /api/docs lists, in order."""
    listed = _decoded(docs).get("docs")
    found: list[ServedDocument] = []
    for row in map(_object, listed if _is_list(listed) else []):
        key, name, path, kind = (row.get(field) for field in ("key", "name", "path", "kind"))
        if isinstance(key, str) and isinstance(name, str) and isinstance(path, str) and isinstance(kind, str):
            pair = _object(row.get("pair"))
            other = pair.get("doc") if pair.get("role") == "source" else None
            found.append(ServedDocument(key, name, path, kind, other if isinstance(other, str) else None))
    return tuple(found)


def state_folder(meta: str) -> Path | None:
    """The folder a server keeps its pins in, from its GET /api/meta."""
    folder = _decoded(meta).get("state_dir")
    return Path(folder) if isinstance(folder, str) and folder.startswith("/") else None


@dataclass(frozen=True)
class LeftPin:
    """A pin on lines as its record tells of it: the key of its document, the manuscript folder it was left in, its file
    below that folder, and the first line of its text."""

    key: DocKey
    root: Path
    below: Path
    head: str


def pins_left(pins_jsonl: str) -> tuple[LeftPin, ...]:
    """The pins on lines in a pins.jsonl; a pin without its file's name below the manuscript folder is left out, and so
    is a damaged line."""
    found: list[LeftPin] = []
    for row in map(_decoded, pins_jsonl.splitlines()):
        key, file, rel = row.get("doc", "main"), row.get("file"), row.get("file_rel")
        head = _object(row.get("anchor")).get("head")
        if not (isinstance(key, str) and isinstance(file, str) and isinstance(rel, str)):
            continue
        below = Path(rel)
        at, size = Path(file), len(below.parts)
        if at.is_absolute() and size and ".." not in below.parts and at.parts[-size:] == below.parts:
            root = Path(*at.parts[:-size])
            found.append(LeftPin(DocKey(key), root, below, head if isinstance(head, str) else ""))
    return tuple(found)


def pins_kept(pins_jsonl: str) -> tuple[tuple[DocKey, Path], ...]:
    """The document key and the file of every pin in a pins.jsonl; a damaged line is left out. A pin older than
    documents has no key and is one of `main`."""
    found: list[tuple[DocKey, Path]] = []
    for row in map(_decoded, pins_jsonl.splitlines()):
        key, file = row.get("doc", "main"), row.get("file")
        if isinstance(key, str) and isinstance(file, str):
            found.append((DocKey(key), Path(file)))
    return tuple(found)
