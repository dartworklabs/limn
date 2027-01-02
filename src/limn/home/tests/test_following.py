"""A paper follows another branch, comes from GitHub where it was a folder, and goes on by itself when its branch was
rewritten or is gone."""

import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from limn.home.github_store import add_token
from limn.home.mending_service import PAUSE
from limn.home.tracked_service import tracked_at, untouched
from limn.home.values import PaperId

from helpers_fake_github import TOKEN, FakeGithub, fake_github, git
from helpers_papers_home import BOB, CAROL, Bench, bench, until

TEX = "\\documentclass{article}\n\\title{%s}\n\\begin{document}x\\end{document}\n"
FILES = {"paper/main.tex": TEX % "Heat pumps", "src/model.py": "x = 1\n"}
DRAFT = "paper/first-draft"


@pytest.fixture
def github(tmp_path: Path) -> Iterator[FakeGithub]:
    """A repository whose manuscript says more on a branch of its own than on the default one."""
    with fake_github(tmp_path / "github") as made:
        work = made.make(12, "example/Heat_Pump", FILES)
        git(work, "checkout", "-q", "-b", DRAFT)
        made.commit(work, {"paper/main.tex": TEX % "Heat pumps, a draft"}, push=True)
        yield made


@pytest.fixture
def home(tmp_path: Path, github: FakeGithub) -> Iterator[Bench]:
    """A home with the token of the repository's owner."""
    with tempfile.TemporaryDirectory(prefix="lh") as run:
        more = {"github_api": github.api, "github": github.origin}
        with bench(tmp_path, Path(run), **more) as made:
            add_token(made.data, "example", TOKEN, "2027-01-01 00:00:00")
            yield made


def work_of(github: FakeGithub) -> Path:
    """The folder a person works in."""
    return github.folder / "work" / "example" / "Heat_Pump"


def clone(home: Bench, github: FakeGithub, branch: str = DRAFT) -> Path:
    """A person's own clone in the folder papers may be in; the manuscript's folder in it."""
    into = home.papers / "mine"
    git(home.papers, "clone", "-q", "-b", branch, str(github.folder / "example" / "Heat_Pump.git"), str(into))
    return into / "paper"


def folder_paper(home: Bench, github: FakeGithub) -> tuple[str, Path]:
    """A paper of that folder, which serves it, with a pin."""
    folder = clone(home, github)
    added = home.post("/api/papers/add", {"source": "folder", "folder": str(folder), "main": "main.tex"})
    assert added.status == 202, added.body
    paper = added.json["paper"]["id"]
    until(lambda: home.line(paper)["answering"])
    (home.data / "papers" / paper / "state" / "pins.jsonl").write_text('{"id": 1}\n')
    return paper, folder


def github_paper(home: Bench, branch: str | None = None) -> str:
    """A paper of the repository, of its default branch or this one."""
    assert home.post("/api/sources/refresh").status == 202
    until(lambda: not home.get("/api/sources/github").json["busy"])
    looked(home)
    body = {"source": "github", "repository": 12, "main": "paper/main.tex"}
    added = home.post("/api/papers/add", body if branch is None else {**body, "branch": branch})
    assert added.status == 202, added.body
    until(lambda: home.line(added.json["paper"]["id"])["answering"])
    return added.json["paper"]["id"]


def looked(home: Bench, branch: str | None = None) -> dict:
    """What a look through the repository's branch finds."""
    more, query = ({}, "") if branch is None else ({"branch": branch}, "&branch=" + branch)
    asked = home.post("/api/sources/refresh", {"repository": 12, **more})
    assert asked.status == 202, asked.body
    path = "/api/sources/github/manuscripts?repository=12" + query
    until(lambda: not home.get(path).json["busy"])
    return home.get(path).json


def pins(home: Bench, paper: str) -> str:
    """What people wrote."""
    return (home.data / "papers" / paper / "state" / "pins.jsonl").read_text()


# ---------------------------------------------------------------- a branch is chosen


