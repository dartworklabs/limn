"""The home's doors: who comes in, what of a request reaches a paper's server, and what a person sees when it cannot."""

import http.client
import json
import os
import re
import select
import socket
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from limn.home import routes
from limn.home.access_application import SEATS
from limn.home.front_http import CODE_MOST, anyone, editors, owners, people

from helpers_papers_home import ALICE, BOB, CAROL, DAVE, ELSEWHERE, Bench, bench, headers_of, until


@pytest.fixture
def run() -> Iterator[Path]:
    """A short path for sockets."""
    with tempfile.TemporaryDirectory(prefix="lh") as folder:
        yield Path(folder)


@pytest.fixture
def home(tmp_path: Path, run: Path) -> Iterator[Bench]:
    """A home behind tailscale serve."""
    with bench(tmp_path, run) as made:
        yield made


# ---------------------------------------------------------------- who comes in


def test_a_person_on_the_list_comes_in_and_nobody_else(home: Bench) -> None:
    """The list decides, whatever tailscale says; without an identity there is nothing to look up."""
    assert home.get("/api/home", ALICE).json["me"] == {
        "login": ALICE,
        "name": "Alice",
        "role": "owner",
        "picture": None,
    }
    for login, status, reason in ((DAVE, 403, "not_member"), (None, 401, "unauthenticated")):
        refused = home.get("/api/home", login)
        assert (refused.status, refused.json["reason"]) == (status, reason)
        assert home.get("/api/papers", login).status == status


def test_identity_headers_count_only_from_a_connection_root_opened(home: Bench) -> None:
    """Another account of this machine writes the same headers as tailscaled; the kernel tells them apart."""
    home.root = False
    for path in ("/", "/api/home", "/api/papers", "/p/x/"):
        assert home.get(path, ALICE).status == 401, path
    assert home.post("/api/papers/add", {"source": "folder"}).status == 401


def test_a_token_is_good_however_the_connection_was_opened(home: Bench) -> None:
    """An agent on the server itself connects without tailscale."""
    code = home.post("/api/agents/code", login=BOB).json["code"]
    home.root = False
    made = home.post("/api/agents/redeem", {"code": code, "device": "laptop"}, login=None).json
    asked = home.get("/api/home", None, headers={"Authorization": "Bearer " + made["token"]})
    assert asked.status == 200
    assert asked.json["can"] == {"add": False, "access": False, "connect": False}


@pytest.mark.parametrize("forwarded", ["127.0.0.1", "::1", "", "nonsense", ELSEWHERE + ", 127.0.0.1"])
def test_the_server_computer_s_own_address_is_nobody(home: Bench, forwarded: str) -> None:
    """tailscaled names the machine's owner for whatever any account of the machine asks through it, so such a request
    needs a token like every other agent's."""
    asked = home.get("/api/home", ALICE, headers={"X-Forwarded-For": forwarded})
    assert (asked.status, asked.json["reason"]) == (401, "unauthenticated")
    code = home.post("/api/agents/code", login=BOB).json["code"]
    token = home.post("/api/agents/redeem", {"code": code, "device": "here"}, login=None).json["token"]
    bearer = {"Authorization": "Bearer " + token, "X-Forwarded-For": forwarded}
    assert home.get("/api/home", None, headers=bearer).status == 200


def test_a_home_of_one_person_believes_their_account_alone(tmp_path: Path, run: Path) -> None:
    """Root may be a proxy somebody put before it, and what a proxy hands on is not that person's own browser."""
    with bench(tmp_path, run, auth="local", local_user=ALICE) as mine:
        mine.root, mine.account = False, os.getuid()
        here = {"Host": "127.0.0.1:%d" % mine.port}
        assert mine.get("/api/home", None, headers=here).json["me"]["login"] == ALICE
        for header in ("X-Forwarded-For", "X-Forwarded-Host", "Forwarded", "Tailscale-User-Login"):
            assert mine.get("/api/home", None, headers={**here, header: ELSEWHERE}).status == 401, header
        mine.root = True
        assert mine.get("/api/home", None, headers=here).status == 401


