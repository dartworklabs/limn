"""Who sees which paper: one that a person may not see is not there for them, by whatever way they ask."""

import json
import re
import socket
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from limn.administration.member_state import member_add, member_remove
from limn.home.contracts import Chosen, NotSaid
from limn.home.front_http import anyone, editors, owners, people
from limn.home.readers_service import Adder
from limn.home.values import GroupId, Login, MainFile, PaperId
from limn.security.readers_parse import ReaderBook

from helpers_papers_home import ALICE, BOB, CAROL, DAVE, ELSEWHERE, Answer, Bench, bench, until, write_people

EVE, FRED = "eve@example.com", "fred@example.com"  # an editor and a viewer besides the helpers' people
TEX = "\\documentclass{article}\n\\begin{document}x\\end{document}\n"
ROLES = {ALICE: "owner", BOB: "editor", CAROL: "viewer", EVE: "editor", FRED: "viewer"}


@pytest.fixture
def home(tmp_path: Path) -> Iterator[Bench]:
    """A home of five people."""
    with tempfile.TemporaryDirectory(prefix="lh") as run, bench(tmp_path, Path(run)) as made:
        write_people(made.data, ROLES)
        yield made


def limit(home: Bench, paper: str, *people: str, groups: tuple[str, ...] = (), login: str = ALICE) -> Answer:
    """Let only these see the paper."""
    readers = {"people": list(people), "groups": list(groups)}
    return home.post("/api/papers/%s/readers" % paper, {"readers": readers}, login)


def group(home: Bench, name: str, *people: str) -> str:
    """A new group's id."""
    made = home.post("/api/groups/add", {"name": name, "people": list(people)})
    assert made.status == 200, made.body
    return made.json["group"]["id"]


def token_of(home: Bench, login: str) -> dict[str, str]:
    """The header of an agent of this person."""
    code = home.post("/api/agents/code", login=login).json["code"]
    made = home.post("/api/agents/redeem", {"code": code, "device": "laptop"}, login=None).json
    return {"Authorization": "Bearer " + made["token"]}


def ids(home: Bench, login: str | None = ALICE, **more: object) -> set[str]:
    """The papers the list names."""
    return {one["id"] for one in home.get("/api/papers", login, **more).json["papers"]}


# ---------------------------------------------------------------- who sees what


def test_a_paper_is_open_to_everybody_until_somebody_limits_it(home: Bench) -> None:
    """Then its readers and the owners see it, and it says how many they are."""
    paper, other = home.add("heat"), home.add("cold")
    assert home.line(paper, FRED)["seen_by"] is None
    assert limit(home, paper, CAROL).status == 200
    for login, seen in ((ALICE, True), (CAROL, True), (BOB, False), (EVE, False), (FRED, False)):
        assert ids(home, login) == ({paper, other} if seen else {other}), login
        assert home.get("/p/%s/api/meta" % paper, login).status == (200 if seen else 404), login
    assert home.line(paper, CAROL)["seen_by"] == 2
    assert home.post("/api/papers/%s/readers" % paper, {"readers": None}).status == 200
    assert ids(home, FRED) == {paper, other}


@pytest.mark.parametrize("login", [BOB, CAROL])
def test_a_paper_one_may_not_see_is_answered_as_one_that_is_not_there(home: Bench, login: str) -> None:
    """The same words, status and headers, whatever is asked of it: nobody can tell that it exists."""
    hidden = home.add("heat")
    limit(home, hidden)
    nobody = "x" * len(hidden)
    html = {"Accept": "text/html"}
    asked = [
        ("GET", "/p/%s", {}), ("GET", "/p/%s", html), ("GET", "/p/%s/", {}), ("GET", "/p/%s/", html),
        ("GET", "/p/%s/api/pins", {}), ("GET", "/p/%s/pages/a/page-1.png", {}), ("POST", "/p/%s/api/pin", {}),
        ("GET", "/api/papers/%s/readers", {}), ("POST", "/api/papers/%s/readers", {}),
        ("POST", "/api/papers/%s/retry", {}), ("POST", "/api/papers/%s/restart", {}),
        ("POST", "/api/papers/%s/refetch", {}), ("POST", "/api/papers/%s/remove", {}),
    ]  # fmt: skip
    for method, path, headers in asked:
        body = {} if method == "POST" else None
        there, gone = (home.ask(method, path % one, login, body, headers) for one in (hidden, nobody))
        assert there.status == gone.status != 308, path
        assert there.body.replace(hidden.encode(), b"?") == gone.body.replace(nobody.encode(), b"?"), path
        named = [{name for name, _ in one.headers.items()} for one in (there, gone)]
        assert named[0] == named[1], path
    assert home.asked(hidden) == []