def test_a_branch_can_be_chosen_when_a_paper_is_added(home: Bench) -> None:
    """It is the one the manuscripts are looked for in, the one that is fetched and the one that is followed."""
    github_paper(home, DRAFT)
    line = home.line("heat-pump")
    assert (line["branch"], line["title"]) == (DRAFT, "Heat pumps, a draft")
    checkout = home.data / "papers" / "heat-pump" / "checkout"
    assert git(checkout, "rev-parse", "--abbrev-ref", "HEAD@{upstream}").strip() == "origin/" + DRAFT


def test_the_branches_are_shown_the_default_one_first(home: Bench, github: FakeGithub) -> None:
    """Each has its own manuscripts."""
    github_paper(home)
    first, other = looked(home), looked(home, DRAFT)
    assert (first["branch"], first["branches"]) == ("main", ["main", DRAFT])
    assert [one["title"] for one in first["manuscripts"]] == ["Heat pumps"]
    assert (other["branch"], [one["title"] for one in other["manuscripts"]]) == (DRAFT, ["Heat pumps, a draft"])


@pytest.mark.parametrize(
    ("branch", "status", "reason"),
    [("gone", 404, "no_such_branch"), ("--upload-pack=x", 400, "bad_field"), ("a..b", 400, "bad_field"), (3, 400, "bad_field")],
)  # fmt: skip
def test_a_branch_that_is_not_there_is_refused(home: Bench, branch: object, status: int, reason: str) -> None:
    """Nor is a word that git would read as something else."""
    github_paper(home)
    body = {"source": "github", "repository": 12, "main": "paper/main.tex", "branch": branch}
    for answer in (
        home.post("/api/papers/heat-pump/follow", {"branch": branch}),
        home.post("/api/papers/add", body),
        home.post("/api/sources/refresh", {"repository": 12, "branch": branch}),
    ):
        assert (answer.status, answer.json["reason"]) == (status, reason)


def test_a_paper_changes_its_branch_and_keeps_its_pins(home: Bench) -> None:
    """An editor may; a viewer may not."""
    paper = github_paper(home)
    (home.data / "papers" / paper / "state" / "pins.jsonl").write_text('{"id": 1}\n')
    for asks in ("branches", "follow"):
        assert home.post("/api/papers/%s/%s" % (paper, asks), {"branch": DRAFT}, CAROL).status == 403
    found = home.post("/api/papers/%s/branches" % paper, {}, BOB).json
    assert found == {"repository": "example/Heat_Pump", "branch": "main", "branches": ["main", DRAFT], "unsent": None}
    assert home.post("/api/papers/%s/follow" % paper, {"branch": DRAFT}, BOB).status == 202
    until(lambda: home.line(paper)["branch"] == DRAFT and home.line(paper)["answering"])
    assert home.line(paper)["title"] == "Heat pumps, a draft"
    assert pins(home, paper) == '{"id": 1}\n'


def test_fetching_anew_stays_on_the_branch(home: Bench) -> None:
    """It went back to the default one."""
    paper = github_paper(home, DRAFT)
    assert home.post("/api/papers/%s/refetch" % paper).status == 200
    until(lambda: not home.home.desk.busy())
    assert home.line(paper)["branch"] == DRAFT


def test_a_branch_without_the_manuscript_leaves_the_paper_as_it_was(home: Bench, github: FakeGithub) -> None:
    """And says why."""
    paper = github_paper(home)
    git(work_of(github), "checkout", "-q", "--orphan", "other")
    git(work_of(github), "rm", "-rqf", ".")
    github.commit(work_of(github), {"notes.txt": "x"}, push=True)
    assert home.post("/api/papers/%s/follow" % paper, {"branch": "other"}).status == 202
    until(lambda: home.line(paper)["sync"] is not None)
    line = home.line(paper)
    assert (line["sync"]["reason"], line["branch"], line["answering"]) == ("main_not_found", "main", True)


# ---------------------------------------------------------------- a folder becomes a repository


