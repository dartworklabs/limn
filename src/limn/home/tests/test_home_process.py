"""A home as it really runs: its own process, over the real server of a paper. Who may do what is compared with a server of
one manuscript, for the home judges a request before the paper's server does."""

import http.client
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from limn.platform.files import HeldElsewhere, hold_exclusively
from limn.security.access import token_hash

from helpers import ROOT
from helpers_docker import fake_docker
from helpers_papers_home import ALICE, BOB, CAROL, DAVE, until, write_people

AGENT, ELSEWHERE = "limn_" + "a" * 43, "limn_" + "b" * 43
API = (ROOT / "src" / "limn" / "viewer" / "types" / "api.d.ts").read_text(encoding="utf-8")
PATHS = sorted(set(re.findall(r"'((?:GET|POST) /[^']*)'", API)))
# What makes a request one that the server would carry out, where {} is no such request.
BODIES: Mapping[str, object] = {
    "POST /api/pin": {"file": "paper.typ", "lo": 3, "hi": 3, "page": 1, "note": "new"},
    "POST /api/pins/{id}/edit": {"note": "other words"},
    "POST /api/pins/{id}/reply": {"text": "an answer"},
    "POST /api/members/add": {"login": "erin@example.com", "role": "viewer"},
    "POST /api/members/role": {"login": "erin@example.com", "role": "editor"},
    "POST /api/members/remove": {"login": "erin@example.com"},
}


