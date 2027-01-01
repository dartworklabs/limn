"""What a user's computer knows of the homes it is connected to: their addresses, tokens and papers."""

from dataclasses import dataclass, field
from ipaddress import ip_address
from pathlib import PurePosixPath
from typing import Literal, NewType, TypeAlias

Scheme: TypeAlias = Literal["http", "https"]
HostName = NewType("HostName", str)  # lower case; an IPv6 address without its brackets
PortNumber = NewType("PortNumber", int)
WebAddress = NewType("WebAddress", str)
FileName = NewType("FileName", str)
PaperId = NewType("PaperId", str)
Repository = NewType("Repository", str)  # owner/name on GitHub, in lower case
TokenText = NewType("TokenText", str)
ReleaseText = NewType("ReleaseText", str)
ReleaseNumber = NewType("ReleaseNumber", int)

_OWN_PORT: dict[Scheme, PortNumber] = {"http": PortNumber(80), "https": PortNumber(443)}


@dataclass(frozen=True)
class HomeAddress:
    """Where a home answers. Two ways to write one server give equal values."""

    scheme: Scheme
    host: HostName
    port: PortNumber

    def loopback(self) -> bool:
        """Whether the home is on this computer, where plain http leaves no wire."""
        if self.host == "localhost":
            return True
        try:
            return ip_address(self.host).is_loopback
        except ValueError:
            return False

    def url(self) -> WebAddress:
        """The address as a person writes it: no last slash, and no port that the scheme implies."""
        host = "[%s]" % self.host if ":" in self.host else self.host
        port = "" if self.port == _OWN_PORT[self.scheme] else ":%d" % self.port
        return WebAddress("%s://%s%s" % (self.scheme, host, port))


@dataclass(frozen=True)
class PaperAt:
    """One paper of one home."""

    home: HomeAddress
    paper: PaperId

    def url(self) -> WebAddress:
        """The base address of the paper's viewer and its HTTP API, without a last slash."""
        return WebAddress("%s/p/%s" % (self.home.url(), self.paper))


@dataclass(frozen=True)
class KnownPaper:
    """A paper a home listed, with what tells whose working directory it is."""

    at: PaperAt
    repository: Repository | None  # None: the home reads a folder, not a GitHub repository
    main: PurePosixPath  # the manuscript's main file, below the top of the repository


@dataclass(frozen=True)
class Checkout:
    """The git work tree of GitHub repository `repository` that the command runs in, and where in it."""

    repository: Repository
    here: PurePosixPath


@dataclass(frozen=True, order=True)
class Release:
    """A released version of limn. A later one is the greater."""

    numbers: tuple[ReleaseNumber, ReleaseNumber, ReleaseNumber]

    def text(self) -> ReleaseText:
        """The version as its tag names it, without the v."""
        return ReleaseText("%d.%d.%d" % self.numbers)


@dataclass(frozen=True)
class AgentToken:
    """An agent's token for one home. Its repr leaves the text out, so no message or traceback can show it."""

    text: TokenText = field(repr=False)


def file_name_of(home: HomeAddress) -> FileName:
    """The name of the home's token file. A colon is no letter of a file name everywhere."""
    host = "[%s]" % home.host.replace(":", "-") if ":" in home.host else home.host
    return FileName("%s_%s_%d.token" % (home.scheme, host, home.port))
