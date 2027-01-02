"""How one paper's server is started (docs/handbook/home.md, §홈과 논문 서버 사이): its folders, its launch file and its
command line."""

import posixpath
from collections.abc import Callable
from dataclasses import dataclass
from os.path import realpath
from pathlib import Path

from limn.home.contracts import CannotDo, CannotLaunch, Launched
from limn.home.manuscript_service import led_away
from limn.home.supervisor_service import python_command
from limn.home.values import FolderSource, GithubSource, Paper, PaperId, ReasonCode, ServeArg, Words
from limn.platform.files import atomic_write
from limn.runtime.home_launch import HomeLaunch
from limn.security.values import AuthProvider, HostEntry

SOCKET_PATH_MAX = 100  # what every system takes of a unix socket's address (104 bytes on macOS, 108 on Linux)
BODY = "본문"  # a single document's name, as a server of its own calls it

LED_AWAY = CannotDo(
    ReasonCode("leads_outside"),
    Words(
        "원고 폴더가 저장소 밖을 가리키는 링크입니다. 저장소의 링크를 고치세요."
        " 서버 폴더의 논문은 고친 뒤 그 폴더에서 git pull을 하고 다시 시작하세요."
    ),
)

Command = Callable[..., tuple[str, ...]]


@dataclass(frozen=True)
class Folders:
    """The home's folders: data is kept and backed up, run holds sockets and launch files and ends with the home."""

    data: Path
    run: Path

    def paper(self, paper: PaperId) -> Path:
        """Everything the home keeps of a paper."""
        return self.data / "papers" / paper

    def checkout(self, paper: PaperId) -> Path:
        """The repository the home fetched."""
        return self.paper(paper) / "checkout"

    def state(self, paper: PaperId) -> Path:
        """The paper's pins."""
        return self.paper(paper) / "state"

    def manuscript(self, paper: Paper) -> Path:
        """The folder the paper's main file is below."""
        match paper.source:
            case GithubSource():
                return self.checkout(paper.id) / paper.inside
            case FolderSource(folder=folder):
                return folder


@dataclass(frozen=True)
class HomeFacts:
    """What every paper's launch file says alike. key is this run's secret between the home and its servers."""

    key: str
    port: int
    provider: AuthProvider
    public_hosts: tuple[HostEntry, ...]
    turns: int
    ui_lang: str | None = None


@dataclass(frozen=True)
class Launcher:
    """Starts a paper's server. taken answers why the manuscript is another server's, or None; settle puts the home's
    settings into a checkout it fetched."""

    folders: Folders
    facts: HomeFacts
    taken: Callable[[Paper], CannotDo | None]
    settle: Callable[[GithubSource, Path], bool]
    command: Command = python_command

    def __call__(self, paper: Paper) -> Launched | CannotLaunch:
        """The command line, its launch file written; or why the paper's server may not run now."""
        manuscript = self.folders.manuscript(paper)
        real = Path(realpath(manuscript))  # the server refuses any other, should a link come in between
        if led_away(manuscript, paper.main, paper.build_root) or Path(realpath(manuscript)) != real:
            return CannotLaunch(LED_AWAY.words, LED_AWAY.reason)
        if not real.is_dir():  # asked last: the answer does not tell whether there is anything where a link leads
            return CannotLaunch(Words("원고 폴더가 없습니다: %s" % manuscript))
        match paper.source:
            case GithubSource() as source if not self.settle(source, self.folders.checkout(paper.id)):
                return CannotLaunch(Words("받은 저장소의 설정을 쓸 수 없습니다: %s" % manuscript))
            case GithubSource() | FolderSource():
                pass
        if (taken := self.taken(paper)) is not None:
            return CannotLaunch(taken.words, taken.reason)
        socket, launch = self.folders.run / (paper.id + ".sock"), self.folders.run / (paper.id + ".json")
        if len(str(socket).encode()) > SOCKET_PATH_MAX:
            return CannotLaunch(Words("소켓 경로가 너무 깁니다: %s" % socket))
        says = HomeLaunch(
            paper=paper.id,
            key=self.facts.key,
            socket=socket,
            access=self.folders.data / "access",
            port=self.facts.port,
            provider=self.facts.provider,
            public_hosts=self.facts.public_hosts,
            pull_branch=_followed(paper),
            turns_folder=self.folders.run / "turns",
            turns=self.facts.turns,
        )
        atomic_write(launch, says.text(), 0o600, settled=False)
        state = self.folders.state(paper.id)
        args = ["serve", "--home", str(launch), "--manuscript", str(real), "--state-dir", str(state)]
        if _pulls(paper):
            args.append("--git-pull")
        if self.facts.ui_lang is not None and "--ui-lang" not in paper.serve_args:
            args += ["--ui-lang", self.facts.ui_lang]
        line = self.command(*args, *documents_of(paper))
        return Launched(tuple(ServeArg(part) for part in line), socket, state)


def _pulls(paper: Paper) -> bool:
    """Whether the paper's server takes the remote's new commits."""
    match paper.source:
        case GithubSource():
            return True
        case FolderSource(pulled=pulled):
            return pulled


def _followed(paper: Paper) -> str | None:
    """The branch the server may pull although it is not main: that of a checkout nobody else works in."""
    match paper.source:
        case GithubSource(branch=branch):
            return branch
        case FolderSource():
            return None


def documents_of(paper: Paper) -> tuple[str, ...]:
    """The document arguments: an imported instance's own, or the one manuscript with the folder its build copies."""
    if paper.serve_args:
        return tuple(paper.serve_args)
    main = posixpath.relpath(paper.main, paper.build_root)
    return ("--doc", "main=%s:%s::%s" % (BODY, paper.build_root, main))
