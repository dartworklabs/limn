"""Read what tailscale and a running Limn server say, as far as `limn doctor` needs it."""

import json
import re
from pathlib import Path
from typing import TypeGuard

from limn.administration.doctor_values import CannotPublish, Host, Login, Reason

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


def published_ports(serve_status: str) -> dict[int, str]:
    """Tailnet port -> the local address it leads to, from `tailscale serve status --json`."""
    ports: dict[int, str] = {}
    for address, site in _object(_decoded(serve_status).get("Web")).items():
        port = address.rpartition(":")[2]
        proxy = _object(_object(_object(site).get("Handlers")).get("/")).get("Proxy")
        if port.isascii() and port.isdigit() and isinstance(proxy, str):
            ports[int(port)] = proxy
    return ports


def manuscript_of(pins_md: str) -> Path | None:
    """The manuscript folder a server's pins.md names in its first lines."""
    found = MANUSCRIPT_RE.search(pins_md[:4000])
    return Path(found[1]) if found else None


def document_paths(docs: str) -> tuple[str, ...]:
    """The documents a server's GET /api/docs lists, relative to its manuscript folder."""
    listed = _decoded(docs).get("docs")
    rows = listed if _is_list(listed) else []
    return tuple(path for row in rows if isinstance(path := _object(row).get("path"), str))


def state_folder(meta: str) -> Path | None:
    """The folder a server keeps its pins in, from its GET /api/meta."""
    folder = _decoded(meta).get("state_dir")
    return Path(folder) if isinstance(folder, str) and folder.startswith("/") else None