@pytest.mark.parametrize("sent", [b"Content-Length: 2000000", b"Transfer-Encoding: chunked", b"Content-Length: 5"])
def test_a_body_that_is_refused_or_never_comes_tells_no_more(home: Bench, sent: bytes) -> None:
    """Whether a paper is there is not to be learned from when its body is looked at either."""
    hidden = home.add("heat")
    limit(home, hidden)

    def said(paper: str, path: str) -> bytes:
        """The answer, while the body is still to come."""
        lines = (
            b"POST %s HTTP/1.1" % (path % paper).encode(), b"Host: limn.example.ts.net",
            b"X-Forwarded-For: " + ELSEWHERE.encode(), b"Tailscale-User-Login: " + BOB.encode(),
            b"Content-Type: application/json", sent,
        )  # fmt: skip
        with socket.create_connection(("127.0.0.1", home.port), timeout=5) as link:
            link.sendall(b"\r\n".join(lines) + b"\r\n\r\n")
            whole = b"".join(iter(lambda: link.recv(65536), b""))  # the home ends the connection
        return re.sub(rb"Date: [^\r]+", b"", whole)

    for path in ("/p/%s/api/pin", "/p/%s"):
        assert said(hidden, path) == said("x" * len(hidden), path)
        assert said(hidden, path).startswith(b"HTTP/1.1 404"), path


def test_an_agent_sees_what_the_person_it_stands_for_sees(home: Bench) -> None:
    """From the next request on, whichever way it changes."""
    paper = home.add("heat")
    agents = {login: token_of(home, login) for login in (ALICE, BOB, EVE)}
    limit(home, paper, BOB)
    for login, seen in ((ALICE, True), (BOB, True), (EVE, False)):
        assert home.get("/p/%s/api/pins" % paper, None, headers=agents[login]).status == (200 if seen else 404), login
        assert ids(home, None, headers=agents[login]) == ({paper} if seen else set()), login
    limit(home, paper, EVE)
    assert home.get("/p/%s/api/pins" % paper, None, headers=agents[BOB]).status == 404
    assert home.get("/p/%s/api/pins" % paper, None, headers=agents[EVE]).status == 200


def test_a_token_nobody_stands_for_sees_a_limited_paper_only_when_it_is_that_one_s(home: Bench) -> None:
    """An administrator makes such tokens on the server."""
    from limn.administration import token_create

    paper, other = home.add("heat"), home.add("cold")
    access = home.data / "access"
    _, whole = token_create(access, "whole", lambda *_: None)
    row, one = token_create(access, "one", lambda *_: None)
    rows = json.loads((access / "tokens.json").read_text())
    for held in rows["tokens"]:
        if held["id"] == row["id"]:
            held["paper"] = paper
    (access / "tokens.json").write_text(json.dumps(rows))
    limit(home, paper)
    for token, seen in ((whole, {other}), (one, {paper})):
        bearer = {"Authorization": "Bearer " + token}
        for asked in (paper, other):
            status = home.get("/p/%s/x" % asked, None, headers=bearer).status
            assert (status == 200) == (asked in seen), (token == one, asked)


def test_a_group_is_who_is_in_it_now(home: Bench) -> None:
    """A paper opened to a group follows it; a group that is gone leaves the paper closed."""
    paper = home.add("heat")
    team = group(home, "열관리팀", CAROL)
    assert limit(home, paper, groups=(team,)).status == 200
    assert (ids(home, CAROL), ids(home, FRED)) == ({paper}, set())
    changed = home.post("/api/groups/%s/change" % team, {"name": "열관리팀", "people": [FRED]})
    assert changed.json["group"]["people"] == [FRED]
    assert (ids(home, CAROL), ids(home, FRED)) == (set(), {paper})
    assert home.get("/api/people").json["groups"][0]["papers"] == 1
    assert home.post("/api/groups/%s/remove" % team).status == 200
    assert (ids(home, CAROL), ids(home, FRED), ids(home, ALICE)) == (set(), set(), {paper})


