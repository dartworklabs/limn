"""The papers of a home and where each stands (docs/handbook/home.md, §논문의 상태).

Only what a person decided and how the connection went is kept. That a paper is being built, or that its updates are held
up, its own server answers."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import NewType, TypeAlias

PaperId = NewType("PaperId", str)  # [a-z0-9-]{1,40}: a paper's place in addresses, never given to another paper
LinkId = NewType("LinkId", PaperId)  # of a link; no paper has it, for who sees what is kept under both alike
Title = NewType("Title", str)
Login = NewType("Login", str)
Moment = NewType("Moment", str)  # YYYY-MM-DD HH:MM:SS, this server's time
MainFile = NewType("MainFile", str)  # the manuscript's main file, below the repository's root or the folder
BuildRoot = NewType("BuildRoot", str)  # the folder a build copies, below the same root; "." for all of it
Inside = NewType("Inside", str)  # a folder below the repository's root; "." for the root
RepositoryNumber = NewType("RepositoryNumber", int)  # GitHub's own number, which a rename keeps
RepositoryName = NewType("RepositoryName", str)  # owner/name
Branch = NewType("Branch", str)
ServeArg = NewType("ServeArg", str)  # one argument of `limn serve` that an imported instance had
Url = NewType("Url", str)
InstanceName = NewType("InstanceName", str)  # as limn start takes it
PinsSeen = NewType("PinsSeen", str)  # a hash of the pins of a state folder
PinCount = NewType("PinCount", int)
Port = NewType("Port", int)
ReasonCode = NewType("ReasonCode", str)
GroupId = NewType("GroupId", str)  # of people who may see the same papers
GroupName = NewType("GroupName", str)
Words = NewType("Words", str)  # a sentence for people, in Korean
Unknown = NewType("Unknown", Mapping[str, object])  # fields of a newer version, written back as they were read


@dataclass(frozen=True)
class GithubSource:
    """A repository the home fetches itself."""

    number: RepositoryNumber
    name: RepositoryName
    branch: Branch


@dataclass(frozen=True)
class FolderSource:
    """A folder of a person's own on this server. pulled is for an imported instance that pulled its remote's main."""

    folder: Path
    pulled: bool


Source: TypeAlias = GithubSource | FolderSource


@dataclass(frozen=True)
class Connecting:
    """Its repository is being fetched."""


@dataclass(frozen=True)
class Failed:
    """It could not be fetched."""

    reason: ReasonCode
    words: Words


@dataclass(frozen=True)
class Ready:
    """Its server runs."""


@dataclass(frozen=True)
class Removed:
    """Off the list. Its pins and its id stay."""


Standing: TypeAlias = Connecting | Failed | Ready | Removed


@dataclass(frozen=True)
class Former:
    """The address an imported instance had, and the port on this machine it still comes to."""

    url: Url | None
    port: Port


@dataclass(frozen=True)
class Origin:
    """The instance a paper came from: its name, its state folder, which stays where it is, and the pins that were in it
    when the paper came. Other pins there now were made after somebody went back to it."""

    name: InstanceName
    state: Path
    pins: PinsSeen


@dataclass(frozen=True)
class Paper:
    """One paper. serve_args is what an imported instance served besides its main file (documents, pairs, label), and
    inside the folder of the repository that was its manuscript folder, which its pins count paths from. origin is the
    instance it came from, whose own config goes on naming the same manuscript. clones are the repositories its folder was
    a clone of when it could last be read: the folder may be moved or deleted, and the paper's readers stay limited."""

    id: PaperId
    standing: Standing
    source: Source
    main: MainFile
    build_root: BuildRoot
    title: Title
    added_by: Login
    added_at: Moment
    serve_args: tuple[ServeArg, ...] = ()
    former: Former | None = None
    inside: Inside = field(default_factory=lambda: Inside("."))
    origin: Origin | None = None
    clones: tuple[RepositoryName, ...] = ()
    unknown: Unknown = field(default_factory=lambda: Unknown({}))


@dataclass(frozen=True)
class Papers:
    """Every paper the home ever had, in the order they came."""

    listed: tuple[Paper, ...] = ()
    unknown: Unknown = field(default_factory=lambda: Unknown({}))

    def named(self, wanted: PaperId) -> Paper | None:
        """The paper of this id, removed or not."""
        return next((paper for paper in self.listed if paper.id == wanted), None)

    def with_paper(self, paper: Paper) -> "Papers":
        """These papers with paper in the place of the one of its id, or at the end."""
        if self.named(paper.id) is None:
            return Papers((*self.listed, paper), self.unknown)
        return Papers(tuple(paper if one.id == paper.id else one for one in self.listed), self.unknown)

    def without(self, wanted: PaperId) -> "Papers":
        """These papers as if the one of this id had never come."""
        return Papers(tuple(one for one in self.listed if one.id != wanted), self.unknown)


@dataclass(frozen=True)
class Link:
    """Another Limn's address on the list."""

    id: LinkId
    title: Title
    address: Url
    added_by: Login
    added_at: Moment
    unknown: Unknown = field(default_factory=lambda: Unknown({}))


@dataclass(frozen=True)
class Links:
    """Every link, in the order they came."""

    listed: tuple[Link, ...] = ()
    unknown: Unknown = field(default_factory=lambda: Unknown({}))
