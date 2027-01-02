"""Host names and networks as an option, a Host header or a launch file writes them, read into the entries the access rules
compare (limn.security.access)."""

import ipaddress
import re
from collections.abc import Sequence

from limn.security.values import HostEntry, IPNetwork

LOOPBACK = ("127.0.0.1", "localhost", "::1")


def split_host(v: str) -> tuple[str, int | None]:
    """'name:port' / '[::1]:port' -> (lowercase name, port or None). ('', None) if malformed."""
    v = (v or "").strip().lower()
    if v.startswith("["):
        name, _, rest = v[1:].partition("]")
        port = rest[1:] if rest.startswith(":") else ""
    else:
        name, _, port = v.partition(":")
    if port and not re.fullmatch(r"[0-9]{1,5}", port):
        return "", None
    return name.rstrip("."), (int(port) if port else None)


def public_host(name: str, public_hosts: Sequence[HostEntry]) -> HostEntry | None:
    """The (name, port) entry of --public-host matching this Host/Origin name, or None."""
    return next((h for h in public_hosts if h[0] == name), None) if name else None


def parse_public_hosts(values: Sequence[object] | None) -> tuple[HostEntry, ...]:
    """--public-host values (repeatable, each a comma list of NAME or NAME:PORT) -> ((name, port or None), ...), the
    first entry of a repeated name kept. Raises ValueError for a value that is not a DNS name with an optional port."""
    out: list[HostEntry] = []
    for v in values or []:
        for item in str(v).split(","):
            item = item.strip()
            if not item:
                continue
            name, port = split_host(item)
            if (
                not name
                or not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*", name)
                or name in LOOPBACK
                or (port is not None and not 1 <= port <= 65535)
            ):
                raise ValueError("--public-host takes a DNS name with an optional :port, got %r" % item)
            if all(h[0] != name for h in out):
                out.append((name, port))
    return tuple(out)


def parse_networks(spec: str) -> tuple[IPNetwork, ...]:
    """'127.0.0.1,::1,10.0.0.0/8' -> ip_network tuple. Raises ValueError for an entry that is not an address or
    range, or for an empty list."""
    out: list[IPNetwork] = []
    for item in (spec or "").split(","):
        item = item.strip()
        if item:
            try:
                out.append(ipaddress.ip_network(item, strict=False))
            except ValueError:
                raise ValueError("--trusted-proxies takes IP addresses or CIDR ranges, got %r" % item) from None
    if not out:
        raise ValueError("--trusted-proxies is empty")
    return tuple(out)
