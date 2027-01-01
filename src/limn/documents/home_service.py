"""What a home's list of papers shows of this paper (docs/handbook/home.md, §논문 목록): its first page, the version on
screen and who made it, what the build and the remote watch are doing, and its pins."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

from limn.documents.needs import BuildFacts
from limn.platform.git import git
from limn.platform.json_parse import is_list, is_object
from limn.runtime.documents import Doc

Json = dict[str, object]


@dataclass(frozen=True)
class Made:
    """When the commit on screen was made, and by whom; both empty when git does not say."""

    at: str
    by: str


def commit_made(manuscript: Path, head: str) -> Made:
    """The time and the author of commit head of the repository that holds manuscript."""
    asked = [
        "log",
        "-1",
        "--date=format-local:%Y-%m-%d %H:%M:%S",
        "--format=%cd%x00%an",
        "--end-of-options",
        head,
        "--",
    ]
    rc, said, _ = git(asked, str(manuscript))
    at, _, by = said.strip().partition("\0")
    return Made(at, by[:200]) if rc == 0 else Made("", "")


def first_page(meta: Mapping[str, object], doc: str | None = None) -> str | None:
    """The path of the first page's image in the build on screen, below the paper's own address; None before a build, and
    for a document that has no pages. doc is the key of a document other than the first."""
    pages = meta["pages"]
    first = pages[0] if is_list(pages) and pages else None
    if not is_object(first):
        return None
    path = "pages/%s/%s" % (quote(str(meta["pages_build"])), quote(str(first["name"])))
    return path if doc is None else "%s?doc=%s" % (path, quote(doc, safe=""))


@dataclass
class HomeSummary:
    """The answers of one paper server to its home. builds and sync_status are what the document reads use, for the
    documents of the state folder state at dpi; pins
    says how many pins are open and whose wait for a word. from_commits is set for a checkout the home made, whose
    updates are its commits; a folder of a person's own is as new as its PDF, and by nobody in particular."""

    manuscript: Path
    state: Path
    dpi: int
    docs: Sequence[Doc]
    builds: BuildFacts
    sync_status: Callable[[], Mapping[str, object]]
    pins: Callable[[], Json]
    from_commits: bool
    _made: dict[str, Made] = field(
        default_factory=dict
    )  # the commit on screen alone: it is asked for every few seconds

    def _updated(self, meta: Mapping[str, object]) -> Made:
        """When what is on screen was made, and by whom."""
        built_at, head = str(meta["built_at"]), str(meta["head"])
        built = Made("" if built_at == "?" else built_at, "")
        if not self.from_commits or head in ("", "?"):
            return built
        made = self._made.get(head)
        if made is None:
            made = commit_made(self.manuscript, head)
            self._made.clear()
            self._made[head] = made
        return made if made.at else built

    def __call__(self) -> Json:
        """The summary now. Reads; starts nothing."""
        builds = [self.builds.summary(doc, self.state, self.dpi) for doc in self.docs]
        meta = builds[0].meta
        made = self._updated(meta)
        pages = [
            first_page(build.meta, doc.key if number else None)
            for number, (doc, build) in enumerate(zip(self.docs, builds, strict=True))
        ]
        cover = next((page for page in pages if page is not None), None)
        return {
            "updated": made.at or None,
            "by": made.by or None,
            "cover": cover,
            "opens": cover is not None or any(doc.renders_in_browser for doc in self.docs),
            "building": any(build.brief["building"] is True for build in builds),
            "build": meta["build"],
            "last_build": meta["last_build"],
            "sync": dict(self.sync_status()),
            **self.pins(),
        }
