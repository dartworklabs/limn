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
Port = NewType("Port", int)
DocKey = NewType("DocKey", str)  # the name a server gives a document, before the `=` of --doc
Option = NewType("Option", str)  # one word of a command line, not quoted


@dataclass(frozen=True)
class Latex:
    """A LaTeX main file."""


@dataclass(frozen=True)
class Typst:
    """A Typst main file."""


@dataclass(frozen=True)
class Hangul:
    """An HWP or HWPX document, whose paragraphs stand for lines."""


@dataclass(frozen=True)
class Word:
    """A Word .docx document, whose paragraphs stand for lines."""


@dataclass(frozen=True)
class ViewOnlyPdf:
    """A PDF without its sources."""


@dataclass(frozen=True)
class FigureMap:
    """The element map of a figure drawn by code."""


@dataclass(frozen=True)
class BrowserText:
    """Markdown, plain text or source code, which the browser shows without a build."""


Kind: TypeAlias = Latex | Typst | Hangul | Word | ViewOnlyPdf | FigureMap | BrowserText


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
    """The folder holds nothing Limn opens. `exportable` are files that a person can save as another type."""

    folder: Path
    exportable: tuple[Path, ...] = ()


@dataclass(frozen=True)
class NotADocument:
    """Limn does not open a file of this type."""

    file: Path


@dataclass(frozen=True)
class LockFile:
    """What a word processor keeps beside an open document. `documents` are the files there it can belong to."""

    file: Path
    documents: tuple[Path, ...]


@dataclass(frozen=True)
class SectionWithoutMain:
    """A .tex file without \\documentclass, and no main file near it reads it."""

    file: Path


@dataclass(frozen=True)
class TooManyFolders:
    """The folder holds more folders than are searched, and no document in those that were."""

    folder: Path


Found: TypeAlias = (
    OneDocument | SeveralDocuments | NoDocument | NotADocument | LockFile | SectionWithoutMain | TooManyFolders
)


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


@dataclass(frozen=True)
class MainInHome:
    """The main lies in the home folder itself, which Limn does not take in either."""

    file: Path


@dataclass(frozen=True)
class NameRefused:
    """A server takes no document of this name, `why` says what about it."""

    file: Path
    why: Reason


Openable: TypeAlias = MainFile | MainBelow | SingleDoc
ToMove: TypeAlias = ReadsTooFarUp | MainInHome | NameRefused  # a person moves or renames files first
Place: TypeAlias = Openable | ToMove


@dataclass(frozen=True)
class OwnPin:
    """A pin on a file that this document alone reads."""


@dataclass(frozen=True)
class SharedPin:
    """A pin on a file that this document reads and `readers`, other mains, read too."""

    readers: tuple[Path, ...]


@dataclass(frozen=True)
class ForeignPin:
    """A pin on a file this document does not read: it was left on one of `documents`."""

    documents: tuple[Path, ...]


@dataclass(frozen=True)
class UnclearPin:
    """A pin on a file that is gone, or that no main here is seen to read."""


KeptPin: TypeAlias = OwnPin | SharedPin | ForeignPin | UnclearPin


@dataclass(frozen=True)
class PinsOfDocument:
    """Pins under one key, some of them certainly this document's. `others` are documents that left pins there too."""

    others: tuple[Path, ...]


@dataclass(frozen=True)
class PinsInDoubt:
    """Pins under one key that all may be this document's. `others` are the documents that may have left them."""

    others: tuple[Path, ...]


@dataclass(frozen=True)
class PinsOfOthers:
    """Pins under one key that are not this document's."""


@dataclass(frozen=True)
class KeptUnderKey:
    """Pins of the document in a state folder, under one key."""

    folder: Path
    key: DocKey
    pins: PinsOfDocument | PinsInDoubt


@dataclass(frozen=True)
class StateFolder:
    """Where a server of the document keeps its pins. `default` is where `limn serve` puts them without --state-dir;
    another folder is taken when that one is in use or holds the pins of another document. holds_pins: pins of this
    document are there from an earlier run. `others` are the documents that left, or may have left, some of them;
    `empty` is a folder without any, given where all of them may be another document's. `closed` are the keys of
    documents that keep pins there and that the command does not serve."""

    folder: Path
    default: Path
    holds_pins: bool
    others: tuple[Path, ...] = ()
    empty: Path | None = None
    closed: tuple[DocKey, ...] = ()


@dataclass(frozen=True)
class TranslationPair:
    """Two documents of one server that it shows as an original and its translation."""

    source: DocKey
    translation: DocKey


@dataclass(frozen=True)
class CommandLine:
    """How a command names the document: the manuscript folder, the options that name the document in it, where its
    pins are kept, and the translation pairs of a server with several documents."""

    manuscript: Path
    options: tuple[Option, ...]
    state: StateFolder
    pairs: tuple[TranslationPair, ...] = ()


@dataclass(frozen=True)
class KeptAccess:
    """Whom the files in a state folder let in. `members` are the logins people.json lists. listed_only: the instance was
    switched to its member list, which alone decides then, whatever --allow says."""

    members: tuple[Login, ...]
    listed_only: bool


