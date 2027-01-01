"""Which account of this machine opened a loopback connection (docs/adr/0167): the one thing that tells tailscaled, which
runs as root, from a process that only writes the same headers."""

import sys
from ipaddress import IPv4Address
from pathlib import Path

TABLE = Path("/proc/net/tcp")
ESTABLISHED = "01"


def can_tell() -> bool:
    """Whether this kernel says who opened a connection."""
    return TABLE.exists()


def _as_listed(address: tuple[str, int]) -> str:
    """An IPv4 address and port as the kernel lists them: the address as a number in this machine's byte order."""
    raw = IPv4Address(address[0]).packed
    return "%08X:%04X" % (int.from_bytes(raw, sys.byteorder), address[1])


def opened_by(client: tuple[str, int], ours: tuple[str, int], table: Path = TABLE) -> int | None:
    """The account whose socket the connection from client to ours comes from, or None when that cannot be told.

    The row read is the client's own end: its address first, ours second. Once that end is closed the kernel keeps the row
    for a while without a socket, and lists its account as 0 - root's number. So the row counts only while the connection
    stands and has a socket."""
    ends = [_as_listed(client), _as_listed(ours)]
    try:
        with table.open(encoding="ascii") as rows:
            for row in rows:
                fields = row.split()
                if fields[1:3] == ends:
                    return int(fields[7]) if fields[3] == ESTABLISHED and fields[9] != "0" else None
    except (OSError, ValueError, IndexError):
        return None
    return None
