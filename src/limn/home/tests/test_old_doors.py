"""The address a paper had before it came to the home: the home answers there for that paper alone, until it is settled."""

import socket
import tempfile
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from limn.administration import token_state
from limn.home.values import Former, PaperId, Port, Url

from helpers_papers_home import ALICE, BOB, DAVE, Bench, bench, until

PAGE = {"Accept": "text/html"}


@pytest.fixture
def home(tmp_path: Path) -> Iterator[Bench]:
    """A home with one paper that came from an instance, and one that did not."""
    with tempfile.TemporaryDirectory(prefix="lh") as run, bench(tmp_path, Path(run)) as made:
        for name in ("pump", "other"):
            made.add(name)
        yield made


def free_port() -> Port:
    """A port nobody listens on."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return Port(probe.getsockname()[1])


def came_from(home: Bench, port: Port, paper: str = "pump") -> Port:
    """Say that the paper had an instance's port before, and open it."""

    def former(papers: object) -> object:
        """The list with it."""
        held = papers.named(PaperId(paper))
        return papers.with_paper(replace(held, former=Former(Url("https://limn.example.ts.net:8555/"), port)))

    home.home.desk.registry.change(former)
    home.home.desk.moved()
    return port


def token(home: Bench, paper: str) -> dict[str, str]:
    """A token good for one paper."""
    access = home.data / "access"
    _row, plain = token_state.token_create(access, None, lambda *_: True, token_state.ForPaper(paper))
    return {"Authorization": "Bearer " + plain}


def listens(port: int) -> bool:
    """Whether anybody listens there."""
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def test_an_agent_goes_on_at_the_old_address(home: Bench) -> None:
    """Its paths are the paper's, as they were."""
    port = came_from(home, free_port())
    for method, path in (("GET", "/api/pins?state=open"), ("POST", "/api/pin")):
        answer = home.ask(method, path, None, headers=token(home, "pump"), port=port)
        assert answer.status == 200
        assert (answer.json["paper"], answer.json["path"]) == ("pump", path)


def test_the_old_address_is_one_paper_s(home: Bench) -> None:
    """Another paper's token, another paper's path, the list and the home's own paths are not there."""
    port = came_from(home, free_port())
    assert home.get("/api/pins", None, headers=token(home, "other"), port=port).status == 401
    for path in ("/p/other/api/pins", "/p/other/"):
        assert home.get(path, port=port).status == 404
    assert home.get("/api/home", port=port).json["paper"] == "pump"  # the paper's server answers for it, not the home
    assert home.get("/api/pins", DAVE, port=port).status == 403


def test_a_browser_is_sent_to_the_paper_s_new_address(home: Bench) -> None:
    """Only one that opens the page: an agent that asks for it stays."""
    port = came_from(home, free_port())
    sent = home.get("/", headers=PAGE, port=port)
    assert (sent.status, sent.headers["Location"]) == (302, "https://limn.example.ts.net/p/pump/")
    assert home.get("/", port=port).status == 200
    assert home.get("/", None, headers=PAGE, port=port).status == 401


def test_the_old_viewer_s_worker_ends_itself(home: Bench) -> None:
    """Otherwise a browser would go on showing its copy of the old viewer once the address is closed."""
    port = came_from(home, free_port())
    for answer in (home.get("/sw.js", port=port), home.get("/sw.js")):
        assert answer.status == 200 and b"registration.unregister()" in answer.body
        assert answer.headers["Content-Type"].startswith("text/javascript")
    assert home.get("/p/pump/sw.js").json["paper"] == "pump"


def test_the_old_address_is_closed_to_who_may_not_see_the_paper(home: Bench) -> None:
    """It is another door of the same paper. Its own tokens, which nobody stands for, go on."""
    port = came_from(home, free_port())
    readers = {"readers": {"people": [], "groups": []}}
    assert home.post("/api/papers/pump/readers", readers).status == 200
    for path in ("/", "/api/pins", "/sw.js/x"):
        assert home.get(path, BOB, port=port).status == 404, path
    assert home.get("/", BOB, headers=PAGE, port=port).status == 404
    assert home.get("/api/pins", ALICE, port=port).status == 200
    assert home.get("/api/pins", None, headers=token(home, "pump"), port=port).status == 200


@pytest.mark.parametrize("end", ["settle", "remove"])
def test_it_closes_when_it_is_settled_or_the_paper_goes(home: Bench, end: str) -> None:
    """Then the instance can have its port back."""
    port = came_from(home, free_port())
    assert listens(port)
    if end == "settle":
        assert home.home.desk.settle(PaperId("pump")) is None
    else:
        assert home.post("/api/papers/pump/remove").status == 200
    until(lambda: not listens(port))
    assert home.get("/p/pump/x").status == (200 if end == "settle" else 404)


def test_a_port_that_is_taken_is_tried_again(home: Bench) -> None:
    """The log says it once; the rest of the home goes on."""
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = came_from(home, Port(taken.getsockname()[1]))
        home.home.doors.settle()
        assert sum("is not open yet" in line for line in home.said) == 1
        assert home.get("/api/home", BOB).status == 200
    home.home.doors.settle()
    assert home.get("/x", ALICE, port=port).json["paper"] == "pump"