def test_who_leaves_is_forgotten_everywhere(home: Bench) -> None:
    """Somebody who is let in again later starts with what is open to all."""
    paper = home.add("heat")
    team = group(home, "Team", CAROL, FRED)
    limit(home, paper, CAROL, groups=(team,))
    assert home.post("/api/people/remove", {"login": CAROL}).status == 200
    assert home.get("/api/papers", CAROL).status == 403
    assert home.post("/api/people/add", {"login": CAROL, "role": "viewer"}).status == 200
    assert ids(home, CAROL) == set()
    assert home.get("/api/people").json["groups"][0]["people"] == [FRED]


def test_who_is_taken_off_the_list_by_a_command_is_forgotten_too(home: Bench) -> None:
    """The home sees it by itself."""
    paper = home.add("heat")
    limit(home, paper, CAROL, FRED)
    write_people(home.data, {login: role for login, role in ROLES.items() if login != CAROL})
    until(lambda: CAROL not in (home.data / "access" / "readers.json").read_text())
    write_people(home.data, ROLES)
    assert (ids(home, CAROL), ids(home, FRED)) == (set(), {paper})


def test_who_is_let_in_again_at_once_begins_anew(home: Bench) -> None:
    """The command forgets them itself: the home, which looks every few seconds, may see nobody missing."""
    paper = home.add("heat")
    team = group(home, "Team", CAROL, FRED)
    limit(home, paper, CAROL, groups=(team,))
    access = home.data / "access"
    assert member_remove(access, CAROL, lambda *_: None) is not None
    member_add(access, CAROL, "viewer", None, lambda *_: None)
    assert (ids(home, CAROL), ids(home, FRED)) == (set(), {paper})


@pytest.mark.parametrize("people", ["{", None, '{"version": 1, "people": []}'])
def test_a_list_of_people_that_is_not_whole_wipes_no_choice(home: Bench, people: str | None) -> None:
    """It is nobody's list, not a list of nobody."""
    limit(home, home.add("heat"), CAROL)
    held = (home.data / "access" / "readers.json").read_text()
    place = home.data / "access" / "people.json"
    place.unlink()
    if people is not None:
        place.write_text(people)
    home.home.agents.end_those_of_who_left()
    assert (home.data / "access" / "readers.json").read_text() == held


@pytest.mark.parametrize(
    "broken",
    [
        "{", "[]", '{"version": 2, "groups": [], "papers": {}}', '{"version": true, "groups": [], "papers": {}}',
        '{"version": 1, "groups": [], "papers": {"heat": {"people": "x", "groups": []}}}',
        '{"version": 1, "groups": [{"id": "a", "name": "b"}], "papers": {}}', '{"version": 1, "papers": {}}',
        '{"version": 1, "groups": [], "papers": {"heat": {"people": [null], "groups": []}}}', "[" * 100000,
    ],
)  # fmt: skip
def test_a_file_of_readers_that_cannot_be_used_leaves_the_papers_to_owners(home: Bench, broken: str) -> None:
    """Nobody can tell which ones are limited. It is not written over, and says so once."""
    paper = home.add("heat")
    path = home.data / "access" / "readers.json"
    path.write_text(broken)
    assert (ids(home, ALICE), ids(home, BOB), ids(home, CAROL)) == ({paper}, set(), set())
    refused = limit(home, paper, BOB)
    assert (refused.status, refused.json["reason"]) == (409, "readers_unusable")
    assert path.read_text() == broken
    path.unlink()
    assert ids(home, CAROL) == {paper}


# ---------------------------------------------------------------- who changes it


def test_who_may_change_what(home: Bench) -> None:
    """Every person and every change: owners everything, an editor the readers of what they added."""
    theirs, other = home.add("bobs", BOB), home.add("alices", ALICE)
    team = group(home, "Team", CAROL)
    everybody = {"readers": None}
    asked = {
        "/api/people/add": {"login": DAVE, "role": "viewer"},
        "/api/people/role": {"login": FRED, "role": "viewer"},
        "/api/people/remove": {"login": DAVE},
        "/api/groups/add": {"name": "New", "people": []},
        "/api/groups/%s/change" % team: {"name": "Team", "people": [CAROL]},
        "/api/papers/%s/readers" % theirs: everybody,
        "/api/papers/%s/readers" % other: everybody,
    }
    for login in (CAROL, BOB, EVE, DAVE, None):
        for path, body in asked.items():
            allowed = login == BOB and path == "/api/papers/%s/readers" % theirs
            assert (home.post(path, body, login).status == 200) == allowed, (login, path)
    agent = token_of(home, ALICE)
    for path, body in asked.items():
        assert home.post(path, body, None, headers=agent).status == 403, path
        assert home.post(path, body, ALICE).status == 200, path
    can = {login: home.line(theirs, login)["can"]["readers"] for login in (ALICE, BOB, EVE, CAROL)}
    assert can == {ALICE: True, BOB: True, EVE: False, CAROL: False}


