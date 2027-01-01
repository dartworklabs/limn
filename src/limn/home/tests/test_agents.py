"""Agents connected with a code: a code works once, for a while, for whom it was made, and its token ends with a press."""

import json
import shlex
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from limn.home.agents_service import AT_ONCE, GOOD_FOR, NOT_GOOD, TOO_FAST, TOO_MANY, WRONG_MOST, Codes
from limn.home.values import Login

from helpers_papers_home import ALICE, BOB, CAROL, Bench, bench, until

WHO = Login(BOB)


@pytest.fixture
def home(tmp_path: Path) -> Iterator[Bench]:
    """A home."""
    with tempfile.TemporaryDirectory(prefix="lh") as run, bench(tmp_path, Path(run)) as made:
        yield made


class Clock:
    """A clock a test moves."""

    def __init__(self) -> None:
        """Somewhere."""
        self.now = 500.0

    def __call__(self) -> float:
        """The moment."""
        return self.now


def test_a_code_works_once_and_however_it_is_typed() -> None:
    """Lower case and lost dashes are what happens when a person copies by hand."""
    codes = Codes()
    first, second = codes.new(WHO), codes.new(WHO)
    assert isinstance(first, str) and isinstance(second, str)
    assert codes.take(first.lower().replace("-", ""), "a") == WHO
    assert codes.take(first, "a") is NOT_GOOD
    assert codes.take(second, "a") == WHO


def test_a_code_is_over_after_ten_minutes() -> None:
    """One second before it works, at the end it does not."""
    clock = Clock()
    codes = Codes(clock)
    early, late = codes.new(WHO), codes.new(WHO)
    clock.now += GOOD_FOR - 1
    assert codes.take(str(early), "a") == WHO
    clock.now += 1
    assert codes.take(str(late), "a") is NOT_GOOD


def test_a_person_has_few_codes_at_once() -> None:
    """One more is refused until one is used or over; another person is not held up."""
    clock = Clock()
    codes = Codes(clock)
    made = [codes.new(WHO) for _ in range(AT_ONCE)]
    assert codes.new(WHO) is TOO_MANY
    assert isinstance(codes.new(Login(ALICE)), str)
    codes.take(str(made[0]), "a")
    assert isinstance(codes.new(WHO), str)
    assert codes.new(WHO) is TOO_MANY
    clock.now += GOOD_FOR
    assert isinstance(codes.new(WHO), str)


def test_guessing_is_slowed_for_the_address_that_guesses() -> None:
    """The right code helps it no more either, until a minute has passed; others go on."""
    clock = Clock()
    codes = Codes(clock)
    good = str(codes.new(WHO))
    for _ in range(WRONG_MOST):
        assert codes.take("WRONG", "guesser") is NOT_GOOD
    assert codes.take(good, "guesser") is TOO_FAST
    assert codes.take("WRONG", "somebody else") is NOT_GOOD
    clock.now += 61
    assert codes.take(good, "guesser") == WHO


def test_a_code_s_text_is_kept_nowhere() -> None:
    """Only its hash is."""
    codes = Codes()
    made = str(codes.new(WHO))
    assert made not in repr(codes)
    assert made.replace("-", "") not in repr(codes)


def connect(home: Bench, login: str, device: str = "laptop") -> dict:
    """An agent of login."""
    code = home.post("/api/agents/code", login=login).json["code"]
    answer = home.post("/api/agents/redeem", {"code": code, "device": device}, login=None)
    assert answer.status == 200, answer.body
    return answer.json


def test_the_command_works_on_a_computer_without_limn(home: Bench) -> None:
    """It runs this home's own version, from limn's repository: the package called limn on PyPI is another program."""
    made = home.post("/api/agents/code", login=BOB).json
    version = home.get("/api/version", login=BOB).json["version"]
    source = "git+https://github.com/dartworklabs/limn@v%s" % version
    words = ["uvx", "--from", source, "limn", "connect", "https://limn.example.ts.net", "--code", made["code"]]
    assert made["command"].split(" ") == words


def test_the_address_of_an_odd_host_is_one_word_of_the_command(tmp_path: Path) -> None:
    """A home that was not told its address takes it from the request. A browser sends no such host, but a command is
    pasted into a shell."""
    with tempfile.TemporaryDirectory(prefix="lh") as run, bench(tmp_path, Path(run), address=None) as home:
        for host in ("a;id;.ts.net", "$(id).ts.net", "a'b.ts.net"):
            made = home.post("/api/agents/code", login=BOB, headers={"Host": host}).json
            words = shlex.split(made["command"], comments=True)
            assert words == ["uvx", "--from", words[2], "limn", "connect", made["address"], "--code", made["code"]]
            assert host in made["address"]


