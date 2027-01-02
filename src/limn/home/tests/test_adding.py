"""Papers come onto the list, are fetched anew and leave it: from a repository and from a folder of this server."""

import errno
import json
import os
import re
import subprocess
import tempfile
import threading
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from limn.home import adding_service, credential_run, launch_service, manuscript_service
from limn.home.adding_service import Added
from limn.home.contracts import CannotLaunch, Chosen, Listening, OtherHome, OtherInstance, Starting, Stopped
from limn.home.github_store import add_token
from limn.home.launch_service import LED_AWAY
from limn.home.readers_service import Adder
from limn.home.values import InstanceName, Login, MainFile, Origin, PaperId, PinsSeen
from limn.platform.files import hold_exclusively
from limn.runtime.paths import SERVE_LOCK_FILE

import helpers_papers_home
from helpers_fake_github import TOKEN, FakeGithub, fake_github, git
from helpers_papers_home import ALICE, BOB, CAROL, DAVE, Bench, bench, until, write_people

TEX = "\\documentclass{article}\n\\title{%s}\n\\begin{document}x\\end{document}\n"
FILES = {
    "paper/main.tex": TEX % "Heat pumps",
    "paper/chapters/one.tex": "\\section{One}\n",
    "notes/main.tex": TEX % "Notes",
    "src/model.py": "x = 1\n",
}


@pytest.fixture
def github(tmp_path: Path) -> Iterator[FakeGithub]:
    """A GitHub with one repository of code and two manuscripts."""
    with fake_github(tmp_path / "github") as made:
        made.make(12, "example/Heat_Pump", FILES)
        yield made


@pytest.fixture
def home(tmp_path: Path, github: FakeGithub) -> Iterator[Bench]:
    """A home with the token of its owner."""
    with tempfile.TemporaryDirectory(prefix="lh") as run:
        more = {"github_api": github.api, "github": github.origin}
        with bench(tmp_path, Path(run), **more) as made:
            add_token(made.data, "example", TOKEN, "2027-01-01 00:00:00")
            yield made


def listed(home: Bench) -> dict:
    """The repositories, asked for and waited for."""
    assert home.post("/api/sources/refresh").status == 202
    until(lambda: not home.get("/api/sources/github").json["busy"])
    return home.get("/api/sources/github").json


def searched(home: Bench, number: int = 12) -> dict:
    """A repository's manuscripts, asked for and waited for."""
    path = "/api/sources/github/manuscripts?repository=%d" % number
    assert home.post("/api/sources/refresh", {"repository": number}).status == 202
    until(lambda: not home.get(path).json["busy"])
    return home.get(path).json


def add(home: Bench, main: str = "paper/main.tex", login: str = BOB, **more: object) -> dict:
    """Ask for a manuscript of the repository."""
    answer = home.post("/api/papers/add", {"source": "github", "repository": 12, "main": main, **more}, login)
    return {"status": answer.status, **answer.json}


def connected(home: Bench, **more: object) -> str:
    """A paper of the repository that is there; its id."""
    listed(home)
    added = add(home, **more)
    assert added["status"] == 202, added
    settled(home, added["paper"]["id"])
    return added["paper"]["id"]


def settled(home: Bench, paper: str) -> dict:
    """The paper's line once it is no longer being fetched and its server answers, or once it failed."""

    def done() -> bool:
        """Whether nothing goes on."""
        line = home.line(paper)
        return line["state"] == "failed" or line["answering"]

    until(done)
    return home.line(paper)


def once_more(home: Bench, paper: str, what: str) -> None:
    """Ask again for what was asked for before. What the first one did is seen a moment before its turn is over, and the
    home answers that it is busy until then."""
    until(lambda: home.post("/api/papers/%s/%s" % (paper, what)).status == 200)


# ---------------------------------------------------------------- what can be added


def test_repositories_are_listed_when_a_person_asks(home: Bench, github: FakeGithub) -> None:
    """Looking at the list asks GitHub nothing."""
    assert home.get("/api/home").json["sources"] == {"github": True, "folders": True}
    assert home.get("/api/sources/github").json["checked"] is None
    assert github.asked == []
    found = listed(home)
    assert found["problems"] == []
    assert [(one["id"], one["name"], one["added"]) for one in found["repositories"]] == [(12, "example/Heat_Pump", 0)]


def test_manuscripts_are_found_wherever_they_are_in_the_repository(home: Bench) -> None:
    """With their titles, and not the files they read."""
    listed(home)
    found = searched(home)
    assert found["error"] is None
    assert {one["main"]: one["title"] for one in found["manuscripts"]} == {
        "paper/main.tex": "Heat pumps",
        "notes/main.tex": "Notes",
    }


def test_a_token_that_ran_out_is_named_and_not_shown(home: Bench, github: FakeGithub) -> None:
    """The page says whose it was; the repositories it had stay."""
    listed(home)
    github.token = "another"
    found = listed(home)
    assert [(one["owner"], one["reason"]) for one in found["problems"]] == [("example", "token_expired")]
    assert len(found["repositories"]) == 1
    github.token, github.down = TOKEN, 500
    assert [one["reason"] for one in listed(home)["problems"]] == ["github_unreachable"]


# ---------------------------------------------------------------- a repository


def test_a_repository_s_manuscript_opens_under_the_repository_s_name(home: Bench) -> None:
    """Its server gets the folder the manuscript needs, pulls the repository and keeps its pins apart from it."""
    paper = connected(home)
    line = home.line(paper)
    assert (paper, line["title"], line["repository"], line["branch"]) == (
        "heat-pump", "Heat pumps", "example/Heat_Pump", "main",
    )  # fmt: skip
    folder = home.data / "papers" / paper
    args = json.loads((folder / "state" / "args.json").read_text())
    assert args[args.index("--manuscript") + 1] == str(folder / "checkout")
    assert args[args.index("--doc") + 1] == "main=본문:paper::main.tex"
    assert "--git-pull" in args
    assert git(folder / "checkout", "log", "--oneline").count("\n") == 1