def test_where_the_kernel_names_no_account_only_a_home_of_one_person_believes(tmp_path: Path, run: Path) -> None:
    """macOS has no table of connections. What a proxy hands on is not believed there either."""
    with bench(tmp_path, run, auth="local", local_user=ALICE, opened_by=None) as mine:
        here = {"Host": "127.0.0.1:%d" % mine.port}
        assert mine.get("/api/home", None, headers=here).json["me"]["login"] == ALICE
        assert mine.get("/api/home", None, headers={**here, "X-Forwarded-For": ELSEWHERE}).status == 401
    (tmp_path / "other").mkdir()
    with bench(tmp_path / "other", run, opened_by=None) as lab:
        assert lab.get("/api/home").status == 401


def test_who_has_no_identity_cannot_hold_every_connection(home: Bench) -> None:
    """Other accounts of this machine reach the port too. Each has a few connections; people go on meanwhile."""
    home.root = False
    held = [socket.create_connection(("127.0.0.1", home.port), timeout=10) for _ in range(SEATS + 8)]
    try:
        # Their threads take the seats in any order, so any eight are turned away.
        until(lambda: len(select.select(held, [], [], 0)[0]) == 8)
        assert all(one.recv(1) == b"" for one in select.select(held, [], [], 0)[0])
        home.root = True
        assert home.get("/api/home").status == 200
    finally:
        for one in held:
            one.close()
    home.root = False
    until(lambda: home.get("/api/home", None).status == 401)


def said_to(home: Bench, head: str) -> tuple[int, str]:
    """The answer to a request whose body never comes, with what the server still sends until it hangs up."""
    with socket.create_connection(("127.0.0.1", home.port), timeout=10) as raw:
        raw.sendall(head.replace("\n", "\r\n").encode())
        answer = http.client.HTTPResponse(raw)
        answer.begin()
        return answer.status, answer.read().decode()


def test_who_may_not_come_in_hears_so_before_their_body(home: Bench) -> None:
    """A body that comes slowly would hold the connection."""
    head = (
        "POST /api/papers/add HTTP/1.1\nHost: limn.example.ts.net\nX-Forwarded-For: %s\n%s"
        "Content-Type: application/json\n%s\n\n"
    )
    for length in ("Content-Length: 50000", "Transfer-Encoding: chunked"):
        for identity, status in (("", 401), ("Tailscale-User-Login: %s\n" % DAVE, 403)):
            began = time.monotonic()
            assert said_to(home, head % (ELSEWHERE, identity, length))[0] == status
            assert time.monotonic() - began < 5


def test_a_request_with_a_code_is_small(home: Bench) -> None:
    """Nobody is asked who they are there, so nobody gets to send much."""
    head = "POST /api/agents/redeem HTTP/1.1\nHost: limn.example.ts.net\nContent-Type: application/json\nContent-Length: %d\n\n"
    for size in (CODE_MOST + 1, 10**6, 10**12):
        status, said = said_to(home, head % size)
        assert (status, "body_too_large" in said) == (413, True), size
    assert home.post("/api/agents/redeem", {"code": "x", "device": "d" * 3000}, login=None).status in (400, 403)


def test_an_access_file_that_cannot_be_read_lets_nobody_in(home: Bench) -> None:
    """Broken and missing are both closed."""
    flag = home.data / "access" / "access.json"
    flag.write_text("{")
    assert home.get("/api/home").status == 403
    flag.unlink()
    assert home.get("/api/home", DAVE).status == 403
    (home.data / "access" / "people.json").write_text("[]")
    assert home.get("/api/home").status == 403