def test_every_route_says_who_may_ask(home: Bench) -> None:
    """A route of the home that names a paper is refused in one place, before its own answer."""
    known = {anyone, people, editors, owners}
    assert {route.may for route in home.home.web.routes} <= known
    for route in home.home.web.routes:
        assert route.names_paper == (route.before.startswith("/api/papers/") and route.after is not None), route


def test_an_editor_never_shuts_themselves_out(home: Bench) -> None:
    """They keep the paper they added, and only people of the list can be chosen."""
    paper = home.add("heat", BOB)
    assert limit(home, paper, CAROL, login=BOB).status == 200
    assert home.get("/api/papers/%s/readers" % paper, BOB).json["readers"] == {"people": [BOB, CAROL], "groups": []}
    for people_asked, groups, reason in (((DAVE,), (), "not_listed"), ((), ("none",), "no_such_group")):
        refused = limit(home, paper, *people_asked, groups=groups)
        assert refused.json["reason"] == reason
    assert ids(home, CAROL) == {paper}


@pytest.mark.parametrize("body", [{"readers": "x"}, {"readers": {}}, {"readers": {"people": [1], "groups": []}}])
def test_a_choice_that_cannot_be_read_changes_nothing(home: Bench, body: object) -> None:
    """Guessing would open a paper."""
    paper = home.add("heat")
    limit(home, paper, CAROL)
    assert home.post("/api/papers/%s/readers" % paper, body).status == 400
    assert ids(home, FRED) == set()


def test_groups_have_names_of_their_own(home: Bench) -> None:
    """In whatever case they are written."""
    group(home, "Team")
    for name, status in (("team", 409), ("  TEAM ", 409), ("", 400), ("x" * 41, 400), ("a\nb", 200)):
        assert home.post("/api/groups/add", {"name": name, "people": []}).status == status, name


def test_people_are_let_in_and_sent_away_on_the_page(home: Bench) -> None:
    """What a command does, an owner does here; each change is written down with who made it."""
    added = home.post("/api/people/add", {"login": DAVE, "role": "viewer", "name": "Dave"})
    assert added.json["member"] == {"login": DAVE, "name": "Dave", "role": "viewer"}
    assert home.get("/api/home", DAVE).json["me"]["role"] == "viewer"
    assert home.post("/api/people/role", {"login": DAVE, "role": "editor"}).status == 200
    assert home.get("/api/home", DAVE).json["me"]["role"] == "editor"
    for body, reason in (
        ({"login": DAVE, "role": "viewer"}, "already_member"),
        ({"login": "a b", "role": "viewer"}, "bad_login"),
        ({"login": "x@example.com", "role": "owner"}, "role_not_settable"),
    ):
        assert home.post("/api/people/add", body).json["reason"] == reason
    assert home.post("/api/people/remove", {"login": ALICE}).json["reason"] == "last_owner"
    agent = token_of(home, DAVE)
    assert home.post("/api/people/remove", {"login": DAVE}).status == 200
    assert home.get("/api/home", DAVE).status == 403
    assert home.get("/api/home", None, headers=agent).status == 401
    log = [json.loads(line) for line in (home.data / "access" / "audit.jsonl").read_text().splitlines()]
    assert [(one["action"], one["by"]["login"]) for one in log if one["action"].startswith("member")] == [
        ("member_added", ALICE), ("member_role", ALICE), ("member_removed", ALICE),
    ]  # fmt: skip


def test_whom_an_editor_can_choose_from(home: Bench) -> None:
    """The people and groups, and nobody from outside; a viewer chooses nothing."""
    group(home, "Team", CAROL)
    said = home.get("/api/people", BOB).json
    assert {one["login"] for one in said["people"]} == set(ROLES)
    assert said["can"] == {"change": False}
    assert said["neighbours"] == []
    assert "papers" not in said["groups"][0]
    assert home.get("/api/people", CAROL).status == 403


