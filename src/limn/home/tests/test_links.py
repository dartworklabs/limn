"""The links of a home's list: another Limn by its address, shown to whom an owner chooses."""

import json
import tarfile
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from limn.home.command_application import CommandTools, HomeCommandRefused, cmd_home
from limn.home.links_parse import address_in

from helpers_papers_home import ALICE, BOB, CAROL, Bench, bench

ADDRESS = "https://lab.example.ts.net:18015/"


@pytest.fixture
def home(tmp_path: Path) -> Iterator[Bench]:
    """A home of an owner, an editor and a viewer."""
    with tempfile.TemporaryDirectory(prefix="lh") as run, bench(tmp_path, Path(run)) as made:
        yield made


def link(home: Bench, address: str = ADDRESS, title: str = "Heat pump review", **more: object) -> dict:
    """A link that an owner added."""
    made = home.post("/api/links/add", {"title": title, "address": address, **more})
    assert made.status == 200, made.body
    return made.json["link"]


def links(home: Bench, login: str = ALICE) -> list[dict]:
    """The links the list names for somebody."""
    return home.get("/api/papers", login).json["links"]


def only(*people: str) -> dict[str, list[str]]:
    """These readers and no group."""
    return {"people": list(people), "groups": []}


def run(home: Bench, *argv: str) -> int:
    """`limn home <argv>`."""
    tools = CommandTools(
        lambda _name: ("home", home.data), lambda _name: 0, lambda _question, _yes: True, lambda _: None
    )
    return cmd_home(argv, tools)


def test_a_link_stands_on_the_list_beside_the_papers(home: Bench) -> None:
    """Everybody is shown it until somebody limits it, and only an owner may do something to it."""
    paper = home.add("heat")
    made = link(home, title="  Heat pump review \n 본문 ")
    assert (made["title"], made["address"], made["seen_by"]) == ("Heat pump review 본문", ADDRESS, None)
    for login, owns in ((ALICE, True), (BOB, False), (CAROL, False)):
        assert [(one["id"], one["can"]) for one in links(home, login)] == [
            (made["id"], {"readers": owns, "remove": owns})
        ]
    assert [one["id"] for one in home.get("/api/papers").json["papers"]] == [paper]


def test_a_link_one_may_not_see_is_not_on_their_list(home: Bench) -> None:
    """From the moment it is added, and again after another choice."""
    made = link(home, readers=only(BOB))
    path = "/api/links/%s/readers" % made["id"]
    assert made["seen_by"] == 2
    assert [len(links(home, login)) for login in (ALICE, BOB, CAROL)] == [1, 1, 0]
    assert home.get(path).json == {"readers": only(BOB)}
    assert home.post(path, {"readers": only(CAROL)}).status == 200
    assert [len(links(home, login)) for login in (ALICE, BOB, CAROL)] == [1, 0, 1]
    assert home.post(path, {"readers": None}).status == 200
    assert [len(links(home, login)) for login in (ALICE, BOB, CAROL)] == [1, 1, 1]


@pytest.mark.parametrize("login", [BOB, CAROL])
def test_only_an_owner_changes_links(home: Bench, login: str) -> None:
    """An editor adds papers, but sends nobody to another server."""
    made = link(home)
    one = "/api/links/%s" % made["id"]
    for method, path in (
        ("POST", "/api/links/add"), ("POST", one + "/remove"), ("GET", one + "/readers"), ("POST", one + "/readers"),
    ):  # fmt: skip
        assert home.ask(method, path, login, {"title": "x", "address": ADDRESS + "x"}).status == 403, path
    assert links(home) == [made]


def test_one_address_stands_there_once(home: Bench) -> None:
    """With a slash at its end or without; who was to see the second is not kept."""
    made = link(home)
    again = home.post("/api/links/add", {"title": "B", "address": ADDRESS.rstrip("/"), "readers": only(BOB)})
    assert (again.status, again.json["reason"]) == (409, "link_exists")
    assert links(home) == [made]
    assert json.loads((home.data / "access" / "readers.json").read_text())["papers"] == {}


def test_a_link_to_somebody_unknown_is_not_added(home: Bench) -> None:
    """Who sees it is settled before it is there."""
    asked = {"title": "A", "address": ADDRESS, "readers": only("nobody@example.com")}
    assert home.post("/api/links/add", asked).json["reason"] == "not_listed"
    assert links(home) == []


def test_a_removed_link_is_gone_with_its_readers(home: Bench) -> None:
    """A second time there is none."""
    path = "/api/links/%s/remove" % link(home, readers=only(BOB))["id"]
    assert home.post(path).status == 200
    assert links(home) == []
    assert json.loads((home.data / "access" / "readers.json").read_text())["papers"] == {}
    assert (home.post(path).status, home.post(path).json["reason"]) == (404, "no_such_link")