def test_another_site_cannot_make_a_browser_change_anything(home: Bench) -> None:
    """The Origin is the home's, and so is the Host."""
    for headers in (
        {"Origin": "https://evil.example.com"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Host": "evil.example.com"},
    ):
        for path in ("/api/papers/add", "/api/agents/code", "/api/agents/redeem"):
            assert home.post(path, {}, headers=headers).status == 403, (path, headers)


# ---------------------------------------------------------------- what reaches a paper


def test_a_paper_is_told_who_asks_by_the_home_alone(home: Bench) -> None:
    """Whatever a client says of an identity, in any spelling, stays at the door."""
    paper = home.add("heat")
    forged = {
        "X-Limn-Login": ALICE,
        "x-limn-name": "Alice",
        "X-Limn-Picture": "https://example.com/a.png",
        "X-Limn-Home-Key": "key-of-this-run",
        "X-Forwarded-User": ALICE,
        "X-Forwarded-For": "1.2.3.4",
        "Cookie": "a=b",
    }
    got = home.get("/p/%s/api/meta?doc=main" % paper, BOB, headers=forged)
    headers = {name.lower(): value for name, value in got.json["headers"]}
    assert headers["x-limn-login"] == BOB
    assert headers["x-limn-name"] == "Bob"
    assert [name for name, _ in got.json["headers"] if name.lower() == "x-limn-login"] == ["X-Limn-Login"]
    assert not {
        "x-limn-picture", "x-limn-home-key", "x-forwarded-user", "x-forwarded-for", "cookie",
        "tailscale-user-login",
    } & set(headers)  # fmt: skip
    assert got.json["path"] == "/api/meta?doc=main"
    assert got.headers["X-Secret-Of-The-Paper"] is None


def test_two_identity_headers_are_no_identity(home: Bench) -> None:
    """The proxy adds one; a second is the client's."""
    paper = home.add("heat")
    with socket.create_connection(("127.0.0.1", home.port), timeout=10) as raw:
        raw.sendall(
            (
                "GET /p/%s/api/meta HTTP/1.1\r\nHost: limn.example.ts.net\r\nX-Forwarded-For: %s\r\n"
                "Tailscale-User-Login: %s\r\nTailscale-User-Login: %s\r\nConnection: close\r\n\r\n"
                % (paper, ELSEWHERE, ALICE, BOB)
            ).encode()
        )
        answer = http.client.HTTPResponse(raw)
        answer.begin()
        said = answer.read().decode()
    assert answer.status in (400, 401) or '"X-Limn-Login", "%s"' % BOB in said
    assert '"X-Limn-Login", "%s"' % ALICE not in said


def test_an_agent_s_token_goes_on_alone(home: Bench) -> None:
    """The paper's server judges the token by the same file; the home adds no person to it."""
    paper = home.add("heat")
    code = home.post("/api/agents/code", login=BOB).json["code"]
    token = home.post("/api/agents/redeem", {"code": code, "device": "laptop"}, login=None).json["token"]
    bearer = {"Authorization": "Bearer " + token}
    sent = headers_of(home.get("/p/%s/api/pins" % paper, None, headers=bearer))
    assert sent["Authorization"] == "Bearer " + token
    assert "X-Limn-Login" not in sent
    assert "Authorization" not in headers_of(home.get("/p/%s/api/pins" % paper, BOB))


def test_what_only_the_home_asks_is_no_address(home: Bench) -> None:
    """The home's own questions to a paper cannot be asked through it, nor a path that leaves the paper."""
    paper = home.add("heat")
    for path in (
        "/p/%s/_home/summary",
        "/p/%s/_home",
        "/p/%s//evil.example.com/",
        "/p/%s%%2f",
        "/p/%s/../other/",
        "/p/%s/pages/%%2e%%2e/x",
        "/p/%s/pages/a%%5cb",
        "/p/%s/pages/a%%00b",
        "/p/%s/pages//x",
        "/P/%s/",
        "http://limn.example.ts.net/p/%s/",
    ):
        assert home.get(path % paper).status == 404, path
        assert "_home" not in "".join(home.asked(paper))


def test_a_body_that_stops_short_reaches_nobody(home: Bench) -> None:
    """The home reads a request whole before it hands it on."""
    paper = home.add("heat")
    with socket.create_connection(("127.0.0.1", home.port), timeout=10) as raw:
        raw.sendall(
            (
                "POST /p/%s/api/pin HTTP/1.1\r\nHost: limn.example.ts.net\r\nX-Forwarded-For: %s\r\n"
                "Tailscale-User-Login: %s\r\nContent-Type: application/json\r\nContent-Length: 100\r\n\r\n"
                '{"a": 1}' % (paper, ELSEWHERE, ALICE)
            ).encode()
        )
        raw.shutdown(socket.SHUT_WR)
        raw.recv(4096)
    assert home.asked(paper) == []


# ---------------------------------------------------------------- a paper that is not there


def test_a_browser_gets_a_page_when_a_paper_does_not_answer(home: Bench) -> None:
    """A person reads why and finds the way back; a program gets JSON and when to come again."""
    paper = home.add("heat")
    html = {"Accept": "text/html"}
    home.home.supervisor.stop(paper)
    page = home.get("/p/%s/" % paper, headers=html)
    assert page.status == 503
    assert page.headers["Content-Type"].startswith("text/html")
    assert 'href="/"' in page.body.decode()
    for lang, words in (("ko", "없는 논문입니다"), ("en", "There is no such paper")):
        missing = home.get("/p/nobody/", headers={**html, "Accept-Language": lang})
        assert (missing.status, words in missing.body.decode()) == (404, True), lang
    program = home.get("/p/%s/api/pins" % paper)
    assert (program.status, program.headers["Retry-After"]) == (503, "3")
    assert home.get("/p/%s" % paper).headers["Location"] == "/p/%s/" % paper


def test_a_change_whose_answer_is_lost_is_never_sent_twice(home: Bench) -> None:
    """Nobody knows whether it was done, so the connection ends without an answer; a question is asked again by who
    asked it."""
    paper = home.add("heat")
    with pytest.raises((http.client.RemoteDisconnected, ConnectionError)):
        home.post("/p/%s/die" % paper)
    assert home.asked(paper) == ["POST /die"]
    until(lambda: home.get("/p/%s/x" % paper).status == 200)
    assert home.get("/p/%s/die" % paper).status == 503
    until(lambda: home.get("/p/%s/x" % paper).status == 200)
    with pytest.raises((http.client.IncompleteRead, ConnectionError)):
        home.get("/p/%s/half" % paper)


def test_one_paper_that_is_down_leaves_the_others_alone(home: Bench) -> None:
    """The list says which."""
    down, up = home.add("down"), home.add("up")
    home.home.supervisor.stop(down)
    home.home.summaries.forget(down)
    assert home.get("/p/%s/x" % up).status == 200
    assert (home.line(down)["answering"], home.line(up)["answering"]) == (False, True)


def test_why_a_server_stopped_is_an_owner_s_to_read(home: Bench) -> None:
    """Its last words name folders of this machine."""
    paper = home.add("heat")
    (home.papers / "heat" / "main.tex").unlink()
    (home.papers / "heat").rmdir()
    home.home.supervisor.restart(home.home.desk.paper(paper))
    until(lambda: home.line(paper)["stopped"])
    path = "/p/%s/api/pins" % paper
    assert str(home.papers) in home.line(paper)["error"]
    assert str(home.papers) in home.get(path).json["error"]
    for login in (BOB, CAROL):
        assert str(home.papers) not in json.dumps(home.line(paper, login)["error"]), login
        assert str(home.papers) not in home.get(path, login).body.decode(), login


def test_a_paper_that_hangs_does_not_hide_the_others(home: Bench) -> None:
    """It is waited for once, and asked one thing at a time however many people look."""
    hung, well = home.add("hung"), home.add("well")
    home.summary(hung, hang=4)
    home.home.summaries.forget(well)
    began = time.monotonic()
    assert home.line(well)["answering"]
    first = time.monotonic() - began
    for _ in range(5):
        home.home.summaries.forget(well)
        assert home.line(well)["answering"]
    assert time.monotonic() - began - first < 1
    log = (home.data / "papers" / hung / "state" / "asked").read_text()
    assert log.count("/_home/summary\n") <= 3
    until(lambda: home.line(hung)["answering"])


# ---------------------------------------------------------------- what each role may do

OWN = [route for route in routes.home_routes(routes.HomeAnswers.__new__(routes.HomeAnswers))]


def path_of(route: object, held: str) -> str:
    """A path the route answers."""
    return route.before if route.after is None else route.before + held + route.after


def test_every_path_of_the_home_says_who_may_ask() -> None:
    """A new path is one of these four, or this fails: nothing that changes the list is open to a viewer or an agent."""
    declared = {(route.method, route.before, route.after): route.may for route in OWN}
    assert set(declared.values()) == {anyone, people, editors, owners}
    assert [key for key, may in declared.items() if may is owners] == [("GET", "/api/sources/folders", None)]
    open_to_all = {key for key, may in declared.items() if may is anyone}
    assert open_to_all == {("GET", "/api/version", None), ("GET", "/api/home", None), ("GET", "/api/papers", None)}
    assert {key for key, may in declared.items() if may is people} == {
        ("GET", "/api/agents", None),
        ("POST", "/api/agents/", "/revoke"),
    }


@pytest.mark.parametrize("route", OWN, ids=lambda route: route.method + route.before + (route.after or ""))
def test_a_role_gets_as_far_as_the_path_says(home: Bench, route: object) -> None:
    """Every path of the home for an owner, an editor, a viewer, an agent, a stranger and nobody."""
    code = home.post("/api/agents/code", login=BOB).json["code"]
    token = home.post("/api/agents/redeem", {"code": code, "device": "laptop"}, login=None).json["token"]
    path = path_of(route, "nobody")

    def reached(login: str | None, **headers: str) -> bool:
        """Whether the request got past the question who may ask."""
        got = home.ask(route.method, path, login, headers=headers)
        assert got.status != 500, got.body
        return got.status not in (401, 403) or got.json["reason"] in ("token_missing", "folder_not_allowed")

    assert reached(ALICE)
    assert reached(BOB) == (route.may is not owners)
    assert reached(CAROL) == (route.may in (anyone, people))
    assert reached(None, Authorization="Bearer " + token) == (route.may is anyone)
    assert not reached(DAVE)
    assert not reached(None)


# ---------------------------------------------------------------- the page


def test_the_page_comes_with_its_policy_and_its_files(home: Bench) -> None:
    """The list is a page of this origin alone."""
    page = home.get("/")
    assert page.status == 200
    assert "default-src" in page.headers["Content-Security-Policy"]
    for file in re.findall(r'(?:href|src)="(/home[^"]+)"', page.body.decode()):
        assert home.get(file).status == 200, file
    assert home.get("/", DAVE, headers={"Accept": "text/html"}).status == 403


def test_activity_counts_people_at_work_and_not_a_list_left_open(home: Bench) -> None:
    """An update waits for a quiet moment: a page that looks for news every few seconds is not use."""
    paper = home.add("heat")
    clock = [1000.0]
    activity = home.home.web.activity
    activity._clock = lambda: clock[0]

    def renews(ask: object) -> bool:
        """Whether a request counts as use."""
        clock[0] += 100
        ask()
        seen: list[tuple[int, int, bool]] = []
        until(lambda: (snap := activity.snapshot()) is not None and not snap[2] and not seen.append(snap))
        return seen[-1][1] == int(clock[0])

    assert renews(lambda: home.get("/"))
    assert not renews(lambda: home.get("/api/papers"))
    assert not renews(lambda: home.get("/api/home"))
    assert not renews(lambda: home.get("/p/%s/api/meta?light=1" % paper))
    assert renews(lambda: home.get("/p/%s/api/meta" % paper))
    assert renews(lambda: home.post("/p/%s/api/pin" % paper))
