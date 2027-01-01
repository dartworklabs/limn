"""A repository fetched whole into a folder of the home (docs/handbook/home.md, §논문 추가)."""

import shlex
import shutil
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from limn.home import credential_run
from limn.home.contracts import CannotDo
from limn.home.values import GithubSource, ReasonCode, Words
from limn.platform.git import git, git_until

GITHUB = "https://github.com/"
LONGEST = 3 * 3600.0
SILENCE = 60.0
ROOM = 5 << 30  # bytes left on the disk, at least
ROOM_TIMES = 3  # the repository's size as GitHub gives it, its files written out beside its history

# Files of Git LFS stay the pointers they are in the history: its filter would fetch them from whatever address the
# repository names, as large as they come.
NO_LFS = (("filter.lfs.smudge", ""), ("filter.lfs.process", ""), ("filter.lfs.required", "false"))

TIMED_OUT = CannotDo(
    ReasonCode("clone_timeout"), Words("1분 동안 아무것도 받지 못해 그만두었습니다. 다시 시도해 보세요.")
)
FAILED = CannotDo(ReasonCode("clone_failed"), Words("저장소를 받지 못했습니다. 잠시 뒤 다시 시도해 보세요."))


@dataclass(frozen=True)
class Cloned:
    """The repository is there."""


@dataclass(frozen=True)
class Cloner:
    """Fetches repositories. tokens is github.json, which only git's credential question reads; origin is where GitHub's
    repositories are, which a test answers from this disk."""

    tokens: Path
    origin: str = GITHUB

    def helper(self) -> str:
        """git's credential.helper setting: the program that reads the token, and no token."""
        words = (sys.executable, "-I", str(Path(credential_run.__file__).resolve()), str(self.tokens))
        return "!" + shlex.join(words)

    def url(self, source: GithubSource) -> str:
        """The repository's address."""
        return self.origin + source.name + ".git"

    def clone(self, stop: threading.Event, source: GithubSource, into: Path) -> Cloned | CannotDo:
        """Fetch the branch of source with its whole history into the new folder `into`. Nothing stays of one that
        failed. An account's own credential helpers are put aside first: git tells them of a token that worked, and one
        of them may write it to the disk."""
        shutil.rmtree(into, ignore_errors=True)
        into.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        args = [*self._credentials(), "clone", "--progress", "--single-branch", "--branch", source.branch]
        status = git_until(stop, [*args, "--", self.url(source), str(into)], into.parent, LONGEST, SILENCE)
        if status == 0 and self.settle(source, into):
            return Cloned()
        shutil.rmtree(into, ignore_errors=True)
        return TIMED_OUT if status is None else FAILED

    def _credentials(self) -> list[str]:
        """The settings of one git command."""
        filters = ("%s=%s" % setting for setting in NO_LFS)
        given = ("credential.helper=", "credential.helper=" + self.helper(), "credential.useHttpPath=true", *filters)
        return [part for setting in given for part in ("-c", setting)]

    def settle(self, source: GithubSource, checkout: Path) -> bool:
        """Write into the checkout's own settings where it is fetched from and how git gets the token, for the fetches
        its paper's server makes. Done at every start: the program's place changes with an update of Limn."""
        here = (
            ("remote.origin.url", self.url(source)),
            ("credential.helper", ""),
            ("credential.useHttpPath", "true"),
            *NO_LFS,
        )
        done = [git(["config", "--local", "--replace-all", name, value], checkout)[0] == 0 for name, value in here]
        added = git(["config", "--local", "--add", "credential.helper", self.helper()], checkout)[0] == 0
        return all(done) and added


def room_for(folder: Path, size: int, free: Callable[[Path], int] | None = None) -> CannotDo | None:
    """Why a repository of this size (KiB) does not fit on the disk of folder, or None."""
    left = free(folder) if free is not None else shutil.disk_usage(folder).free
    needed = max(ROOM, size * 1024 * ROOM_TIMES)
    if left >= needed:
        return None
    words = "서버의 디스크에 자리가 부족합니다: %.0f GB가 필요한데 %.1f GB가 남았습니다." % (
        needed / (1 << 30),
        left / (1 << 30),
    )
    return CannotDo(ReasonCode("disk_full"), Words(words))