def test_a_folder_s_paper_comes_from_github_from_then_on(home: Bench, github: FakeGithub) -> None:
    """Its branch is the one its folder is on. The pins stay with it and go on counting from the same folder, and the
    folder is not touched."""
    paper, folder = folder_paper(home, github)
    before = {path: path.read_bytes() for path in folder.parent.rglob("*") if path.is_file()}
    found = home.post("/api/papers/%s/branches" % paper).json
    assert (found["repository"], found["branch"]) == ("example/Heat_Pump", DRAFT)
    assert found["unsent"] == {"commits": 0, "changed": [], "changed_count": 0, "new": [], "new_count": 0}
    assert home.post("/api/papers/%s/follow" % paper, {}).status == 202
    until(lambda: home.line(paper)["source"] == "github" and home.line(paper)["answering"])
    line, held = home.line(paper), home.home.desk.paper(PaperId(paper))
    assert (line["id"], line["repository"], line["branch"]) == (paper, "example/Heat_Pump", DRAFT)
    assert held is not None and (held.main, held.inside) == ("main.tex", "paper")
    assert home.home.desk.folders.manuscript(held) == home.data / "papers" / paper / "checkout" / "paper"
    assert pins(home, paper) == '{"id": 1}\n'
    assert {path: path.read_bytes() for path in folder.parent.rglob("*") if path.is_file()} == before


def test_only_an_owner_changes_what_was_a_folder(home: Bench, github: FakeGithub) -> None:
    """An editor is not told what is in it either."""
    paper, _folder = folder_paper(home, github)
    assert (home.line(paper)["can"]["follow"], home.line(paper, BOB)["can"]["follow"]) == (True, False)
    for asks in ("branches", "follow"):
        answer = home.post("/api/papers/%s/%s" % (paper, asks), {}, BOB)
        assert (answer.status, answer.json["reason"]) == (403, "not_allowed")


def test_what_github_does_not_have_is_named_first(home: Bench, github: FakeGithub) -> None:
    """A commit nobody pushed, a changed file, a new one, and a figure that git was told to ignore although the
    manuscript uses it: what people see would lack them."""
    paper, folder = folder_paper(home, github)
    github.commit(folder.parent, {".gitignore": "/paper/figures/\n*.log\n", "paper/images/map.pdf": "x"})
    (folder / "main.tex").write_text(
        TEX % "Changed" + "\\includegraphics[width=1cm]{figures/flow}\\includegraphics{map}\n"
    )
    (folder / "figures").mkdir()
    for name in ("figures/flow.pdf", "figures/unused.pdf", "figures/map.pdf", "main.log", "table.tex"):
        (folder / name).write_text("x")
    unsent = home.post("/api/papers/%s/branches" % paper).json["unsent"]
    assert (unsent["commits"], unsent["changed"], sorted(unsent["new"])) == (
        1,
        ["main.tex"],
        ["figures/flow.pdf", "table.tex"],
    )


def test_a_branch_that_was_never_pushed_gives_way_to_the_default_one(home: Bench, github: FakeGithub) -> None:
    """And is said to be missing there."""
    paper, folder = folder_paper(home, github)
    git(folder, "checkout", "-q", "-b", "mine-alone")
    found = home.post("/api/papers/%s/branches" % paper).json
    assert (found["branch"], found["unsent"]["commits"]) == ("main", None)


def test_a_folder_that_is_no_clone_says_so(home: Bench) -> None:
    """There is nothing to follow."""
    paper = home.add("plain")
    answer = home.post("/api/papers/%s/follow" % paper, {})
    assert (answer.status, answer.json["reason"]) == (409, "not_on_github")


def test_without_a_token_the_command_that_helps_is_named(home: Bench, github: FakeGithub) -> None:
    """The home reads nothing of this owner."""
    paper, _folder = folder_paper(home, github)
    (home.data / "github.json").unlink()
    answer = home.post("/api/papers/%s/follow" % paper, {})
    assert answer.json["reason"] == "token_missing"
    assert "limn home github add example" in answer.json["error"]


