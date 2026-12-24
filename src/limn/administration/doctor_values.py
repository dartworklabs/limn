"""What `limn doctor` finds out about one folder or file: its documents, the tools, and where it is open already."""

from dataclasses import dataclass
from pathlib import Path
from typing import NewType, Protocol, TypeAlias

SourceText = NewType("SourceText", str)
PathText = NewType("PathText", str)  # a path as a source file writes it
Tool = NewType("Tool", str)  # a program's name
Address = NewType("Address", str)
Host = NewType("Host", str)  # this machine's name on the tailnet
Login = NewType("Login", str)
InstanceName = NewType("InstanceName", str)
Reason = NewType("Reason", str)  # a sentence for the reader


@dataclass(frozen=True)
class Latex:
    """A LaTeX main file."""


@dataclass(frozen=True)
class Typst:
    """A Typst main file."""


@dataclass(frozen=True)
class ViewOnlyPdf:
    """A PDF without its sources."""


@dataclass(frozen=True)
class FigureMap:
    """The element map of a figure drawn by code."""


@dataclass(frozen=True)
class BrowserText:
    """Markdown, plain text or source code, which the browser shows without a build."""


Kind: TypeAlias = Latex | Typst | ViewOnlyPdf | FigureMap | BrowserText


@dataclass(frozen=True)
class Candidate:
    """A file Limn can open as a document."""

    file: Path
    kind: Kind


# ── what the given folder or file holds ──


@dataclass(frozen=True)
class OneDocument:
    """The document to open. `others` could have been meant too; `part` is the section file that was asked for."""

    chosen: Candidate
    others: tuple[Candidate, ...] = ()
    part: Path | None = None


@dataclass(frozen=True)
class SeveralDocuments:
    """Only a person can say which of these is meant."""

    candidates: tuple[Candidate, ...]


@dataclass(frozen=True)
class NoDocument:
    """The folder holds nothing Limn opens. `exportable` are files that a person can save as PDF."""

    folder: Path
    exportable: tuple[Path, ...] = ()


@dataclass(frozen=True)
class NotADocument:
    """Limn does not open a file of this type."""

    file: Path


@dataclass(frozen=True)
class SectionWithoutMain:
    """A .tex file without \\documentclass, and no main file near it reads it."""

    file: Path


Found: TypeAlias = OneDocument | SeveralDocuments | NoDocument | NotADocument | SectionWithoutMain


# ── how the command line names the document ──


@dataclass(frozen=True)
class References:
    """The paths a source file names: `sources` are read as source text themselves, `climbing` start with `../`."""

    sources: tuple[PathText, ...]
    climbing: tuple[PathText, ...]


@dataclass(frozen=True)
class MainFile:
    """`--manuscript <folder> --main <file>`: the document needs its own folder only."""

    file: Path


@dataclass(frozen=True)
class MainBelow:
    """`--manuscript <root> --doc 'main=…:.::<file>'`: the document reads files of folders above its own."""

    root: Path
    file: Path


@dataclass(frozen=True)
class SingleDoc:
    """`--manuscript <folder> --doc 'main=…:<file>'`: a document that is not built from LaTeX or Typst."""

    file: Path


@dataclass(frozen=True)
class ReadsTooFarUp:
    """The document reads files of `root`, and Limn does not take in a folder that wide."""

    file: Path
    root: Path


Place: TypeAlias = MainFile | MainBelow | SingleDoc | ReadsTooFarUp


# ── the tools ──


class DockerTex(Protocol):
    """Whether TeX could run in a container here."""

    @property
    def answers(self) -> bool:
        """Docker is installed and replies."""
        ...

    @property
    def image_present(self) -> bool:
        """The TeX image is on this machine already."""
        ...


@dataclass(frozen=True)
class ToolsReady:
    """Everything this kind of document needs is installed; `used` names it."""

    used: tuple[Tool, ...]


@dataclass(frozen=True)
class ToolsInContainer:
    """No TeX here, but the image of Limn's TeX container is."""


@dataclass(frozen=True)
class ContainerToMake:
    """No TeX here. Docker answers, and the first start makes the image."""


@dataclass(frozen=True)
class ToolsMissing:
    """The document cannot be built or drawn until these are installed."""

    missing: tuple[Tool, ...]


Tools: TypeAlias = ToolsReady | ToolsInContainer | ContainerToMake | ToolsMissing


# ── where the document is open already ──


@dataclass(frozen=True)
class RunningInstance:
    """An instance of this account serves the document now. `shared` is its tailnet address when tailscale leads
    there; `expected` the one it should have when tailscale does not."""

    name: InstanceName
    local: Address
    shared: Address | None
    expected: Address | None
    token_saved: bool


@dataclass(frozen=True)
class StoppedInstance:
    """An instance of this account is set up for the document and does not run."""

    name: InstanceName


@dataclass(frozen=True)
class RunningByHand:
    """A `limn serve` of this account serves the document; it ends with the terminal that started it. `state` is the
    folder that holds its pins."""

    local: Address
    state: Path | None


@dataclass(frozen=True)
class ClaimedElsewhere:
    """The repository's .limn/claims.json says that this address serves the document."""

    address: Address


Serving: TypeAlias = RunningInstance | StoppedInstance | RunningByHand | ClaimedElsewhere


# ── showing it to other devices ──


@dataclass(frozen=True)
class CanPublish:
    """tailscale is connected and this account can keep a service running. `login` is None on a tagged machine."""

    host: Host
    login: Login | None


@dataclass(frozen=True)
class CanForward:
    """tailscale is connected, but there is no systemd user service here (macOS): a server started by hand."""

    host: Host
    login: Login | None


@dataclass(frozen=True)
class CannotPublish:
    """Other devices cannot reach this machine through tailscale yet."""

    why: Reason


Publishing: TypeAlias = CanPublish | CanForward | CannotPublish


@dataclass(frozen=True)
class Machine:
    """What does not depend on the document. `skills` are the folders of this account that hold the agent skill."""

    publishing: Publishing
    skills: tuple[Path, ...]


# ── what to do next ──


@dataclass(frozen=True)
class AlreadyOpen:
    """Give the person an address of these; start nothing."""

    at: tuple[RunningInstance | RunningByHand, ...]


@dataclass(frozen=True)
class TurnOn:
    """Start this instance again."""

    instance: StoppedInstance


@dataclass(frozen=True)
class OpenElsewhere:
    """Open the address that serves the document; a second server would split its pins."""

    claim: ClaimedElsewhere


@dataclass(frozen=True)
class GiveWiderFolder:
    """A person has to say which folder Limn may take in, or move the files."""

    place: ReadsTooFarUp


@dataclass(frozen=True)
class InstallFirst:
    """Install these, then ask again."""

    missing: tuple[Tool, ...]


@dataclass(frozen=True)
class OpenIt:
    """Nothing stands in the way."""

    place: MainFile | MainBelow | SingleDoc


NextStep: TypeAlias = AlreadyOpen | TurnOn | OpenElsewhere | GiveWiderFolder | InstallFirst | OpenIt