def test_two_manuscripts_of_one_repository_are_two_papers(home: Bench) -> None:
    """Each has an address of its own."""
    first = connected(home)
    second = add(home, "notes/main.tex")
    assert (first, second["paper"]["id"]) == ("heat-pump", "heat-pump-2")
    assert listed(home)["repositories"][0]["added"] == 2
    placed = {one["main"]: one["added"] for one in searched(home)["manuscripts"]}
    assert placed == {"paper/main.tex": "heat-pump", "notes/main.tex": "heat-pump-2"}


def test_a_repository_one_may_not_see_is_not_there(home: Bench) -> None:
    """A second paper of it would show the first one's files. Who sees the first may add one, as limited as it is."""
    paper = connected(home, login=ALICE)
    assert home.post("/api/papers/%s/readers" % paper, {"readers": {"people": [BOB], "groups": []}}).status == 200
    people = {ALICE: "owner", BOB: "editor", CAROL: "viewer", DAVE: "editor"}
    write_people(home.data, people)
    assert home.get("/api/sources/github", DAVE).json["repositories"] == []
    path = "/api/sources/github/manuscripts?repository=12"
    missing = "/api/sources/github/manuscripts?repository=99"
    for answer, other in (
        (home.get(path, DAVE), home.get(missing, DAVE)),
        (
            home.post("/api/sources/refresh", {"repository": 12}, DAVE),
            home.post("/api/sources/refresh", {"repository": 99}, DAVE),
        ),
    ):
        assert (answer.status, answer.body) == (other.status, other.body)
    refused, other = add(home, "notes/main.tex", DAVE), add(home, "notes/main.tex", DAVE, repository=99)
    assert refused == other and refused["reason"] == "token_missing"
    assert searched(home)["readers"] == {"people": [BOB], "groups": []}
    second = add(home, "notes/main.tex", BOB)["paper"]["id"]
    assert home.get("/api/papers/%s/readers" % second, BOB).json == {
        "readers": {"people": [BOB], "groups": []},
        "shared": True,
        "unread": False,
    }
    assert home.get("/api/papers", DAVE).json["papers"] == []
    home.home.desk.free = lambda _folder: 0  # a full disk is no way to tell either
    assert add(home, "notes/main.tex", DAVE) == other
    (home.data / "access" / "readers.json").write_text("{")
    assert home.get(path, DAVE).body == home.get(missing, DAVE).body


def test_a_hidden_repository_looks_like_none_while_a_folder_cannot_be_read(home: Bench) -> None:
    """Nobody then knows what is limited, and the answer does not say so. The owner is told where it lies."""
    folder = home.manuscript("clone")
    git(folder, "init", "-q")
    (folder / ".git" / "config").write_text("[remote")
    added = home.home.desk.add_folder(folder, MainFile("main.tex"), Adder(Login(ALICE), None, Chosen()))
    assert type(added) is Added
    listed(home)
    paths = ["/api/sources/github/manuscripts?repository=%d" % number for number in (12, 99)]
    assert home.get(paths[0], BOB).body == home.get(paths[1], BOB).body
    other = connected(home, login=ALICE)
    for paper, unread in ((added.paper.id, True), (other, False)):
        said = home.get("/api/papers/%s/readers" % paper).json
        assert (said["shared"], said["unread"]) == (False, unread)


@pytest.mark.parametrize("what", ["moved", "no longer a clone"])
def test_a_limited_folder_stays_known_for_its_repository_when_it_is_gone(home: Bench, what: str) -> None:
    """A disk that is not there, a folder somebody moved: the files are of the same repository."""
    folder = home.manuscript("clone")
    git(folder, "init", "-q")
    git(folder, "remote", "add", "origin", "https://github.com/example/heat_pump")
    added = home.home.desk.add_folder(folder, MainFile("main.tex"), Adder(Login(ALICE), None, Chosen()))
    assert type(added) is Added and added.paper.clones == ("example/heat_pump",)
    (folder if what == "moved" else folder / ".git").rename(home.papers.parent / "away")
    home.forget_clones()
    listed(home)
    assert home.get("/api/sources/github", BOB).json["repositories"] == []
    assert add(home, "notes/main.tex", BOB)["reason"] == "token_missing"


def test_the_folders_are_read_once_for_an_addition(home: Bench) -> None:
    """git is asked before the list is held, and nothing is asked again while it is."""
    first = home.manuscript("first")
    home.home.desk.add_folder(first, MainFile("main.tex"), Adder(Login(ALICE), None, Chosen()))
    desk, asked = home.home.desk, list[tuple[Path, bool]]()
    change, holding = desk.registry.change, [False]

    def look(folder: Path) -> frozenset[str]:
        """Note who waits for the answer."""
        asked.append((folder, holding[0]))
        return frozenset()

    def held(step: object) -> object:
        """Change the list, and know it."""
        holding[0] = True
        try:
            return change(step)
        finally:
            holding[0] = False

    desk.readers = replace(desk.readers, repositories=look)
    desk.registry.change = held
    second = home.manuscript("second")
    assert type(desk.add_folder(second, MainFile("main.tex"), Adder(Login(ALICE), None, Chosen()))) is Added
    assert {folder for folder, _ in asked} >= {first, second}
    assert not [folder for folder, waiting in asked if waiting]


def test_a_repository_that_was_renamed_into_a_hidden_one_is_not_fetched(home: Bench, github: FakeGithub) -> None:
    """The home's list still had its older name, which says nothing of the hidden paper. Who sees that one may add it."""
    folder = home.manuscript("clone")
    git(folder, "init", "-q")
    git(folder, "remote", "add", "origin", "https://github.com/example/new")
    home.home.desk.add_folder(folder, MainFile("main.tex"), Adder(Login(ALICE), None, Chosen()))
    listed(home)
    github.rename(12, "example/New")
    failed = settled(home, add(home)["paper"]["id"])
    assert (failed["state"], failed["reason"]) == ("failed", "token_missing")
    assert not list((home.data / "papers" / failed["id"]).glob("checkout*"))
    assert settled(home, add(home, "notes/main.tex", ALICE)["paper"]["id"])["state"] == "ready"