def test_one_manuscript_does_not_become_two_papers(home: Bench, github: FakeGithub) -> None:
    """The repository's is on the list already."""
    github_paper(home)
    folder = clone(home, github)
    added = home.post("/api/papers/add", {"source": "folder", "folder": str(folder), "main": "main.tex"})
    if added.status == 202:  # the list tells a folder and a repository apart
        answer = home.post("/api/papers/%s/follow" % added.json["paper"]["id"], {})
        assert (answer.status, answer.json["reason"]) == (409, "already_added")


# ---------------------------------------------------------------- it goes on by itself


def test_a_rewritten_branch_is_fetched_anew_by_itself(home: Bench, github: FakeGithub) -> None:
    """Nobody has to press anything, and it is not done over and over."""
    paper = github_paper(home, DRAFT)
    work, mender = work_of(github), home.home.mender
    clock = [0.0]
    mender.clock = lambda: clock[0]
    git(work, "checkout", "-q", "--orphan", "fresh")
    github.commit(work, {"paper/main.tex": TEX % "Rewritten"})
    git(work, "push", "-q", "--force", "origin", "fresh:" + DRAFT)
    home.summary(paper, sync={"state": "blocked", "reason": "diverged"})
    home.home.summaries.forget(PaperId(paper))
    mender.look()
    until(lambda: home.line(paper)["title"] == "Rewritten" and home.line(paper)["answering"])
    until(lambda: not home.home.desk.busy())
    asked = len(github.asked)
    home.home.summaries.forget(PaperId(paper))  # that of the server before, which the list goes on with for a moment
    until(lambda: home.line(paper)["answering"])
    mender.look()
    assert len(github.asked) == asked and not home.home.desk.busy()
    clock[0] = PAUSE
    mender.look()
    until(lambda: len(github.asked) > asked)


def test_a_branch_that_was_merged_and_deleted_gives_way_to_the_default_one(home: Bench, github: FakeGithub) -> None:
    """GitHub deletes it once its work is merged."""
    paper = github_paper(home, DRAFT)
    work = work_of(github)
    git(work, "push", "-q", "origin", DRAFT + ":main")
    home.summary(paper, sync={"state": "error", "reason": "fetch_failed"})
    home.home.summaries.forget(PaperId(paper))
    home.home.mender.look()
    assert home.line(paper)["branch"] == DRAFT and not home.home.desk.busy()  # GitHub only did not answer once
    git(work, "push", "-q", "origin", ":" + DRAFT)
    home.home.mender.clock = lambda: 1e9
    home.home.summaries.forget(PaperId(paper))
    home.home.mender.look()
    until(lambda: home.line(paper)["branch"] == "main" and home.line(paper)["answering"])
    assert home.line(paper)["title"] == "Heat pumps, a draft"


@pytest.mark.parametrize("how", ["commit", "change"])
def test_work_in_the_home_s_own_checkout_is_not_thrown_away(home: Bench, github: FakeGithub, how: str) -> None:
    """Nobody should work there, and who did loses nothing without having said so."""
    paper = github_paper(home)
    checkout = home.data / "papers" / paper / "checkout"
    assert untouched(checkout)
    if how == "commit":
        github.commit(checkout, {"paper/main.tex": TEX % "Mine"})
    else:
        (checkout / "paper" / "main.tex").write_text(TEX % "Mine")
    home.summary(paper, sync={"state": "blocked", "reason": "diverged"})
    home.home.summaries.forget(PaperId(paper))
    home.home.mender.look()
    assert not home.home.desk.busy()
    assert "Mine" in (checkout / "paper" / "main.tex").read_text()


def test_a_remote_elsewhere_is_not_github(tmp_path: Path, github: FakeGithub) -> None:
    """Its name alone says nothing of who has it there."""
    work = work_of(github)
    git(work, "remote", "set-url", "origin", "git@gitlab.example.com:example/heat-pump.git")
    assert tracked_at(work / "paper") is None
    git(work, "remote", "set-url", "origin", "git@github-work:example/heat-pump.git")
    found = tracked_at(work / "paper")
    assert found is not None and (found.name, found.inside) == ("example/heat-pump", "paper")
