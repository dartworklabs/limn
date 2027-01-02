"""The address of a home or a paper as a person or an agent writes it, and as a token file is named."""

import re
from dataclasses import dataclass
from ipaddress import IPv6Address
from urllib.parse import SplitResult, urlsplit

from limn.connect.values import HomeAddress, HostName, PaperAt, PaperId, PortNumber, Scheme, file_name_of

_HOST = re.compile(r"[a-z0-9_](?:[a-z0-9._-]{0,251}[a-z0-9])?")
_PAPER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
_UNDER_PAPER = re.compile(r"/p/([^/]*)(?:/.*)?")
_FILE = re.compile(r"(https?)_(.+)_([0-9]{1,5})\.token")
_FORM = "write the address of the home as https://limn.example.ts.net"


@dataclass(frozen=True)
class BadAddress:
    """Not an address this command may use, and what to write instead. It never repeats what was given: that may hold a
    password."""

    why: str


def home_address(text: str) -> HomeAddress | BadAddress:
    """The home that `text` names: a scheme, a host and a port, and nothing more."""
    parts = _split(text.strip())
    if parts is None:
        return BadAddress(_FORM)
    if parts.path not in ("", "/") or "?" in text or "#" in text:
        return BadAddress(_FORM + ", without anything after the host and port")
    return _home(parts)


def paper_id(text: str) -> PaperId | None:
    """The id that `text` is, or None for one that could not stand in the address of a paper."""
    return PaperId(text) if _PAPER.fullmatch(text) else None


def paper_reference(text: str) -> PaperAt | PaperId | BadAddress:
    """The paper that `text` names: its id, or any address at or under the paper's own."""
    text = text.strip()
    if "://" not in text:
        return paper_id(text) or BadAddress("name a paper by its id or its address, as the list of papers gives them")
    parts = _split(text)
    under = None if parts is None else _UNDER_PAPER.fullmatch(parts.path)
    named = None if under is None else paper_id(under[1])
    if parts is None or named is None:
        return BadAddress("the address of a paper reads https://limn.example.ts.net/p/<id>/")
    home = _home(parts)
    return PaperAt(home, named) if isinstance(home, HomeAddress) else home


def home_of_file_name(name: str) -> HomeAddress | None:
    """The home whose token the file `name` holds (file_name_of), or None for a file of another kind."""
    written = _FILE.fullmatch(name)
    if written is None:
        return None
    host = written[2]
    if host.startswith("["):
        host = host.replace("-", ":")
    home = home_address("%s://%s:%s" % (written[1], host, written[3]))
    return home if isinstance(home, HomeAddress) and file_name_of(home) == name else None


def _split(text: str) -> SplitResult | None:
    """The parts of an address; None for a text that is none. urlsplit drops line ends from the middle of one, so a text
    with such a character is refused before."""
    if not text.isprintable() or " " in text or "\\" in text:
        return None
    try:
        return urlsplit(text)
    except ValueError:
        return None


def _home(parts: SplitResult) -> HomeAddress | BadAddress:
    """The home of an address, without a look at its path."""
    if parts.username is not None or parts.password is not None:
        return BadAddress("the address takes no user name or password; " + _FORM)
    schemes: dict[str, Scheme] = {"http": "http", "https": "https"}
    scheme = schemes.get(parts.scheme)
    host = _host(parts.hostname or "")
    if scheme is None or host is None:
        return BadAddress(_FORM)
    try:
        port = parts.port
    except ValueError:
        port = 0
    if port == 0:
        return BadAddress("the port of the address must be a number from 1 to 65535")
    home = HomeAddress(scheme, host, PortNumber(port or (443 if scheme == "https" else 80)))
    if scheme == "http" and not home.loopback():
        return BadAddress("a token is not sent over plain http to another computer; use the home's https address")
    return home


def _host(name: str) -> HostName | None:
    """A host name or an IP address, or None for a text that is neither."""
    name = name.lower()
    if ":" not in name:
        return HostName(name) if _HOST.fullmatch(name) else None
    try:
        address = IPv6Address(name)
    except ValueError:
        return None
    return None if address.scope_id else HostName(str(address))