def test_a_first_fetching_waits_for_github_to_say_the_name(home: Bench, github: FakeGithub) -> None:
    """git still follows an old name. Nobody gets the files by it, so that the answer tells nobody of a hidden paper; a
    paper that is there already is fetched anew by the name it has."""
    listed(home)
    there = connected(home)
    github.down = 502
    home.post("/api/papers/%s/refetch" % there)
    until(lambda: not home.home.desk.busy())
    assert home.line(there)["sync"] is None and home.line(there)["answering"]
    for login in (ALICE, BOB):
        failed = settled(home, add(home, "notes/main.tex", login)["paper"]["id"])
        assert (failed["state"], failed["reason"]) == ("failed", "github_unreachable"), login
        home.home.desk.forget(Added(next(one for one in home.home.desk.listed() if one.id == failed["id"]), None))


@pytest.mark.parametrize("place", ["paper", "paper/main.tex", ".git"])
def test_a_repository_whose_manuscript_is_a_link_out_of_it_is_not_opened(
    home: Bench, github: FakeGithub, place: str
) -> None:
    """Every other paper lies beside the folder it is fetched to."""
    work = github.make(13, "example/trap", {"other/main.tex": TEX % "Trap", "paper/x.tex": "x"})
    if place == "paper/main.tex":
        (work / place).symlink_to("../../../other/checkout/main.tex")
    else:
        git(work, "rm", "-q", "-r", "paper")
        (work / "paper").symlink_to("../../other/checkout" if place == "paper" else ".git")
    github.commit(work, {}, push=True)
    other = home.data / "papers" / "other" / "checkout"
    other.mkdir(parents=True)
    (other / "main.tex").write_text(TEX % "Hidden")
    listed(home)
    made = home.post("/api/papers/add", {"source": "github", "repository": 13, "main": "paper/main.tex"}, BOB).json
    line = settled(home, made["paper"]["id"])
    assert (line["state"], line["reason"]) == ("failed", "leads_outside")
    assert "Hidden" not in json.dumps(line)


def test_a_folder_that_a_link_leads_out_of_its_repository_is_not_started(home: Bench) -> None:
    """Somebody pushed the link, and somebody else pulled it. The same paper opens again when it is gone."""
    folder = home.manuscript("clone/paper")
    git(folder.parent, "init", "-q")
    added = home.home.desk.add_folder(folder, MainFile("main.tex"), Adder(Login(ALICE)))
    assert type(added) is Added
    settled(home, added.paper.id)
    folder.rename(home.papers / "was")
    folder.symlink_to(home.data)
    home.post("/api/papers/%s/restart" % added.paper.id)
    until(lambda: home.line(added.paper.id)["reason"] == "leads_outside")
    folder.unlink()
    (home.papers / "was").rename(folder)
    once_more(home, added.paper.id, "restart")
    until(lambda: home.line(added.paper.id)["answering"])


@pytest.mark.parametrize("to", ["other", "nothing", "itself"])
@pytest.mark.parametrize("what", ["paper", "paper/main.tex"])
def test_a_manuscript_led_away_while_its_server_was_off_says_so(home: Bench, what: str, to: str) -> None:
    """The list names the link, not a server that fell over, whether or not there is anything where it leads. It shows no
    title of the other paper, and its repository is not taken for this paper's."""
    folder = home.manuscript("clone/paper")
    git(folder.parent, "init", "-q")
    added = home.home.desk.add_folder(folder, MainFile("main.tex"), Adder(Login(ALICE)))
    assert type(added) is Added
    settled(home, added.paper.id)
    other = home.manuscript("other")
    (other / "main.tex").write_text(TEX % "Hidden")
    git(other, "init", "-q")
    git(other, "remote", "add", "origin", "https://github.com/example/hidden")
    place = folder.parent / what
    place.rename(home.papers / "was")
    target = other if to == "other" else home.papers / "nothing"
    place.symlink_to(place if to == "itself" else target / "main.tex" if what.endswith("tex") else target)
    home.forget_clones()
    home.post("/api/papers/%s/restart" % added.paper.id)
    until(lambda: home.line(added.paper.id)["reason"] == "leads_outside", within=5)
    assert home.line(added.paper.id)["title"] != "Hidden"
    assert "hidden" not in (home.data / "papers.json").read_text()