# ---------------------------------------------------------------- adding


def test_a_paper_arrives_with_the_readers_chosen_for_it(home: Bench) -> None:
    """Nobody else has it on their list for a moment."""
    folder = home.manuscript("heat")
    body = {"source": "folder", "folder": str(folder), "main": "main.tex"}
    added = home.post("/api/papers/add", {**body, "readers": {"people": [CAROL], "groups": []}}, BOB)
    assert added.status == 202, added.body
    assert added.json["paper"]["seen_by"] == 3
    assert [ids(home, login) != set() for login in (ALICE, BOB, CAROL, EVE, FRED)] == [True, True, True, False, False]


def test_a_folder_with_a_paper_one_may_not_see_is_not_offered_or_taken(home: Bench) -> None:
    """Another paper of the folder, of one above it or of one in it would show the same files."""
    home.add("heat")
    hidden = home.papers / "heat"
    (hidden / "notes").mkdir()
    for place in (hidden / "other.tex", hidden / "notes" / "main.tex"):
        place.write_text(TEX)
    home.manuscript("free", TEX)
    limit(home, "heat")
    offered = [one["folder"] for one in home.get("/api/sources/folders", BOB).json["folders"]]
    (home.papers / "all.tex").write_text(TEX)
    assert str(home.papers / "free") in offered
    assert not [one for one in offered if one.startswith(str(hidden))]
    for folder, main in (
        (hidden, "main.tex"), (hidden, "other.tex"), (hidden / "notes", "main.tex"), (home.papers, "all.tex"),
    ):  # fmt: skip
        body = {"source": "folder", "folder": str(folder), "main": main}
        refused = home.post("/api/papers/add", body, BOB)
        assert (refused.status, refused.json["reason"]) == (403, "folder_not_allowed"), (folder, main)
        assert "heat" not in refused.json["error"]
    home.post("/api/papers/heat/remove")
    body = {"source": "folder", "folder": str(hidden), "main": "main.tex"}
    assert home.post("/api/papers/add", body, BOB).status == 403


@pytest.mark.parametrize("remote", ["git@work:Example/Heat.git", "https://github.com/example/heat"])
def test_another_clone_of_a_limited_paper_s_repository_is_not_offered_or_taken(home: Bench, remote: str) -> None:
    """It would show the same files, wherever it lies on this machine and whatever ssh calls GitHub."""
    home.add("heat")
    for name in ("heat", "copy"):
        folder = home.papers / name
        folder.mkdir(exist_ok=True)
        (folder / "main.tex").write_text(TEX)
        subprocess.run(["git", "init", "-q", folder], check=True)
        subprocess.run(["git", "-C", folder, "remote", "add", "origin", remote], check=True)
    limit(home, "heat")
    assert home.get("/api/sources/folders", BOB).json["folders"] == []
    body = {"source": "folder", "folder": str(home.papers / "copy"), "main": "main.tex"}
    refused = home.post("/api/papers/add", body, BOB)
    assert (refused.status, refused.json["reason"]) == (403, "folder_not_allowed")
    assert home.get("/api/sources/folders").json["folders"][0]["readers"] == {"people": [], "groups": []}


def test_what_the_home_keeps_is_no_manuscript_to_connect(home: Bench) -> None:
    """An allowed folder that holds the home's own one opens no paper's files, and neither does a hidden folder."""
    kept, hidden = home.data / "papers" / "heat" / "checkout", home.data.parent / ".cache"
    aside = home.data.parent / "copies"
    for folder in (kept, hidden, aside):
        folder.mkdir(parents=True)
        (folder / "main.tex").write_text(TEX)
    home.manuscript("free", TEX)
    (home.data.parent / "main.tex").write_text(TEX)
    settings = {"version": 1, "roots": [str(home.data.parent)], "backup": {"folder": str(aside)}}
    (home.data / "settings.json").write_text(json.dumps(settings))
    assert home.home.desk.settings().backup.folder == aside
    offered = [one["folder"] for one in home.get("/api/sources/folders", BOB).json["folders"]]
    assert offered == [str(home.papers / "free")]
    for folder in (kept, hidden, aside, home.data.parent, home.data):
        body = {"source": "folder", "folder": str(folder), "main": "main.tex"}
        assert home.post("/api/papers/add", body, BOB).json["reason"] == "folder_not_allowed", folder


