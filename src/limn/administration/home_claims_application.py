"""Whether a paper of a home may be served there (docs/handbook/home.md, §한 원고는 한 곳에서): what its repository's claims
say, and whether another instance of this account serves it already. Two servers of one manuscript split its pins."""

import contextlib
import io
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from limn.administration.doctor_service import instances
from limn.administration.document_claims_application import served_documents
from limn.administration.document_claims_parse import ClaimsMalformed, origin_text, parse_origin
from limn.administration.document_claims_rules import (
    ClaimedElsewhere,
    ClaimedHere,
    ClaimedOnThisMachine,
    Origin,
    OwnAddresses,
    Unclaimed,
)
from limn.administration.document_claims_service import judged_in, repositories, repository_root, unusable_files
from limn.runtime.args import ServeOptions, serve_parser
from limn.runtime.startup import StartupRefused, git_remote_url

REMOTE = re.compile(r".*[/:]([^/:]+/[^/:]+?)(?:\.git)?/?")  # the end of a clone's address: owner/name


@dataclass(frozen=True)
class AtHome:
    """Where a paper of a home is reached: the home's address (None while nobody said it), the paper's id, and the address
    it had before it came to the home."""

    home: str | None
    paper: str
    former: str | None = None

    def own(self, claimed: Origin) -> bool:
        """Whether a claim's address is this paper's. While the home's own address is not known, any home's address of a
        paper of this id is taken for it: a wrong yes lets two homes serve it, a wrong no would stop this one."""
        for address in (None if self.home is None else "%s/p/%s/" % (self.home, self.paper), self.former):
            match None if address is None else parse_origin(address):
                case Origin() as origin if origin == claimed:
                    return True
                case Origin() | ClaimsMalformed() | None:
                    pass
        return self.home is None and claimed.paper == self.paper


def documents_in(manuscript: Path, args: Sequence[str]) -> list[tuple[str, Path]]:
    """The (key, main file) documents that `limn serve` serves of manuscript with these arguments, none when it would
    refuse them: its own start then says why."""
    options = ServeOptions("")
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            parsed, _unknown = serve_parser("", "", "").parse_known_args(
                ["--manuscript", str(manuscript), *args], options
            )
    except SystemExit:
        return []
    match served_documents(manuscript, parsed.doc, parsed.main, parsed.doc_build):
        case StartupRefused():
            return []
        case list() as served:
            return served


def paper_claimed(
    home: str | None, manuscript: Path, args: Sequence[str], paper: str, former: str | None
) -> str | None:
    """Why the home at this address (None: not known) may not serve these documents of manuscript as paper, in Korean,
    or None: the claims file of their repository names another address for one of them, or cannot be used. former is the
    address the paper had before it came to the home."""
    here = AtHome(home, paper, former)
    repos = repositories(manuscript, documents_in(manuscript, args))
    for unusable in unusable_files(repos):
        return "이 저장소의 .limn/claims.json 을 읽을 수 없습니다: %s" % unusable.reason
    nobody = OwnAddresses(frozenset(), frozenset(), ())
    for found in judged_in(repos, nobody):
        match found.judged.verdict:
            case ClaimedElsewhere(claim=claim) | ClaimedOnThisMachine(claim=claim):
                if not here.own(claim.origin):
                    return "이 원고는 다른 Limn이 맡고 있습니다: %s (저장소의 .limn/claims.json)" % origin_text(
                        claim.origin
                    )
            case ClaimedHere() | Unclaimed():
                pass
    return None


def _repository_name(root: Path) -> str | None:
    """owner/name of the remote a clone at root follows."""
    url = git_remote_url(root)
    found = None if url is None else REMOTE.fullmatch(url)
    return None if found is None else found[1].lower()


def instance_serving(manuscript: Path, args: Sequence[str], repository: str | None, main: str) -> str | None:
    """The name of an instance of this account that serves one of these documents, or None. repository is owner/name of a
    repository the home fetches itself: then an instance counts whose own clone of it serves the file main."""
    files = {file.resolve() for _key, file in documents_in(manuscript, args)} if repository is None else set[Path]()
    for instance in instances(served_documents):
        if files & instance.documents:
            return instance.name
        if repository is None:
            continue
        for document in instance.documents:
            root = repository_root(document.parent)
            if root is None or document.relative_to(root).as_posix() != main:
                continue
            if _repository_name(root) == repository.lower():
                return instance.name
    return None
