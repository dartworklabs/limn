"""Which account of this machine opened a loopback connection (docs/adr/0167): the one thing that tells tailscaled, which
runs as root, from a process that only writes the same headers. And which addresses are this machine's own: tailscaled
takes a connection from the machine itself for its owner's, whichever account opened it."""

import socket
import sys
import time
from collections.abc import Callable
from contextlib import suppress
from ipaddress import IPv4Address, ip_address
from pathlib import Path

TABLE = Path("/proc/net/tcp")
ESTABLISHED = "01"
TCP_INFO = 11  # Linux's; the socket module has it there alone
STANDS = 1  # the same state as TCP_INFO's first byte says it
NO_PORT = 9  # discard: an address needs some port, and nothing is sent to it
_own_end: Callable[[socket.socket], tuple[object, ...]] = socket.socket.getsockname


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


def still_stands(ours: socket.socket) -> bool:
    """Whether the connection is open at both ends. Asked after the table: a client that is gone leaves its port to the
    next one, whose row would then speak for the request it left behind."""
    if not can_tell():
        return True
    try:
        return ours.getsockopt(socket.IPPROTO_TCP, TCP_INFO, 1)[0] == STANDS
    except (OSError, IndexError):
        return False


def of_this_machine(address: str) -> bool:
    """Whether address is one of this machine's own: the one the kernel reaches it from. What is no address counts as one,
    for nobody is believed because of it."""
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as asking:
            asking.connect((address, NO_PORT))  # of a datagram socket this only chooses the way
            return ip_address(address).is_loopback or ip_address(address) == ip_address(str(_own_end(asking)[0]))
    except (OSError, ValueError):
        return True


def part_with(client: socket.socket, wait: float) -> None:
    """Say that nothing more comes, and take what client still sends for at most wait seconds: a connection closed with
    something unread would take the answer away from a client that has not read it yet."""
    until = time.monotonic() + wait
    with suppress(OSError):
        client.shutdown(socket.SHUT_WR)
        while (left := until - time.monotonic()) > 0:
            client.settimeout(left)
            if not client.recv(1 << 16):
                return