def free_port() -> int:
    """A port nobody listens on."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@dataclass
class Served:
    """A server process, asked as the proxy before it would."""

    folder: Path
    command: list[str]
    port: int = field(default_factory=free_port)
    process: "subprocess.Popen[bytes] | None" = None

    def start(self) -> None:
        """Start it, and wait until it answers."""
        tools = self.folder / "bin"
        if not tools.exists():
            tools.mkdir()
            fake_docker(tools, "sha256:tools", self.folder / "docker.log")
        env = {name: value for name, value in os.environ.items() if not name.startswith(("LIMN_", "XDG_"))}
        env.update(PYTHONPATH=str(ROOT / "src"), PATH="%s:%s" % (tools, env["PATH"]), HOME=str(self.folder))
        env["XDG_RUNTIME_DIR"] = str(self.folder / "r")
        (self.folder / "r").mkdir(exist_ok=True)
        with (self.folder / "log").open("ab") as log:
            command = [sys.executable, *self.command, "--port", str(self.port)]
            self.process = subprocess.Popen(command, stdout=log, stderr=log, stdin=subprocess.DEVNULL, env=env)
        until(self.listens, 30)

    def listens(self) -> bool:
        """Whether it takes connections; a failure with its log when it ended."""
        assert self.process is not None
        assert self.process.poll() is None, (self.folder / "log").read_text()
        with socket.socket() as probe:
            return probe.connect_ex(("127.0.0.1", self.port)) == 0

    def end(self, how: signal.Signals = signal.SIGTERM) -> int:
        """End it -> its exit status."""
        assert self.process is not None
        self.process.send_signal(how)
        return self.process.wait(20)

    def ask(self, method: str, path: str, who: str | None, body: object = None) -> tuple[int, dict]:
        """One request of a login, of a token, or of nobody."""
        sent = {"Host": "127.0.0.1:%d" % self.port}
        if who is not None:
            sent.update({"Authorization": "Bearer " + who} if who.startswith("limn_") else {"X-Forwarded-User": who})
        raw = None
        if method == "POST":
            raw, sent["Content-Type"] = json.dumps({} if body is None else body).encode(), "application/json"
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            connection.request(method, path, raw, sent)
            answer = connection.getresponse()
            text = answer.read()
        finally:
            connection.close()
        return answer.status, json.loads(text) if text.startswith(b"{") else {}


def manuscript(folder: Path) -> Path:
    """A one-file manuscript."""
    made = folder / "ms"
    made.mkdir()
    (made / "paper.typ").write_text("= Heat pumps\n\nText.\n", encoding="utf-8")
    return made


def fill(state: Path, source: Path) -> None:
    """Three pins of the editor's, one in each state that something can be done to."""
    state.mkdir(parents=True, mode=0o700)
    author = {"login": BOB, "name": "Bob"}
    rows = [
        {"id": pid, "file": str(source / "paper.typ"), "lo": 3, "hi": 3, "page": 1, "note": "n", "author": author}
        for pid in (1, 2, 3)
    ]
    rows[1]["review"], rows[2]["done"] = True, True
    (state / "pins.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    (state / "pins.seq").write_text("3")


def tokens(access: Path) -> None:
    """An agent's token, and one that is good for another paper."""
    rows = [
        {"id": "1", "name": "agent", "hash": token_hash(AGENT), "created": "2027-01-01 00:00:00"},
        {"id": "2", "name": "old", "hash": token_hash(ELSEWHERE), "created": "2027-01-01 00:00:00", "paper": "other"},
    ]
    (access / "tokens.json").write_text(json.dumps({"version": 1, "tokens": rows}))


def home_in(folder: Path, *options: str) -> Served:
    """A home with the paper `heat`."""
    data, source = folder / "home", manuscript(folder)
    write_people(data, {ALICE: "owner", BOB: "editor", CAROL: "viewer"})
    tokens(data / "access")
    fill(data / "papers" / "heat" / "state", source)
    paper = {
        "id": "heat",
        "state": "ready",
        "source": {"kind": "folder", "folder": str(source), "pulled": False},
        "main": "paper.typ",
        "build_root": ".",
        "title": "Heat pumps",
        "added_by": ALICE,
        "added_at": "2027-01-01 00:00:00",
        "serve_args": [],
    }
    (data / "papers.json").write_text(json.dumps({"schema": "limn-papers/1", "papers": [paper]}))
    script = str(ROOT / "src" / "limn" / "home_server.py")
    return Served(folder, [script, "--name", "lab", "--data", str(data), *options])


def alone_in(folder: Path) -> Served:
    """A server of the same manuscript, with the same people, as it is without a home."""
    data, source = folder / "alone", manuscript(folder)
    write_people(data, {ALICE: "owner", BOB: "editor", CAROL: "viewer"})
    state = data / "state"
    fill(state, source)
    for file in (data / "access").iterdir():
        file.rename(state / file.name)
    tokens(state)
    command = ["-m", "limn", "serve", "--manuscript", str(source), "--state-dir", str(state)]
    return Served(folder, [*command, "--auth", "trusted-proxy", "--no-build"])


@pytest.fixture
def folder() -> Iterator[Path]:
    """A folder whose path is short enough for sockets."""
    with tempfile.TemporaryDirectory(prefix="lh") as made:
        yield Path(made)


@pytest.fixture
def home(folder: Path) -> Iterator[Served]:
    """A running home behind a proxy on this machine."""
    made = home_in(folder, "--auth", "trusted-proxy")
    made.start()
    try:
        until(lambda: made.ask("GET", "/p/heat/api/version", ALICE)[0] == 200, 30)
        yield made
    finally:
        if made.process is not None and made.process.poll() is None:
            made.end()


def asked_of(server: Served, base: str, who: str | None) -> dict[str, object]:
    """What becomes of every request of the API when who makes it: its status and why it was refused."""
    found: dict[str, object] = {}
    for named in PATHS:
        method, path = named.split(" ")
        for pid in ("1", "2", "3") if "{id}" in path else ("",):
            status, answer = server.ask(method, base + path.replace("{id}", pid), who, BODIES.get(named))
            found[(named + " " + pid).strip()] = (status, answer.get("reason") if status in (401, 403) else None)
    return found


def test_a_paper_in_a_home_lets_each_person_do_what_a_server_of_its_own_would(home: Served) -> None:
    """Every path of the API, for nobody, a stranger, a viewer, an agent, an editor and the owner. In the home alone the
    list of people cannot be turned off and an update is none of a paper's."""
    with tempfile.TemporaryDirectory(prefix="lh") as other:
        alone = alone_in(Path(other))
        alone.start()
        try:
            for who in (None, DAVE, CAROL, AGENT, BOB, ALICE):
                in_home, by_itself = asked_of(home, "/p/heat", who), asked_of(alone, "", who)
                differing = {
                    path: (said, by_itself[path])
                    for path, said in in_home.items()
                    if said != by_itself[path] and not path.startswith(("POST /api/update/", "GET /api/update/"))
                }
                assert differing == {}, who
                changed = [
                    path
                    for path, (status, _) in in_home.items()
                    if path.startswith("POST") and status < 300 and path != "POST /api/update/check"
                ]
                assert bool(changed) is (who in (AGENT, BOB, ALICE)), (who, changed)
        finally:
            alone.end()
    assert set(asked_of(home, "/p/heat", ELSEWHERE).values()) == {(401, "bad_token")}


def test_killed_it_leaves_no_server_behind_and_starts_again(home: Served) -> None:
    """The papers' servers see the end of the home however it came, and the pins are there again."""
    state = home.folder / "home" / "papers" / "heat" / "state"
    assert home.ask("POST", "/p/heat/api/pin", BOB, BODIES["POST /api/pin"])[0] == 200
    home.end(signal.SIGKILL)

    def let_go() -> bool:
        """Whether nobody has the paper's folder any more."""
        held = hold_exclusively(state / ".serve.lock")
        if isinstance(held, HeldElsewhere):
            return False
        held.release()
        return True

    until(let_go, 20)
    home.start()
    until(lambda: home.ask("GET", "/p/heat/api/version", ALICE)[0] == 200, 30)
    assert home.ask("GET", "/p/heat/api/pins/4", ALICE)[1]["pin"]["note"] == "new"


def test_a_second_home_of_the_folder_does_not_start(home: Served) -> None:
    """Two would each start the papers' servers and write one list."""
    other = Served(home.folder, home.command)
    with pytest.raises(AssertionError, match="another process serves the home"):
        other.start()
    assert home.ask("GET", "/api/papers", ALICE)[0] == 200


def test_it_ends_its_papers_when_it_is_stopped(home: Served) -> None:
    """A managed stop is a clean one."""
    assert home.end() == 0
    with socket.socket(socket.AF_UNIX) as probe:
        assert probe.connect_ex(str(home.folder / "r" / "limn" / "lab" / "heat.sock")) != 0


def test_on_a_computer_of_one_s_own_nobody_signs_in(folder: Path) -> None:
    """--auth local: who can open a connection as this account is the owner."""
    made = home_in(folder, "--auth", "local", "--local-user", ALICE)
    made.start()
    try:
        assert made.ask("GET", "/api/home", None)[1]["me"]["role"] == "owner"
    finally:
        assert made.end() == 0


@pytest.mark.parametrize(
    ("options", "broken", "said"),
    [
        (("--auth", "local", "--bind", "0.0.0.0"), None, "trusted-proxy"),
        (("--auth", "local"), "access/people.json", "nobody in"),
        (("--auth", "local"), "access/access.json", "cannot use"),
        (("--auth", "local"), "papers.json", "papers.json"),
    ],
)
def test_it_does_not_start_half_right(folder: Path, options: tuple[str, ...], broken: str | None, said: str) -> None:
    """A wrong start says what is wrong, and listens nowhere."""
    made = home_in(folder, *options)
    if broken is not None:
        (folder / "home" / broken).write_text('{"version": 1, "people": []}' if "people" in broken else "{")
    with pytest.raises(AssertionError, match=re.escape(said)):
        made.start()
    with socket.socket() as probe:
        assert probe.connect_ex(("127.0.0.1", made.port)) != 0