def test_whoever_could_not_choose_its_readers_cannot_by_bringing_a_paper_back(home: Bench) -> None:
    """A paper of somebody else's stays theirs to open."""
    paper = home.add("heat")
    limit(home, paper, BOB)
    home.post("/api/papers/%s/remove" % paper)
    (home.papers / "heat" / "main.tex").write_text(TEX)
    body = {"source": "folder", "folder": str(home.papers / "heat"), "main": "main.tex"}
    refused = home.post("/api/papers/add", {**body, "readers": {"people": [EVE], "groups": []}}, BOB)
    assert (refused.status, refused.json["reason"]) == (403, "not_allowed")
    assert home.post("/api/papers/add", body, BOB).status == 202
    assert home.post("/api/papers/%s/readers" % paper, {"readers": None}, BOB).status == 403
    assert (ids(home, BOB), ids(home, EVE)) == ({paper}, set())


def test_a_paper_that_comes_back_is_as_limited_as_it_was(home: Bench) -> None:
    """Whoever brings it back may not know that it was."""
    paper = home.add("heat", BOB)
    (home.papers / "heat" / "main.tex").write_text(TEX)
    limit(home, paper, BOB, CAROL)
    body = {"source": "folder", "folder": str(home.papers / "heat"), "main": "main.tex"}
    for more in ({}, {"readers": None}):
        assert home.post("/api/papers/%s/remove" % paper).status == 200
        [line] = home.get("/api/sources/folders", BOB).json["folders"]
        assert (line["former"], line["limited"]) == (paper, True)
        assert home.post("/api/papers/add", {**body, **more}, BOB).status == 202
        assert (ids(home, CAROL), ids(home, FRED)) == ({paper}, set())


def test_a_new_paper_beside_a_limited_one_begins_as_limited(home: Bench) -> None:
    """Unless whoever adds it says otherwise: they share their files."""
    paper = home.add("heat", BOB)
    (home.papers / "heat" / "two.tex").write_text(TEX)
    limit(home, paper, BOB, CAROL)
    offered = {one["main"]: one["readers"] for one in home.get("/api/sources/folders", BOB).json["folders"]}
    assert offered["two.tex"] == {"people": [BOB, CAROL], "groups": []}
    body = {"source": "folder", "folder": str(home.papers / "heat"), "main": "two.tex"}
    second = home.post("/api/papers/add", body, BOB).json["paper"]["id"]
    assert (second in ids(home, CAROL), second in ids(home, FRED)) == (True, False)
    assert home.get("/api/papers/%s/readers" % second).json["shared"] is True


def test_an_address_of_before_is_closed_to_the_same_people(tmp_path: Path, home: Bench) -> None:
    """The administrator's way to put a paper on the list limits it from the start."""
    folder = home.manuscript("heat")
    added = home.home.desk.add_folder(folder, MainFile("main.tex"), Adder(Login(ALICE), None, Chosen()))
    assert (ids(home, ALICE), ids(home, BOB)) == ({added.paper.id}, set())
    assert home.home.desk.readers.limits(PaperId("heat"))


def test_readers_of_a_backup_hold_for_a_paper_it_brings_back(home: Bench) -> None:
    """People who left since stay out, those of a group that is gone are named, and what is known now goes first."""
    readers = home.home.desk.readers
    team = group(home, "Team", CAROL)
    paper = home.add("heat")
    limit(home, paper, BOB, groups=(team,))
    then = readers.book()
    assert type(then) is ReaderBook
    home.post("/api/papers/%s/readers" % paper, {"readers": None})
    home.post("/api/groups/%s/remove" % team)
    home.post("/api/people/remove", {"login": BOB})
    assert readers.as_backed_up(PaperId(paper), then, Login(ALICE)) is None
    assert home.get("/api/papers/%s/readers" % paper).json["readers"] == {"people": [CAROL], "groups": []}
    limit(home, paper, FRED)
    readers.as_backed_up(PaperId(paper), then, Login(ALICE))
    assert ids(home, CAROL) == set()


def test_what_nobody_says_of_an_editor_s_choice() -> None:
    """A choice is completed only where somebody chose."""
    assert Adder(Login(BOB)).choice() == NotSaid()
    assert Adder(Login(BOB), None, Chosen(groups=frozenset({GroupId("g")}))).choice() == Chosen(
        groups=frozenset({GroupId("g")})
    )
