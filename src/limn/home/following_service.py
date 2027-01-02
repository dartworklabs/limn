"""Another branch for a paper that comes from GitHub, and GitHub for a paper that was a folder of this server
(docs/handbook/home.md, §GitHub로 바꾸기)."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from limn.home.adding_service import BUSY, GONE, PaperDesk, beside, in_the_way
from limn.home.catalogue_service import NO_BRANCH, Catalogue
from limn.home.contracts import CannotDo
from limn.home.github_parse import Repository
from limn.home.rules import main_below_root, paper_of
from limn.home.tracked_service import Tracked, tracked_at
from limn.home.values import (
    Branch,
    FolderSource,
    GithubSource,
    Inside,
    Paper,
    PaperId,
    Ready,
    ReasonCode,
    Words,
)

NO_CLONE = CannotDo(
    ReasonCode("not_on_github"), Words("이 폴더는 GitHub 저장소에서 받은 것이 아니어서 바꿀 수 없습니다.")
)


@dataclass(frozen=True)
class Followable:
    """What a paper can follow: its repository, the branches there, the one it has now or its folder is on, and that
    folder's own state, None for a paper that comes from GitHub already."""

    repository: Repository
    branches: tuple[Branch, ...]
    branch: Branch
    inside: Inside
    folder: Tracked | None


def _no_token(name: str) -> CannotDo:
    """The home reads nothing of this owner yet."""
    words = "이 서버에 %s 의 GitHub 토큰이 없습니다. 서버 관리자가 먼저 실행해야 합니다: limn home github add %s"
    owner = name.partition("/")[0]
    return CannotDo(ReasonCode("token_missing"), Words(words % (owner, owner)))


@dataclass(frozen=True)
class Follower:
    """Looks at GitHub for one paper and changes what it follows. tracked reads a folder."""

    desk: PaperDesk
    catalogue: Catalogue
    tracked: Callable[[Path], Tracked | None] = tracked_at

    def look(self, wanted: PaperId) -> Followable | CannotDo:
        """What the paper can follow. GitHub is asked now."""
        paper = self.desk.paper(wanted)
        if paper is None:
            return GONE
        if type(paper.standing) is not Ready:
            return BUSY
        match paper.source:
            case GithubSource() as source:
                return self._of(source.name, source.branch, paper.inside, None)
            case FolderSource(folder=folder):
                found = self.tracked(folder)
                return NO_CLONE if found is None else self._of(found.name, found.branch, found.inside, found)

    def _of(self, name: str, branch: Branch | None, inside: Inside, folder: Tracked | None) -> Followable | CannotDo:
        """The repository as GitHub has it. A branch it does not have gives way to its default one."""
        token = self.catalogue.token_named(name)
        if token is None:
            return _no_token(name)
        match self.catalogue.github.named(token, name):
            case CannotDo() as why:
                return why
            case Repository() as repository:
                pass
        match self.catalogue.github.branches(token, repository):
            case CannotDo() as why:
                return why
            case tuple() as branches:
                there = branch if branch is not None and branch in branches else repository.branch
                return Followable(repository, branches, there, inside, folder)

    def follow(self, wanted: PaperId, branch: Branch | None) -> CannotDo | None:
        """Have the paper follow this branch, or the one look() names. The paper stays open until all of it is here; its
        pins stay where they are, and a folder it was is left as it is."""
        found = self.look(wanted)
        match found:
            case CannotDo() as why:
                return why
            case Followable():
                pass
        chosen = found.branch if branch is None else branch
        if chosen not in found.branches:
            return NO_BRANCH
        source = GithubSource(found.repository.number, found.repository.name, chosen)

        def followed(paper: Paper) -> Paper:
            """The paper as it will be."""
            return replace(paper, source=source, inside=found.inside)

        paper = self.desk.paper(wanted)
        if paper is None:
            return GONE
        papers = self.desk.registry.now().without(wanted)
        same = paper_of(papers, source, main_below_root(followed(paper)))
        if same is not None and self.desk.paper(same.id) is not None:
            return CannotDo(ReasonCode("already_added"), Words("이미 목록에 있는 원고입니다: %s" % same.title))
        for other in self.desk.others(followed(paper)):
            if in_the_way(followed(paper), other, ()):
                return beside(other)
        return self.desk.fetch_as(wanted, found.repository.size, followed)