def test_a_computer_gets_a_token_for_every_paper_and_no_right_of_a_person(home: Bench) -> None:
    """What it was told, what is stored, and what it may do."""
    made = connect(home, BOB)
    assert (made["login"], made["address"]) == (BOB, "https://limn.example.ts.net")
    stored = (home.data / "access" / "tokens.json").read_text()
    assert made["token"] not in stored
    row = json.loads(stored)["tokens"][0]
    assert (row["owner"], row["device"], row["id"]) == (BOB, "laptop", made["id"])
    assert "paper" not in row
    audit = (home.data / "access" / "audit.jsonl").read_text()
    assert '"token_created"' in audit
    assert made["token"] not in audit
    bearer = {"Authorization": "Bearer " + made["token"]}
    assert home.get("/api/papers", None, headers=bearer).status == 200
    assert home.post("/api/agents/code", login=None, headers=bearer).status == 403


def test_a_person_sees_and_ends_their_own_agents_and_an_owner_everyone_s(home: Bench) -> None:
    """Nobody else learns that there are any."""
    bob, alice = connect(home, BOB), connect(home, ALICE, "desk")
    assert [one["id"] for one in home.get("/api/agents", BOB).json["agents"]] == [bob["id"]]
    assert home.get("/api/agents", CAROL).json["agents"] == []
    assert {(one["id"], one["mine"]) for one in home.get("/api/agents", ALICE).json["agents"]} == {
        (bob["id"], False),
        (alice["id"], True),
    }
    assert home.post("/api/agents/%s/revoke" % alice["id"], login=BOB).status == 404
    assert home.post("/api/agents/%s/revoke" % bob["id"], login=CAROL).status == 404
    bearer = {"Authorization": "Bearer " + bob["token"]}
    assert home.get("/api/home", None, headers=bearer).status == 200
    assert home.post("/api/agents/%s/revoke" % bob["id"], login=ALICE).status == 200
    assert home.get("/api/home", None, headers=bearer).status == 401
    assert home.post("/api/agents/%s/revoke" % bob["id"], login=ALICE).status == 404


def people(home: Bench, **roles: str) -> None:
    """Change the list of people while the home runs."""
    path = home.data / "access" / "people.json"
    rows = [{"login": name + "@example.com", "name": name, "role": role} for name, role in roles.items()]
    path.write_text(json.dumps({"version": 1, "people": rows}))


def test_who_leaves_takes_their_agents_and_codes_along(home: Bench) -> None:
    """Off the list, or only looking: neither the token nor a code made before is good."""
    made = connect(home, BOB)
    bearer = {"Authorization": "Bearer " + made["token"]}
    code = home.post("/api/agents/code", login=BOB).json["code"]
    other = home.post("/api/agents/code", login=BOB).json["code"]
    people(home, alice="owner", bob="viewer", carol="editor")
    assert home.get("/api/home", None, headers=bearer).status == 401
    assert home.post("/api/agents/redeem", {"code": code, "device": "x"}, login=None).json["reason"] == "bad_code"
    people(home, alice="owner")
    assert home.get("/api/home", None, headers=bearer).status == 401
    assert home.post("/api/agents/redeem", {"code": other, "device": "x"}, login=None).status == 403


def test_who_comes_back_starts_without_their_old_agents(home: Bench) -> None:
    """A token that was lost with its owner's leave is not good again on the day they return. Those without an owner, and
    everyone's while the list cannot be read, stay."""
    left, stays = connect(home, BOB), connect(home, ALICE)
    path = home.data / "access" / "people.json"
    good = path.read_text()

    def held() -> set[str]:
        """The tokens there are."""
        return {row["id"] for row in json.loads((home.data / "access" / "tokens.json").read_text())["tokens"]}

    path.write_text("{")
    home.home.agents.end_those_of_who_left()
    assert held() == {left["id"], stays["id"]}
    people(home, alice="owner")
    until(lambda: held() == {stays["id"]})
    path.write_text(good)
    bearer = {"Authorization": "Bearer " + left["token"]}
    assert home.get("/api/home", None, headers=bearer).status == 401
    audit = home.data / "access" / "audit.jsonl"
    until(lambda: '"login": "limn-home"' in audit.read_text())


def test_a_request_for_a_token_says_little_when_it_fails(home: Bench) -> None:
    """Each wrong body gets one sentence; too many wrong codes get 429."""
    for body in ({}, {"code": 5}, {"code": "a" * 500}, {"code": ""}):
        assert home.post("/api/agents/redeem", body, login=None).json["reason"] == "bad_field"
    statuses = [home.post("/api/agents/redeem", {"code": "WRONG"}, login=None).status for _ in range(WRONG_MOST + 1)]
    assert statuses == [403] * WRONG_MOST + [429]


def test_two_computers_of_one_name_are_told_apart(home: Bench) -> None:
    """Each has a token of its own, and a strange name makes no trouble."""
    first, second = connect(home, BOB, "laptop"), connect(home, BOB, "laptop")
    odd = connect(home, BOB, " 연구실   컴퓨터 ")
    rows = {one["id"]: one for one in home.get("/api/agents", BOB).json["agents"]}
    assert rows[first["id"]]["device"] == rows[second["id"]]["device"] == "laptop"
    assert rows[odd["id"]]["device"] == "연구실 컴퓨터"