@dataclass(frozen=True)
class AccessUnusable:
    """The state folder has an access.json that cannot be used: a server there refuses everybody until it is corrected."""

    file: Path


# ── the tools ──


class DockerImage(Protocol):
    """Whether one of Limn's images could stand in for tools that are not installed here."""

    @property
    def answers(self) -> bool:
        """Docker is installed and replies."""
        ...

    @property
    def image_present(self) -> bool:
        """The image is on this machine already."""
        ...

    @property
    def refuses(self) -> bool:
        """Docker does not reply, because it turns this account away."""
        ...


@dataclass(frozen=True)
class ToolsReady:
    """Everything this kind of document needs is installed; `used` names it."""

    used: tuple[Tool, ...]


@dataclass(frozen=True)
class ToolsInContainer:
    """The tools are not all here, but Limn's image with them is."""


@dataclass(frozen=True)
class ContainerToMake:
    """The tools are not all here. Docker answers, and Limn can make the image with them."""


@dataclass(frozen=True)
class ToolsMissing:
    """The document cannot be built or drawn until these are installed."""

    missing: tuple[Tool, ...]


@dataclass(frozen=True)
class DockerRefuses:
    """These are not installed. Docker could stand in for them, but it turns this account away. installs are those of
    them that no container stands in for, which are installed either way."""

    missing: tuple[Tool, ...]
    installs: tuple[Tool, ...] = ()


Tools: TypeAlias = ToolsReady | ToolsInContainer | ContainerToMake | ToolsMissing | DockerRefuses


# ── where the document is open already ──


@dataclass(frozen=True)
class OnTailnet:
    """Tailscale leads this address to the server."""

    address: Address


@dataclass(frozen=True)
class OffTailnet:
    """The instance has this tailnet address, and tailscale does not lead to it now."""

    address: Address


@dataclass(frozen=True)
class BehindProxy:
    """A proxy other than tailscale leads to the instance; `address` when its config names the public host."""

    address: Address | None


@dataclass(frozen=True)
class OnlyHere:
    """No other device reaches the server, as far as this account can tell."""


Reach: TypeAlias = OnTailnet | OffTailnet | BehindProxy | OnlyHere


@dataclass(frozen=True)
class RunningInstance:
    """An instance of this account serves the document now."""

    name: InstanceName
    local: Address
    reach: Reach
    token_saved: bool


@dataclass(frozen=True)
class StoppedInstance:
    """An instance of this account is set up for the document and does not run."""

    name: InstanceName


@dataclass(frozen=True)
class RunningByHand:
    """A `limn serve` of this account serves the document; it ends with the terminal that started it. `again` starts the
    same documents on the same pins, None when the server does not tell enough for that."""

    local: Address
    reach: OnTailnet | OnlyHere
    again: CommandLine | None


@dataclass(frozen=True)
class ClaimedElsewhere:
    """The repository's .limn/claims.json says that this address serves the document."""

    address: Address


@dataclass(frozen=True)
class ClaimsUnreadable:
    """The repository has a claims file that cannot be used, so nobody can tell whether another address serves the
    document."""

    file: Path
    why: Reason


@dataclass(frozen=True)
class PaperOfHome:
    """A home of this account has the document as one of its papers, whether the home runs or not. `address` is the
    paper's, None when nobody said where the home is."""

    home: InstanceName
    address: Address | None


Serving: TypeAlias = (
    RunningInstance | StoppedInstance | RunningByHand | PaperOfHome | ClaimedElsewhere | ClaimsUnreadable
)


# ── showing it to other devices ──


@dataclass(frozen=True)
class CanPublish:
    """tailscale is connected and this account can keep a service running. `login` is None on a tagged machine."""

    host: Host
    login: Login | None


@dataclass(frozen=True)
class CanForward:
    """tailscale is connected, but there is no systemd user service here (macOS): a server started by hand on the free
    port `local`, to which tailscale leads the free port `outside`."""

    host: Host
    login: Login
    local: Port
    outside: Port


@dataclass(frozen=True)
class CannotPublish:
    """Other devices cannot reach this machine through tailscale yet."""

    why: Reason


Publishing: TypeAlias = CanPublish | CanForward | CannotPublish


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
class OpenAtHome:
    """Open the document in the home that has it; `limn start` and `limn add` refuse it."""

    paper: PaperOfHome


@dataclass(frozen=True)
class RepairClaims:
    """The claims file has to be corrected first: `limn add` and `limn start` refuse while it cannot be used."""

    claims: ClaimsUnreadable


@dataclass(frozen=True)
class MoveFirst:
    """A person has to move or rename files before Limn takes the document."""

    place: ToMove


@dataclass(frozen=True)
class InstallFirst:
    """Install these, then ask again."""

    missing: tuple[Tool, ...]


@dataclass(frozen=True)
class OpenIt:
    """Nothing stands in the way."""

    place: Openable


@dataclass(frozen=True)
class AskForDocker:
    """Give this account access to the Docker that runs here, and install these, then ask again."""

    installs: tuple[Tool, ...] = ()


NextStep: TypeAlias = (
    OpenAtHome | AlreadyOpen | TurnOn | OpenElsewhere | RepairClaims | MoveFirst | InstallFirst | AskForDocker | OpenIt
)