@pytest.mark.parametrize(
    "address",
    [
        "javascript:alert(1)", "data:text/html,x", "//lab.example", "/p/heat/", "lab.example:18015", "ftp://lab.example/",
        "https://", "https:///x", "https://alice:secret@lab.example/", "https://good.example@bad.example/",
        "https://lab.example:99999/", "https://lab.example/a b", "https://lab.example\\@bad.example/",
        "https://lab.example/\n", "https://lab.example/\"x", "https://lаb.example/", "https://a.example/" + "x" * 400,
        "", None, 7,
    ],
)  # fmt: skip
def test_an_address_a_browser_might_read_otherwise_is_refused(address: object) -> None:
    """Another scheme, no host, a name or password in it, a letter that only looks Latin."""
    assert address_in(address) is None


@pytest.mark.parametrize("body", [{"title": "A"}, {"address": ADDRESS}, {"title": " ", "address": ADDRESS},
                                  {"title": "x" * 201, "address": ADDRESS}, {"title": "A", "address": "javascript:1"},
                                  {"title": "A", "address": ADDRESS, "readers": 1}])  # fmt: skip
def test_a_body_that_is_no_link_is_refused(home: Bench, body: dict[str, object]) -> None:
    """Nothing is written."""
    assert home.post("/api/links/add", body).status == 400
    assert not (home.data / "links.json").exists()


@pytest.mark.parametrize("text", ["{", "[]", '{"schema": "limn-links/2", "links": []}',
                                  '{"schema": "limn-links/1", "links": [{"id": "link-1", "address": "javascript:1"}]}'])  # fmt: skip
def test_a_file_that_cannot_be_used_hides_the_links_and_nothing_else(home: Bench, text: str) -> None:
    """The papers are shown, the log says it once, and no change writes the file away."""
    paper = home.add("heat")
    (home.data / "links.json").write_text(text)
    for _ in range(2):
        said = home.get("/api/papers").json
        assert ([one["id"] for one in said["papers"]], said["links"]) == ([paper], [])
    assert sum("links.json" in line for line in home.said) == 1
    assert home.post("/api/links/add", {"title": "A", "address": ADDRESS}).json["reason"] == "links_unusable"
    assert home.post("/api/links/link-1/remove").json["reason"] == "links_unusable"
    assert (home.data / "links.json").read_text() == text


def test_fields_of_a_newer_version_are_kept(home: Bench) -> None:
    """In the file and in a link."""
    made = link(home)
    path = home.data / "links.json"
    held = json.loads(path.read_text())
    held["later"], held["links"][0]["colour"] = 1, "red"
    path.write_text(json.dumps(held))
    link(home, "http://other.example/")
    now = json.loads(path.read_text())
    assert (now["later"], now["links"][0]["colour"], now["links"][0]["id"]) == (1, "red", made["id"])
    assert path.stat().st_mode & 0o777 == 0o600


def test_a_backup_holds_the_links(home: Bench) -> None:
    """Beside the list of papers."""
    home.add("heat")
    link(home)
    made = home.home.backups.make()
    assert isinstance(made, Path)
    with tarfile.open(made) as archive:
        held = archive.extractfile("links.json")
        assert held is not None
        assert json.loads(held.read())["links"][0]["address"] == ADDRESS


def test_the_commands_add_list_and_remove_one(home: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    """In the name of the first owner; a link goes by its address, with or without the slash."""
    assert run(home, "link") == 0
    assert "no links yet" in capsys.readouterr().out
    assert run(home, "link", "add", ADDRESS, "--title", "Heat pump review", "--owners-only") == 0
    assert "only 1 of its people can see it" in capsys.readouterr().out
    assert [len(links(home, login)) for login in (ALICE, BOB)] == [1, 0]
    assert run(home, "link", "list") == 0
    assert ADDRESS in capsys.readouterr().out
    with pytest.raises(HomeCommandRefused, match="already"):
        run(home, "link", "add", ADDRESS, "--title", "again")
    assert run(home, "link", "remove", ADDRESS.rstrip("/")) == 0
    assert links(home) == []


@pytest.mark.parametrize(
    ("argv", "why"),
    [
        (("add",), "<address>"), (("add", ADDRESS), "--title"), (("add", "javascript:1", "--title", "A"), "no address"),
        (("remove",), "<address>"), (("remove", ADDRESS), "is on the list"),
    ],
)  # fmt: skip
def test_a_command_that_cannot_be_done_says_why(home: Bench, argv: tuple[str, ...], why: str) -> None:
    """And does nothing."""
    with pytest.raises(HomeCommandRefused, match=why):
        run(home, "link", *argv)
    assert links(home) == []