def test_a_folder_that_became_a_link_after_the_look_holds_no_manuscript(
    home: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The link comes between the look at the folder and the reading."""
    folder, other = home.manuscript("mine"), home.manuscript("other")

    def looked(_folder: Path, *_names: str) -> bool:
        """Find nothing wrong, and have the link put in place."""
        folder.rename(home.papers / "was")
        folder.symlink_to(other)
        return False

    monkeypatch.setattr(manuscript_service, "led_away", looked)
    assert manuscript_service.manuscript_at(folder, MainFile("main.tex")) is None


def test_a_link_that_stood_only_before_the_look_holds_no_manuscript(
    home: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The link is there when the folder's place is taken and gone when it is looked at; nor does a server start on it."""
    folder, other, was = home.manuscript("mine"), home.manuscript("other"), home.papers / "was"
    added = home.home.desk.add_folder(folder, MainFile("main.tex"), Adder(Login(ALICE)))
    assert type(added) is Added
    settled(home, added.paper.id)

    def looked(_folder: Path, *_names: str) -> bool:
        """Put the real folder back, and find nothing wrong."""
        folder.unlink()
        was.rename(folder)
        return False

    def led() -> None:
        """Put the link in the folder's place."""
        folder.rename(was)
        folder.symlink_to(other)

    monkeypatch.setattr(manuscript_service, "led_away", looked)
    led()
    assert manuscript_service.manuscript_at(folder, MainFile("main.tex")) is None
    monkeypatch.setattr(launch_service, "led_away", looked)
    led()
    assert home.home.supervisor._launch(added.paper) == CannotLaunch(LED_AWAY.words, LED_AWAY.reason)


def test_the_repository_of_a_limited_folder_is_not_there_either(home: Bench) -> None:
    """A folder of this machine that is a clone of it shows the same files."""
    folder = home.manuscript("clone")
    subprocess.run(["git", "init", "-q", folder], check=True)
    remote = "git@github.com:example/heat_pump.git"
    subprocess.run(["git", "-C", folder, "remote", "add", "origin", remote], check=True)
    adder = Adder(Login(ALICE), None, Chosen())
    assert type(home.home.desk.add_folder(folder, MainFile("main.tex"), adder)) is Added
    listed(home)
    assert home.get("/api/sources/github", BOB).json["repositories"] == []
    assert add(home, "notes/main.tex", BOB)["reason"] == "token_missing"
    assert searched(home)["readers"] == {"people": [], "groups": []}


@pytest.mark.parametrize("how", ["rewritten", "copied", "worktree", "unreadable"])
def test_a_limited_folder_is_known_for_a_clone_however_it_came_about(home: Bench, how: str) -> None:
    """By an address that git rewrites, through a clone on this machine, in a second work tree. One that git cannot read
    may be a clone of anything."""
    first = home.manuscript("first")
    git(first, "init", "-q")
    git(first, "add", ".")
    git(first, "-c", "user.name=a", "-c", "user.email=a@example.com", "commit", "-q", "-m", "x")
    git(first, "remote", "add", "origin", "https://github.com/example/heat_pump")
    folder = home.papers / "second"
    match how:
        case "rewritten":
            folder = first
            git(first, "remote", "set-url", "origin", "lab:pump")
            git(first, "config", "url.git@github.com:example/heat_.insteadOf", "lab:")
        case "copied":
            subprocess.run(["git", "clone", "-q", str(first), str(folder)], check=True)
        case "worktree":
            git(first, "worktree", "add", "-q", "--detach", str(folder))
        case _:
            folder = first
            (first / ".git" / "config").write_text("[remote")
    added = home.home.desk.add_folder(folder, MainFile("main.tex"), Adder(Login(ALICE), None, Chosen()))
    assert type(added) is Added
    listed(home)
    assert home.get("/api/sources/github", BOB).json["repositories"] == []
    assert add(home, "notes/main.tex", BOB)["reason"] == "token_missing"
    assert len(home.get("/api/sources/github").json["repositories"]) == 1
    home.post("/api/papers/%s/readers" % added.paper.id, {"readers": None})
    assert add(home, "notes/main.tex", BOB)["status"] == 202


def test_an_editor_chooses_who_sees_the_paper_they_add(home: Bench) -> None:
    """And sees it themselves."""
    write_people(home.data, {ALICE: "owner", BOB: "editor", CAROL: "viewer", DAVE: "editor"})
    listed(home)
    added = add(home, readers={"people": [CAROL], "groups": []})
    assert (added["status"], added["paper"]["seen_by"]) == (202, 3)
    seen = {login: len(home.get("/api/papers", login).json["papers"]) for login in (ALICE, BOB, CAROL, DAVE)}
    assert seen == {ALICE: 1, BOB: 1, CAROL: 1, DAVE: 0}


def test_whoever_could_not_choose_its_readers_cannot_by_bringing_a_paper_back(home: Bench) -> None:
    """A paper of somebody else's stays theirs to open."""
    write_people(home.data, {ALICE: "owner", BOB: "editor", CAROL: "viewer", DAVE: "editor"})
    paper = connected(home, login=ALICE)
    home.post("/api/papers/%s/readers" % paper, {"readers": {"people": [BOB], "groups": []}})
    assert home.post("/api/papers/%s/remove" % paper).status == 200
    refused = add(home, readers={"people": [CAROL], "groups": []})
    assert (refused["status"], refused["reason"]) == (403, "not_allowed")
    assert add(home, readers=None)["status"] == 202
    assert home.post("/api/papers/%s/readers" % paper, {"readers": None}, BOB).status == 403
    seen = {login: len(home.get("/api/papers", login).json["papers"]) for login in (BOB, CAROL, DAVE)}
    assert seen == {BOB: 1, CAROL: 0, DAVE: 0}


def test_people_who_add_one_manuscript_at_once_get_one_paper(home: Bench) -> None:
    """The others hear that it is there."""
    listed(home)
    answers: list[dict] = []
    threads = [threading.Thread(target=lambda: answers.append(add(home))) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(one["status"] for one in answers) == [202] + [409] * 7
    assert {one.get("reason") for one in answers if one["status"] == 409} == {"already_added"}
    assert len(home.get("/api/papers").json["papers"]) == 1


def test_what_cannot_be_fetched_says_why_and_can_be_tried_again(home: Bench, github: FakeGithub) -> None:
    """A file that is not there, a repository that is gone, then one that is back."""
    listed(home)
    missing = add(home, "paper/none.tex")["paper"]["id"]
    assert (settled(home, missing)["state"], home.line(missing)["reason"]) == ("failed", "main_not_found")
    assert not (home.data / "papers" / missing / "checkout").exists()
    bare = github.folder / "example" / "Heat_Pump.git"
    away = bare.rename(github.folder / "away")
    del github.numbers[12]
    gone = add(home)["paper"]["id"]
    assert settled(home, gone)["reason"] == "repository_not_found"
    assert home.line(gone, BOB)["can"]["retry"]
    assert not home.line(gone, CAROL)["can"]["retry"]
    away.rename(bare)
    github.numbers[12] = "example/Heat_Pump"
    assert home.post("/api/papers/%s/retry" % gone, login=BOB).status == 200
    until(lambda: home.line(gone)["answering"])


def test_a_renamed_repository_is_followed_by_its_number(home: Bench, github: FakeGithub) -> None:
    """Fetching it again asks GitHub what it is called now; the paper's address stays."""
    paper = connected(home)
    github.rename(12, "example/Other")
    assert home.post("/api/papers/%s/refetch" % paper).status == 200
    until(lambda: home.line(paper)["repository"] == "example/Other" and home.line(paper)["answering"])
    checkout = home.data / "papers" / paper / "checkout"
    assert git(checkout, "config", "remote.origin.url").strip().endswith("example/Other.git")


def test_fetching_anew_keeps_the_pins(home: Bench, github: FakeGithub) -> None:
    """A history that was rewritten is taken whole; what people wrote is in another folder."""
    paper = connected(home)
    pins = home.data / "papers" / paper / "state" / "pins.jsonl"
    pins.write_text('{"id": 1}\n')
    work = github.folder / "work" / "example" / "Heat_Pump"
    git(work, "checkout", "-q", "--orphan", "fresh")
    github.commit(work, {"paper/main.tex": TEX % "Rewritten"})
    git(work, "push", "-q", "--force", "origin", "fresh:main")
    assert home.post("/api/papers/%s/refetch" % paper, login=CAROL).status == 403
    assert home.post("/api/papers/%s/refetch" % paper, login=BOB).status == 200
    until(lambda: home.line(paper)["title"] == "Rewritten" and home.line(paper)["answering"])
    assert pins.read_text() == '{"id": 1}\n'
    assert not [f for f in (home.data / "papers" / paper).iterdir() if f.name.startswith("checkout.")]


def test_a_fetch_that_fails_leaves_the_paper_open_and_says_so(home: Bench, github: FakeGithub) -> None:
    """What was there stays there."""
    paper = connected(home)
    (github.folder / "example" / "Heat_Pump.git").rename(github.folder / "away")
    assert home.post("/api/papers/%s/refetch" % paper).status == 200
    until(lambda: home.line(paper)["sync"] is not None)
    assert home.line(paper)["sync"]["reason"] == "clone_failed"
    assert home.get("/p/%s/x" % paper).status == 200


def test_no_filter_runs_over_what_was_fetched(
    home: Bench, github: FakeGithub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Git LFS would fetch files of any size from any address the repository names; its pointers stay as they are."""
    ran = tmp_path / "ran"
    # The account's own file: the home hands git no GIT_CONFIG_* variable.
    (tmp_path / ".gitconfig").write_text(
        '[filter "lfs"]\n\tsmudge = touch %s && cat\n\tclean = cat\n\trequired = true\n' % ran
    )
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    github.make(
        13, "example/big", {"main.tex": TEX % "Big", ".gitattributes": "*.bin filter=lfs\n", "a.bin": "pointer"}
    )
    listed(home)
    added = home.post("/api/papers/add", {"source": "github", "repository": 13, "main": "main.tex"}).json
    paper = added["paper"]["id"]
    assert settled(home, paper)["answering"]
    checkout = home.data / "papers" / paper / "checkout"
    assert (checkout / "a.bin").read_text() == "pointer"
    assert not ran.exists(), "the filter ran while the repository was fetched"
    (checkout / "a.bin").unlink()
    subprocess.run(["git", "checkout", "-q", "."], cwd=checkout, check=True, timeout=30)
    assert not ran.exists()


def test_a_manuscript_another_server_has_is_not_added(home: Bench) -> None:
    """Two servers of one manuscript split its pins: the repository's own word, and this account's other instances."""
    listed(home)
    home.others["example/Heat_Pump"] = OtherInstance(InstanceName("heat"), None)
    refused = add(home)
    assert (refused["status"], refused["reason"]) == (409, "claimed_elsewhere")
    assert "heat" in refused["error"]
    home.others.clear()
    home.claims["heat-pump"] = "이 원고는 다른 Limn이 맡고 있습니다."
    paper = add(home)["paper"]["id"]
    assert settled(home, paper)["reason"] == "claimed_elsewhere"
    assert not (home.data / "papers" / paper / "checkout").exists()


def test_a_paper_is_not_started_beside_another_server_of_it(home: Bench) -> None:
    """An instance that was set up since is seen when the paper starts; the one the paper came from is no other."""
    paper = home.add("heat")
    home.others[str(home.papers / "heat")] = OtherInstance(InstanceName("heat-old"), home.papers / "none")
    assert home.post("/api/papers/%s/restart" % paper).status == 200
    until(lambda: home.line(paper)["stopped"])
    line = home.line(paper)
    assert (line["reason"], "heat-old" in line["error"]) == ("claimed_elsewhere", True)
    assert home.get("/p/%s/api/pins" % paper).status == 503
    origin = Origin(InstanceName("heat-old"), home.papers / "none", PinsSeen(""))
    home.home.desk._put(paper, lambda held: replace(held, origin=origin))
    once_more(home, paper, "restart")
    until(lambda: home.line(paper)["answering"])


def test_the_instance_a_paper_came_from_is_in_its_way_while_it_runs(home: Bench, tmp_path: Path) -> None:
    """Somebody went back to it, and then a backup brought the paper back. One that only has its name is another."""
    paper, state = home.add("heat"), tmp_path / "heat-old"
    state.mkdir()
    origin = Origin(InstanceName("heat-old"), state, PinsSeen(""))
    home.home.desk._put(paper, lambda held: replace(held, origin=origin))
    place = str(home.papers / "heat")
    home.others[place] = OtherInstance(InstanceName("heat-old"), state)
    running = hold_exclusively(state / SERVE_LOCK_FILE)
    assert home.post("/api/papers/%s/restart" % paper).status == 200
    until(lambda: home.line(paper)["stopped"])
    assert home.line(paper)["reason"] == "claimed_elsewhere"
    running.release()
    once_more(home, paper, "restart")
    until(lambda: home.line(paper)["answering"])
    home.others[place] = OtherInstance(InstanceName("heat-old"), tmp_path / "another")
    once_more(home, paper, "restart")
    until(lambda: home.line(paper)["stopped"])


def test_two_homes_do_not_have_one_manuscript(home: Bench, tmp_path: Path) -> None:
    """It is not added while the other home lists it. Where both list it, as after a backup was put back in another
    home, the one that serves it goes on."""
    folder, state = home.manuscript("pump"), tmp_path / "state"
    state.mkdir()
    home.others[str(folder)] = OtherHome(InstanceName("lab-2"), PaperId("pump"), state)
    refused = home.post("/api/papers/add", {"source": "folder", "folder": str(folder), "main": "main.tex"})
    assert (refused.status, refused.json["reason"]) == (409, "claimed_elsewhere")
    assert "limn home remove pump --home lab-2" in refused.json["error"]
    paper = home.add("heat")
    home.others[str(home.papers / "heat")] = OtherHome(InstanceName("lab-2"), PaperId("heat"), state)
    assert home.post("/api/papers/%s/restart" % paper).status == 200
    until(lambda: home.line(paper)["answering"])
    running = hold_exclusively(state / SERVE_LOCK_FILE)
    once_more(home, paper, "restart")
    until(lambda: home.line(paper)["stopped"])
    running.release()


def test_two_homes_that_start_together_do_not_both_serve_one_manuscript(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After a reboot, when both lists have it. The stand-in servers take their state folder as the real ones do."""
    take = (
        "import fcntl, os, sys\n"
        "state = sys.argv[sys.argv.index('--state-dir') + 1]\n"
        "lock = os.open(state + '/.serve.lock', os.O_RDWR | os.O_CREAT)\n"
        "fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
    )
    monkeypatch.setattr(helpers_papers_home, "CHILD", take + helpers_papers_home.CHILD)
    shared, wanted = {"one_start": tmp_path / "homes.lock"}, PaperId("heat")
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
    with (
        tempfile.TemporaryDirectory(prefix="lh") as one,
        tempfile.TemporaryDirectory(prefix="lh") as two,
        bench(tmp_path / "a", Path(one), **shared) as a,
        bench(tmp_path / "b", Path(two), **shared) as b,
    ):
        for home in (a, b):
            home.add("heat")
        for home, other, name in ((a, b, "lab-b"), (b, a, "lab-a")):
            state = other.data / "papers" / "heat" / "state"
            home.others[str(home.papers / "heat")] = OtherHome(InstanceName(name), wanted, state)
            home.home.supervisor.stop(wanted)
        for _ in range(3):
            for home in (a, b):
                home.home.desk.begin(wanted)
            until(lambda: not any(type(home.home.desk.reach(wanted)) is Starting for home in (a, b)))
            kinds = {type(home.home.desk.reach(wanted)) for home in (a, b)}
            assert kinds == {Listening, Stopped}
            for home in (a, b):
                home.home.supervisor.stop(wanted)
                until(lambda home=home: not home.home.desk.busy())


def test_a_fault_while_fetching_is_told_and_can_be_tried_again(home: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nobody waits for the thread that fetches, and a list that says "fetching" for ever helps nobody."""
    listed(home)
    cloner = home.home.desk.cloner

    def full(*_args: object) -> object:
        """A disk without room."""
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(home.home.desk, "cloner", SimpleNamespace(clone=full))
    paper = add(home)["paper"]["id"]
    line = settled(home, paper)
    assert (line["state"], line["reason"], line["can"]["retry"]) == ("failed", "disk_full", True)
    assert any("No space left" in said for said in home.said)
    monkeypatch.setattr(home.home.desk, "cloner", cloner)
    assert home.post("/api/papers/%s/remove" % paper).status == 200
    assert add(home)["paper"]["id"] == paper  # a new try, not the old failure
    until(lambda: home.line(paper)["answering"])


def test_a_fault_of_this_machine_is_told_without_its_folders(home: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    """Everybody reads the list; the log is the administrator's."""
    listed(home)
    cloner = home.home.desk.cloner

    def denied(*_args: object) -> object:
        """A folder that cannot be written."""
        raise PermissionError(errno.EACCES, "Permission denied", str(home.data))

    monkeypatch.setattr(home.home.desk, "cloner", SimpleNamespace(clone=denied))
    paper = add(home)["paper"]["id"]
    line = settled(home, paper)
    assert (line["reason"], str(home.data) in line["error"]) == ("clone_failed", False)
    assert any(str(home.data) in said for said in home.said)
    monkeypatch.setattr(home.home.desk, "cloner", cloner)
    assert home.post("/api/papers/%s/retry" % paper).status == 200
    until(lambda: home.line(paper)["answering"])


def test_a_fault_while_fetching_anew_leaves_the_paper_open(home: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    """Its server had ended already; it runs again over what was there, and the note goes after a while."""
    paper = connected(home)

    def failing(*_args: object) -> None:
        """No exchange."""
        raise OSError("read-only file system")

    monkeypatch.setattr(adding_service, "replace_checkout", failing)
    assert home.post("/api/papers/%s/refetch" % paper).status == 200
    until(lambda: home.line(paper)["sync"] is not None and home.line(paper)["answering"])
    sync = home.line(paper)["sync"]
    assert (sync["reason"], sync["diverged"]) == ("clone_failed", False)
    monkeypatch.setattr(adding_service, "NOTE_FOR", -1.0)
    once_more(home, paper, "refetch")
    until(lambda: not home.home.desk.busy())
    assert home.line(paper)["sync"] is None


def test_what_changes_while_a_repository_is_fetched_stays_changed(home: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only what the fetching tells is written over the paper."""
    paper = connected(home)
    desk, fetched = home.home.desk, home.home.desk._fetched

    def slow(*args: object, **more: object) -> object:
        """Somebody settles the paper's old address meanwhile."""
        ready = fetched(*args, **more)
        desk._put(paper, lambda held: replace(held, added_by=CAROL))
        return ready

    monkeypatch.setattr(desk, "_fetched", slow)
    assert home.home.busy() is False
    assert home.post("/api/papers/%s/refetch" % paper).status == 200
    assert home.home.busy()
    until(lambda: not desk.busy())
    assert desk.paper(paper).added_by == CAROL


def test_a_home_that_was_killed_between_two_steps_goes_on(home: Bench) -> None:
    """The pins were aside and nothing in their place; the repository too."""
    paper = connected(home)
    folder = home.data / "papers" / paper
    (folder / "state" / "pins.jsonl").write_text('{"id": 7}\n')
    home.home.supervisor.stop(paper)
    (folder / "state").rename(folder / "state.before-20270101-090000")
    (folder / "checkout").rename(folder / "checkout.old")
    home.home.desk.start()
    until(lambda: home.line(paper)["answering"])
    assert (folder / "state" / "pins.jsonl").read_text() == '{"id": 7}\n'
    assert sum("put back after an interruption" in said for said in home.said) == 2


def test_a_disk_that_is_nearly_full_takes_no_repository(home: Bench, github: FakeGithub) -> None:
    """Said before anything is fetched."""
    github.sizes[12] = 1 << 50
    listed(home)
    refused = add(home)
    assert (refused["status"], refused["reason"]) == (507, "disk_full")
    assert home.get("/api/papers").json["papers"] == []


# ---------------------------------------------------------------- the token


def test_the_token_is_in_one_file_alone(home: Bench) -> None:
    """Neither the repository's settings, nor the log, nor an answer, nor a command line has it."""
    paper = connected(home)
    searched(home)
    for path in home.data.rglob("*"):
        if path.is_file() and path.name != "github.json":
            assert TOKEN.encode() not in path.read_bytes(), path
    assert (home.data / "github.json").stat().st_mode & 0o777 == 0o600
    for answer in ("/api/home", "/api/papers", "/api/sources/github"):
        assert TOKEN not in home.get(answer).body.decode()
    assert TOKEN not in "".join(home.said)
    settings = git(home.data / "papers" / paper / "checkout", "config", "--local", "--get-all", "credential.helper")
    first, ours = settings.split("\n")[:2]
    assert first == ""
    assert "credential_run.py" in ours and "github.json" in ours


@pytest.mark.parametrize(
    ("question", "answered"),
    [
        ("protocol=https\nhost=github.com\npath=example/heat.git\n", True),
        ("protocol=https\nhost=github.com\npath=EXAMPLE/heat.git\n", True),
        ("protocol=http\nhost=github.com\npath=example/heat.git\n", False),
        ("protocol=https\nhost=github.com.evil.example\npath=example/heat.git\n", False),
        ("protocol=https\nhost=github.com\npath=another/heat.git\n", False),
        ("protocol=https\nhost=github.com\n", False),
        ("", False),
    ],
)
def test_git_gets_the_token_for_its_owner_s_repositories_only(tmp_path: Path, question: str, answered: bool) -> None:
    """Another host, another owner and a question without a repository get nothing."""
    add_token(tmp_path, "example", TOKEN, "2027-01-01 00:00:00")
    held = json.loads((tmp_path / "github.json").read_text())
    assert (TOKEN in credential_run.answer(question, held)) == answered


def test_git_is_answered_by_the_program_itself(tmp_path: Path) -> None:
    """As git runs it: one word, the question on its input; storing and erasing change nothing."""
    import sys

    add_token(tmp_path, "example", TOKEN, "2027-01-01 00:00:00")
    file = tmp_path / "github.json"
    program = [sys.executable, "-I", credential_run.__file__, str(file)]
    question = "protocol=https\nhost=github.com\npath=example/heat.git\n"
    got = subprocess.run([*program, "get"], input=question, capture_output=True, text=True, timeout=20, check=True)
    assert got.stdout == "username=x-access-token\npassword=%s\n" % TOKEN
    before = file.read_bytes()
    for word in ("store", "erase"):
        done = subprocess.run([*program, word], input=question, capture_output=True, text=True, timeout=20, check=True)
        assert done.stdout == ""
    assert file.read_bytes() == before


# ---------------------------------------------------------------- a folder


def test_only_folders_the_administrator_named_can_be_connected(home: Bench, tmp_path: Path) -> None:
    """Nor what a link in one of them leads to."""
    inside = home.manuscript("inside")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "main.tex").write_text(TEX % "Secret")
    (home.papers / "link").symlink_to(outside)
    (home.manuscript("sly") / "main.tex").unlink()
    (home.papers / "sly" / "main.tex").symlink_to(outside / "main.tex")
    assert [one["folder"] for one in home.get("/api/sources/folders").json["folders"]] == [str(inside)]

    def reason(folder: Path | str, main: str = "main.tex") -> str:
        """Why it was refused."""
        answer = home.post("/api/papers/add", {"source": "folder", "folder": str(folder), "main": main})
        assert answer.status in (400, 403, 404), answer.body
        return answer.json["reason"]

    assert reason(outside) == "folder_not_allowed"
    assert reason(home.papers / "link") == "folder_not_allowed"
    assert reason(home.papers / ".." / "outside") == "folder_not_allowed"
    assert reason(home.papers / "sly") == "main_not_found"
    assert reason(inside, "none.tex") == "main_not_found"
    for main in ("../outside/main.tex", "/etc/passwd", ".git/x.tex", "main.pdf", "a:b.tex", ""):
        assert reason(inside, main) == "bad_field", main


def test_a_folder_s_paper_follows_no_remote(home: Bench) -> None:
    """A person works in it: the server never changes its files."""
    paper = home.add("inside")
    args = json.loads((home.data / "papers" / paper / "state" / "args.json").read_text())
    assert "--git-pull" not in args


# ---------------------------------------------------------------- off the list and back


def test_a_paper_comes_back_with_its_pins_and_its_address(home: Bench) -> None:
    """Taking it off deletes the copy of the repository and nothing people wrote."""
    paper = connected(home)
    folder = home.data / "papers" / paper
    (folder / "state" / "pins.jsonl").write_text('{"id": 1}\n')
    assert home.post("/api/papers/%s/remove" % paper).status == 200
    until(lambda: not (folder / "checkout").exists())
    assert home.get("/p/%s/" % paper).status == 404
    assert home.get("/api/papers").json["papers"] == []
    former = {one["main"]: (one["added"], one["former"]) for one in searched(home)["manuscripts"]}
    assert former["paper/main.tex"] == (None, paper)
    back = add(home)
    assert (back["paper"]["id"], back["restored"]) == (paper, True)
    until(lambda: home.line(paper)["answering"])
    assert (folder / "state" / "pins.jsonl").read_text() == '{"id": 1}\n'


def test_one_manuscript_is_one_paper_from_a_folder_above_it_too(home: Bench) -> None:
    """One that was taken off comes back with the folder its pins count their paths from."""
    inner = home.manuscript("heat/paper")
    wide = {"source": "folder", "folder": str(home.papers / "heat"), "main": "paper/main.tex"}
    near = {"source": "folder", "folder": str(inner), "main": "main.tex"}
    paper = home.post("/api/papers/add", wide).json["paper"]["id"]
    assert home.post("/api/papers/add", near).json["reason"] == "already_added"
    until(lambda: home.line(paper)["answering"])
    assert home.post("/api/papers/%s/remove" % paper).status == 200
    back = home.post("/api/papers/add", near).json
    assert (back["restored"], back["paper"]["id"]) == (True, paper)
    assert (back["paper"]["folder"], back["paper"]["main"], back["paper"]["build_root"]) == (
        str(home.papers / "heat"), "paper/main.tex", "paper",
    )  # fmt: skip


def test_who_may_take_a_paper_off(home: Bench) -> None:
    """Who added it while it has no pin, and an owner always. Without an answer about the pins only an owner may."""
    paper = home.add("heat", BOB, {"pins": 1})
    (home.data / "access" / "people.json").write_text(
        json.dumps(
            {
                "version": 1,
                "people": [
                    {"login": ALICE, "name": "A", "role": "owner"},
                    {"login": BOB, "name": "B", "role": "editor"},
                    {"login": CAROL, "name": "C", "role": "editor"},
                ],
            }
        )
    )
    path = "/api/papers/%s/remove" % paper
    assert not home.line(paper, BOB)["can"]["remove"]
    assert home.post(path, login=BOB).json["reason"] == "has_pins"
    home.summary(paper, pins=0)
    assert home.line(paper, BOB)["can"]["remove"]
    assert not home.line(paper, CAROL)["can"]["remove"]
    assert home.post(path, login=CAROL).status == 403
    home.home.supervisor.stop(paper)
    home.home.summaries.forget(paper)
    assert home.post(path, login=BOB).status == 403
    assert home.post(path, login=ALICE).status == 200
    assert home.post(path, login=ALICE).status == 404


def test_a_paper_whose_server_keeps_dying_is_started_by_a_person(home: Bench) -> None:
    """The list says so, and a press starts it."""
    paper = home.add("heat")
    home.home.supervisor.stop(paper)
    home.home.summaries.forget(paper)
    line = home.line(paper)
    assert (line["stopped"], line["reason"], line["can"]["restart"]) == (True, "crashed", True)
    assert home.post("/api/papers/%s/restart" % paper, login=BOB).status == 200
    until(lambda: home.line(paper)["answering"])


def test_a_paper_is_started_again_once_however_often_it_is_asked_for(home: Bench) -> None:
    """Every press would end the server that the one before it is waiting for."""
    paper = home.add("heat")
    with home.home.desk.apart(paper):
        answers = [home.post("/api/papers/%s/restart" % paper, login=BOB) for _ in range(3)]
        home.home.desk.begin(paper)
    assert [(one.status, one.json.get("reason")) for one in answers] == [(200, None), (409, "busy"), (409, "busy")]
    until(lambda: home.line(paper)["answering"])


def test_a_new_paper_shows_its_step_until_its_first_pdf(home: Bench) -> None:
    """Building, drawing, then open; a first build that fails is a connection that failed."""
    paper = home.add("heat", summary={"cover": None, "building": True, "build": {"phase": "latex"}})
    assert (home.line(paper)["state"], home.line(paper)["step"]) == ("ready", "build")
    home.summary(paper, cover=None, building=True, build={"phase": "render"})
    assert home.line(paper)["step"] == "link"
    home.summary(paper, cover=None, last_build={"state": "fail", "errors": [{"msg": "Undefined control sequence"}]})
    line = home.line(paper)
    assert (line["state"], line["reason"], line["can"]["retry"]) == ("failed", "build_failed", True)
    assert "Undefined control sequence" in line["error"]
    home.summary(paper, last_build={"state": "fail", "errors": []})
    assert (home.line(paper)["step"], home.line(paper)["stale"]) == (None, True)


def test_a_paper_of_markdown_alone_is_ready_without_a_page(home: Bench) -> None:
    """It has no PDF to wait for."""
    paper = home.add("heat", summary={"cover": None, "opens": True})
    line = home.line(paper)
    assert (line["state"], line["step"], line["answering"], line["cover"]) == ("ready", None, True, None)


def test_a_server_that_hangs_can_be_started_again(home: Bench) -> None:
    """It takes connections, so it has not stopped; one that is starting or builds its first PDF is left alone."""
    paper = home.add("heat")
    assert home.line(paper)["answering"]
    home.summary(paper, hang=6)
    line = home.line(paper)
    assert (line["answering"], line["stopped"], line["starting"], line["can"]["restart"]) == (False, False, False, True)
    assert not home.line(paper, CAROL)["can"]["restart"]
    home.summary(paper, cover=None, building=True)
    until(lambda: home.line(paper)["step"] == "build")
    assert not home.line(paper)["can"]["restart"]


def test_a_file_whose_name_is_no_text_is_passed_over(home: Bench) -> None:
    """The list of folders is JSON, which cannot hold such a name."""
    folder = home.manuscript("heat")
    try:
        (Path(os.fsdecode(os.fsencode(folder) + b"/\xff.tex"))).write_text(TEX % "odd")
    except OSError as error:
        if error.errno != errno.EILSEQ:
            raise
        pytest.skip("this file system takes no such name")
    (Path(os.fsdecode(os.fsencode(home.papers) + b"/\xfe"))).mkdir()
    (Path(os.fsdecode(os.fsencode(home.papers) + b"/\xfe/main.tex"))).write_text(TEX % "odd")
    assert [one["main"] for one in home.get("/api/sources/folders").json["folders"]] == ["main.tex"]


def test_the_list_puts_what_waits_for_me_first(home: Bench) -> None:
    """Then what changed last."""
    for name, more in {
        "old": {"updated": "2027-01-01T08:00:00+09:00"},
        "new": {"updated": "2027-01-01T12:00:00+09:00"},
        "mine": {"updated": "2027-01-01T07:00:00+09:00", "review": {BOB: 2}},
    }.items():
        home.add(name, summary=more)
    order = [[one["id"] for one in home.get("/api/papers", login).json["papers"]] for login in (ALICE, BOB)]
    assert order == [["new", "old", "mine"], ["mine", "new", "old"]]
    moment = home.line("new")["updated"]
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", moment)
