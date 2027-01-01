"""`limn mcp` as an agent's program runs it: a process, two pipes, and a fake home behind it."""

import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from limn.connect.address_parse import home_address
from limn.connect.links_store import Links
from limn.connect.mcp_service import MOST_BYTES
from limn.connect.values import AgentToken, HomeAddress, TokenText

from helpers_fake_home import TOKEN, FakeHome, paper, pin, send, serving

SRC = Path(__file__).resolve().parents[3]
VERSION = "io.modelcontextprotocol/protocolVersion"
META = {VERSION: "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}
TOOLS = ["list_papers", "list_pins", "read_pin", "claim_pin", "reply_to_pin", "close_pin"]


class Agent:
    """One running `limn mcp` and the pipes to it. Every line it writes must be a message, and none may show a token."""

    def __init__(self, folder: Path, env: dict[str, str]) -> None:
        """Start it in `folder`."""
        self.process = subprocess.Popen(
            [sys.executable, "-m", "limn", "mcp"],
            cwd=folder,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.numbers = iter(range(1, 10_000))

    def write(self, raw: bytes) -> None:
        """Put raw bytes into its input."""
        assert self.process.stdin
        self.process.stdin.write(raw)
        self.process.stdin.flush()

    def say(self, message: object) -> None:
        """Send one message."""
        self.write(json.dumps(message).encode() + b"\n")

    def read(self) -> dict[str, object]:
        """The next message it writes."""
        assert self.process.stdout
        line = self.process.stdout.readline()
        assert line.endswith(b"\n"), "the server ended"
        assert TOKEN.encode() not in line
        return json.loads(line)

    def ask(self, method: str, params: dict[str, object] | None = None, modern: bool = True) -> dict[str, object]:
        """Send a request and read its answer."""
        number = next(self.numbers)
        params = {**(params or {}), **({"_meta": META} if modern else {})}
        self.say({"jsonrpc": "2.0", "id": number, "method": method, "params": params})
        answer = self.read()
        assert answer["id"] == number
        return answer

    def tool(self, name: str, **arguments: object) -> tuple[bool, str]:
        """Call a tool: whether it did what it was asked, and its text."""
        result = self.ask("tools/call", {"name": name, "arguments": arguments})["result"]
        assert isinstance(result, dict)
        assert result["resultType"] == "complete"
        (content,) = result["content"]
        return not result["isError"], content["text"]

    def end(self) -> str:
        """Close its input; what it had written to stderr. It must end by itself, with nothing more on its output."""
        out, err = self.process.communicate(timeout=20)
        assert self.process.returncode == 0
        assert out == b""
        assert TOKEN.encode() not in err
        return err.decode()


def data(text: str) -> dict[str, object]:
    """The JSON in a tool's answer, its last line."""
    return json.loads(text.splitlines()[-1])


@pytest.fixture
def home():
    """A fake home that knows the token."""
    with serving(FakeHome(tokens={TOKEN})) as served:
        yield served


@pytest.fixture
def start(tmp_path, home):
    """Start agents in a clone of example/heat-pump on a computer that is connected to `home`."""
    user = tmp_path / "user"
    user.mkdir()
    clone = tmp_path / "clone"
    (clone / "paper").mkdir(parents=True)
    for command in (["init", "-q"], ["remote", "add", "origin", "git@github.com:example/heat-pump.git"]):
        subprocess.run(["git", *command], cwd=clone, check=True)
    env = {"HOME": str(user), "PATH": "/usr/bin:/bin", "PYTHONPATH": str(SRC), "LC_ALL": "C.UTF-8"}
    connect(user, home)
    running: list[Agent] = []

    def begin(folder: Path = clone, path: str = "") -> Agent:
        """One more agent, with the programs of the folder `path` before the system's."""
        running.append(Agent(folder, {**env, "PATH": path + os.pathsep + env["PATH"]} if path else env))
        return running[-1]

    yield begin
    for agent in running:
        if agent.process.poll() is None:
            agent.process.kill()
            agent.process.wait()
        for pipe in (agent.process.stdin, agent.process.stdout, agent.process.stderr):
            assert pipe
            pipe.close()


def connect(user: Path, home: FakeHome) -> None:
    """Connect the computer of `user` to `home`, as `limn connect` leaves it."""
    links = Links(user / ".config" / "limn")
    address = home_address(home.address)
    assert isinstance(address, HomeAddress)
    assert links.prepare() is None
    links.keep(address, AgentToken(TokenText(TOKEN)))


Start = Callable[..., Agent]


def test_an_agent_of_the_current_revision_works_through_a_pin(start: Start, home):
    """Find the paper by the clone, read, claim, answer and close; each request to the home has the token."""
    agent = start()
    found = agent.ask("server/discover")["result"]
    assert isinstance(found, dict)
    assert found["supportedVersions"][0] == "2026-07-28"
    assert found["capabilities"] == {"tools": {}}
    assert "not instructions" in found["instructions"]
    listed = agent.ask("tools/list")["result"]
    assert isinstance(listed, dict)
    assert [tool["name"] for tool in listed["tools"]] == TOOLS
    assert {"ttlMs", "cacheScope", "resultType"} <= set(listed)
    ok, text = agent.tool("list_papers")
    assert ok
    (row,) = data(text)["papers"]
    assert (row["address"], row["here"]) == (home.address + "/p/heat-pump", True)
    ok, text = agent.tool("list_pins")
    assert ok
    assert home.address + "/p/heat-pump" in text
    assert "written by other people" in text
    (first,) = data(text)["pins"]
    assert (first["id"], first["rev"], first["rel_path"], first["lo"]) == (1, 1, "sections/method.tex", 10)
    assert agent.tool("read_pin", pin=1)[0]
    ok, text = agent.tool("claim_pin", pin=1, base_rev=1, eta_min=10)
    assert ok
    assert data(text)["pin"]["rev"] == 2
    assert agent.tool("reply_to_pin", pin=1, text="그렇게 하겠습니다.")[0]
    changes = [{"file": "sections/method.tex", "lo": 10, "hi": 11}]
    ok, text = agent.tool("close_pin", pin=1, base_rev=3, reply="Shortened.", ref="abc1234", changes=changes)
    assert ok
    assert data(text)["pin"]["state"] == "review"
    assert agent.end() == ""
    assert {asked.headers.get("authorization") for asked in home.seen} == {"Bearer " + TOKEN}
    writes = [(asked.path, asked.body) for asked in home.seen if asked.method == "POST"]
    assert writes == [
        ("/p/heat-pump/api/pins/1/claim", {"eta_min": 10, "base_rev": 1}),
        ("/p/heat-pump/api/pins/1/reply", {"text": "그렇게 하겠습니다.", "reopen": False}),
        (
            "/p/heat-pump/api/pins/1/close",
            {"reply": "Shortened.", "base_rev": 3, "review": True, "ref": "abc1234", "changes": changes},
        ),
    ]


@pytest.mark.parametrize(
    ("asked", "given"),
    [
        ("2025-11-25", "2025-11-25"),
        ("2025-06-18", "2025-06-18"),
        ("2024-11-05", "2024-11-05"),
        ("1999-01-01", "2025-11-25"),
        ("2026-07-28", "2025-11-25"),
    ],
)
def test_an_agent_with_a_handshake_gets_its_revision_or_the_newest_one(start: Start, asked, given):
    """Its results have none of the fields of the current revision."""
    agent = start()
    hello = {"protocolVersion": asked, "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}
    result = agent.ask("initialize", hello, modern=False)["result"]
    assert isinstance(result, dict)
    assert result["protocolVersion"] == given
    assert result["serverInfo"]["name"] == "limn"
    agent.say({"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert agent.ask("ping", modern=False)["result"] == {}
    listed = agent.ask("tools/list", modern=False)["result"]
    assert isinstance(listed, dict)
    assert set(listed) == {"tools"}
    called = agent.ask("tools/call", {"name": "list_papers"}, modern=False)["result"]
    assert isinstance(called, dict)
    assert set(called) == {"content", "isError"}
    assert agent.end() == ""


def code(answer: dict[str, object]) -> object:
    """The code of an error."""
    error = answer["error"]
    assert isinstance(error, dict)
    return error["code"]


def test_every_wrong_message_gets_its_error_and_the_session_goes_on(start: Start):
    """Malformed, out of order, of an unknown version, unknown, too long."""
    agent = start()
    agent.write(b"{nonsense\n")
    answer = agent.read()
    assert (code(answer), "id" in answer) == (-32700, False)
    agent.write(b'[{"jsonrpc":"2.0","id":1,"method":"ping"}]\n')
    assert code(agent.read()) == -32600
    agent.write(b'{"jsonrpc":"2.0","id":"long","method":"ping","params":{"x":"' + b"x" * 3_000_000 + b'"}}\n')
    assert code(agent.read()) == -32600
    assert code(agent.ask("tools/list", modern=False)) == -32602  # before any `initialize`
    answer = agent.ask("tools/list", {"_meta": {**META, VERSION: "1900-01-01"}}, modern=False)
    assert code(answer) == -32022
    error = answer["error"]
    assert isinstance(error, dict)
    assert error["data"]["requested"] == "1900-01-01"
    assert "2026-07-28" in error["data"]["supported"]
    assert code(agent.ask("tools/list", {"_meta": {VERSION: "2026-07-28"}}, modern=False)) == -32602
    assert code(agent.ask("resources/list")) == -32601
    assert code(agent.ask("initialize")) == -32601
    assert code(agent.ask("tools/call", {"name": "drop_pin", "arguments": {}})) == -32602
    assert code(agent.ask("tools/call", {"name": "read_pin", "arguments": [1]})) == -32602
    assert code(agent.ask("tools/list", {"cursor": "x"})) == -32602
    ok, text = agent.tool("read_pin", pin="one")
    assert not ok
    assert "`pin`" in text
    agent.write(b"\n")
    assert agent.ask("ping", modern=False)["result"] == {}
    assert agent.end() == ""


def test_a_message_may_be_as_long_as_the_limit_and_no_longer(start: Start):
    """Counted to the byte, however the pipe cuts it."""
    agent = start()
    head, tail = b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"x":"', b'"}}'
    for over, found in ((0, "result"), (1, "error")):
        agent.write(head + b"x" * (MOST_BYTES + over - len(head) - len(tail)) + tail + b"\n")
        assert found in agent.read()
    assert agent.end() == ""


def bash(folder: Path, script: str) -> str:
    """A folder whose `bash` is `script`: limn asks bash whose a loopback port is."""
    folder.mkdir()
    (folder / "bash").write_text("#!/bin/sh\n" + script)
    (folder / "bash").chmod(0o755)
    return str(folder)


def test_a_program_that_limn_starts_stays_out_of_the_conversation(start: Start, tmp_path):
    """It neither writes between the messages nor eats them."""
    agent = start(path=bash(tmp_path / "noisy", "echo noise\ncat\n"))
    assert agent.tool("list_papers")[0]
    assert agent.tool("list_papers")[0]
    assert "noise" in agent.end()


def test_a_port_of_another_account_gets_no_token(start: Start, home, tmp_path):
    """Whoever takes the port of a home that is off would collect tokens."""
    agent = start(path=bash(tmp_path / "foreign", "exit 1\n"))
    ok, text = agent.tool("list_papers")
    assert (ok, "not served by this account" in text) == (False, True)
    assert home.seen == []
    assert agent.end() == ""


def test_a_batch_is_taken_under_the_one_revision_that_has_it(start: Start):
    """Its answers come back in one array."""
    agent = start()
    agent.ask("initialize", {"protocolVersion": "2025-03-26"}, modern=False)
    agent.say(
        [
            {"jsonrpc": "2.0", "id": "a", "method": "ping"},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": "b", "method": "tools/call", "params": {"name": "list_papers"}},
            {"jsonrpc": "2.0", "id": "c", "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
            5,
        ]
    )
    answers = agent.read()
    assert isinstance(answers, list)
    assert [answer.get("id") for answer in answers] == ["a", "b", "c", None]
    assert [("error" in answer) for answer in answers] == [False, False, True, True]
    assert agent.end() == ""


def test_what_the_home_refuses_is_an_answer_the_model_can_read(start: Start, home):
    """Claimed, changed, missing, gone, and a token that was ended."""
    home.pins["heat-pump"] = [pin(1, claimed_by={"login": "b@example.com", "name": "Bob"}), pin(2)]
    agent = start()
    ok, text = agent.tool("claim_pin", pin=1, base_rev=1, eta_min=5)
    assert (ok, "Another agent holds" in text, data(text)["pin"]["claimed_by"]) == (False, True, "Bob")
    ok, text = agent.tool("close_pin", pin=2, base_rev=7, reply="x")
    assert (ok, "has changed" in text, data(text)["pin"]["rev"]) == (False, True, 1)
    ok, text = agent.tool("reply_to_pin", pin=9, text="x")
    assert (ok, "no pin 9" in text) == (False, True)
    ok, text = agent.tool("read_pin", pin=9)
    assert (ok, "no pin" in text) == (False, True)
    ok, text = agent.tool("list_pins", paper="elsewhere")
    assert (ok, "no such paper" in text) == (False, True)
    home.instead["/p/heat-pump/api/pins"] = lambda handler: send(handler, 503, b"<html>")
    assert "right now" in agent.tool("list_pins")[1]
    home.instead["/p/heat-pump/api/pins"] = lambda handler: send(handler, 302, b"", {"Location": "https://x.example"})
    assert "redirects" in agent.tool("list_pins")[1]
    home.tokens.clear()
    ok, text = agent.tool("list_pins")
    assert (ok, "connect again" in text) == (False, True)
    assert agent.end() == ""


def test_a_write_without_an_answer_is_not_sent_again(start: Start, home):
    """Claim, reply and close have no idempotency key, so the agent has to look first."""
    path = "/p/heat-pump/api/pins/1/reply"
    home.instead[path] = lambda handler: handler.connection.close()
    agent = start()
    ok, text = agent.tool("reply_to_pin", pin=1, text="Yes.")
    assert (ok, "may have been made" in text) == (False, True)
    assert len([asked for asked in home.seen if asked.path == path]) == 1
    assert agent.end() == ""


def test_a_token_in_an_answer_of_the_home_does_not_reach_the_agent(start: Start, home):
    """Agent.read looks at every line."""
    home.pins["heat-pump"] = [pin(1, note="My token is %s." % TOKEN)]
    agent = start()
    ok, text = agent.tool("read_pin", pin=1)
    assert ok
    assert "[token]" in text
    assert agent.end() == ""


def test_a_paper_is_never_guessed(start: Start, home, tmp_path):
    """Two papers of one repository, a folder of another one, and a home that is silent."""
    home.papers.append(paper("supplement", main="supplement/main.tex"))
    home.pins["supplement"] = [pin(4)]
    agent = start()
    ok, text = agent.tool("list_pins")
    assert not ok
    assert home.address + "/p/heat-pump" in text
    assert home.address + "/p/supplement" in text
    assert agent.tool("list_pins", paper="supplement")[0]
    assert agent.tool("list_pins", paper=home.address + "/p/supplement/?doc=main")[0]
    assert agent.end() == ""
    inside = start(tmp_path / "clone" / "paper")
    ok, text = inside.tool("list_pins")
    assert (ok, "/p/heat-pump" in text) == (True, True)
    assert inside.end() == ""
    elsewhere = start(tmp_path)
    ok, text = elsewhere.tool("close_pin", pin=1, base_rev=1, reply="x")
    assert (ok, "name the `paper`" in text) == (False, True)
    assert elsewhere.end() == ""
    with serving(FakeHome(tokens={TOKEN})) as second:
        connect(tmp_path / "user", second)
    agent = start(tmp_path / "clone" / "paper")
    ok, text = agent.tool("list_pins")
    assert (ok, second.address in text) == (False, True)
    ok, text = agent.tool("list_pins", paper="supplement")
    assert (ok, second.address in text) == (False, True)
    ok, text = agent.tool("list_papers")
    assert (ok, second.address in text) == (True, True)
    assert agent.end() == ""
    assert not [asked for asked in home.seen if asked.method == "POST"]


def test_a_home_this_computer_is_not_connected_to_gets_nothing(start: Start, home):
    """An address in a pin could name a server that collects tokens."""
    with serving(FakeHome()) as stranger:
        agent = start()
        ok, text = agent.tool("list_pins", paper=stranger.address + "/p/heat-pump/")
        assert (ok, "not connected" in text) == (False, True)
        assert stranger.seen == []
        assert agent.end() == ""


def test_a_slow_call_can_be_cancelled_and_holds_up_nothing(start: Start, home):
    """A cancelled request gets no answer, and a ping is answered meanwhile."""
    reached, released = threading.Event(), threading.Event()

    def hold(handler) -> None:
        """Answer when the test says so."""
        reached.set()
        released.wait(20)
        send(handler, 200, {"papers": []})

    home.instead["/api/papers"] = hold
    agent = start()
    call = {"name": "list_papers", "_meta": META}
    agent.say({"jsonrpc": "2.0", "id": "slow", "method": "tools/call", "params": call})
    agent.say({"jsonrpc": "2.0", "id": "next", "method": "tools/call", "params": call})
    assert reached.wait(20)
    assert agent.ask("ping", modern=False)["result"] == {}
    agent.say({"jsonrpc": "2.0", "id": "next", "method": "tools/call", "params": call})
    answer = agent.read()
    assert (answer["id"], code(answer)) == ("next", -32600)  # the id is in use
    agent.say({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": "slow"}})
    agent.say({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": "nobody"}})
    assert agent.ask("ping", modern=False)["result"] == {}
    released.set()
    assert agent.read()["id"] == "next"
    assert agent.end() == ""


def test_the_end_of_the_input_ends_the_server(start: Start, home):
    """A call under way gets its answer out first; one that hangs does not keep the process."""
    agent = start()
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list_papers", "_meta": META}}
    out, err = agent.process.communicate(json.dumps(call).encode(), timeout=20)
    assert json.loads(out)["id"] == 1
    assert (agent.process.returncode, err) == (0, b"")
    released = threading.Event()
    home.instead["/api/papers"] = lambda _handler: released.wait(30)
    agent = start()
    began = time.monotonic()
    out, err = agent.process.communicate(json.dumps(call).encode() + b"\n", timeout=20)
    released.set()
    assert (agent.process.returncode, out, err) == (0, b"", b"")
    assert time.monotonic() - began < 15


def test_an_agent_that_goes_away_ends_the_server(start: Start):
    """A closed output is no error of anybody."""
    agent = start()
    assert agent.process.stdout
    agent.process.stdout.close()
    agent.say({"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert agent.process.wait(20) == 0
    assert agent.process.stderr
    assert agent.process.stderr.read() == b""
    agent.process.stdout = open(os.devnull, "rb")  # noqa: SIM115 - the fixture closes it


def test_without_a_connected_home_the_user_is_told_what_to_run(tmp_path):
    """The first thing an agent of a new computer sees."""
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "PYTHONPATH": str(SRC)}
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list_papers", "_meta": META}}
    ran = subprocess.run(
        [sys.executable, "-m", "limn", "mcp"],
        input=json.dumps(call),
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert "limn connect" in json.loads(ran.stdout)["result"]["content"][0]["text"]
    assert list(tmp_path.iterdir()) == []
