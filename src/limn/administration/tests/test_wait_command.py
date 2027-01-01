"""`limn wait` as an agent runs it: the command line, the token rules, and a real server whose pins people touch."""

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from limn.administration.wait_command_service import instance_target, parse_wait, url_target
from limn.administration.wait_service import Gone, NobodyListens, NoToken, Token, TokenChoice, TokenUnusable
from limn.platform.private_token import NoTokenFile, RefusedTokenFile, StoredToken, read_private_token

ROOT = Path(__file__).resolve().parents[4]
SRC = ROOT / "src"
TOKEN = "limn_" + "a" * 43
AGAIN = "make a new one"


def free_port() -> int:
    """A loopback port nothing listens on right now."""
    with socket.create_server(("127.0.0.1", 0)) as probe:
        return probe.getsockname()[1]


@dataclass
class Instance:
    """One configured instance `paper` in an own home folder, and its server when it runs."""

    home: Path
    port: int
    server: subprocess.Popen[bytes] | None = None

    def environment(self) -> dict[str, str]:
        """The environment of every process here, without the LIMN_* and XDG_* settings of the testing machine and
        without the TZ of the testing shell, which a unit does not get either."""
        env = {key: value for key, value in os.environ.items() if not key.startswith(("LIMN_", "XDG_"))}
        env.pop("TZ", None)
        return env | {"PYTHONPATH": str(SRC), "HOME": str(self.home), "USER": "alice"}

    def run(self, *args: str, **environment: str) -> subprocess.CompletedProcess[str]:
        """Run `limn` in this home."""
        return subprocess.run(
            [sys.executable, "-m", "limn", *args],
            capture_output=True,
            text=True,
            timeout=60,
            env=self.environment() | environment,
            check=False,
        )

    def start(self) -> None:
        """Start the server and wait until it answers."""
        source = ["--manuscript", str(self.home / "source"), "--doc", "notes=Notes:notes.md"]
        rest = ["--state-dir", str(self.home / "state"), "--auth", "local", "--port", str(self.port)]
        with (self.home / "server.log").open("ab") as log:
            self.server = subprocess.Popen(
                [sys.executable, "-m", "limn", "serve", *source, *rest], stdout=log, stderr=log, env=self.environment()
            )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                self.call("GET", "/api/meta?light=1")
            except OSError:
                time.sleep(0.05)
            else:
                return
        pytest.fail((self.home / "server.log").read_text())

    def stop(self) -> None:
        """Stop the server if it runs."""
        if self.server is not None:
            self.server.kill()
            self.server.wait(10)
            self.server = None

    def call(self, method: str, path: str, body: object = None, token: str | None = None) -> dict[str, object]:
        """One request: as the local owner without a token, as an agent with one."""
        headers = {"Content-Type": "application/json"} | ({"Authorization": "Bearer " + token} if token else {})
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data, headers, method=method)
        with urllib.request.urlopen(request, timeout=10) as answer:
            return json.loads(answer.read())

    def token(self) -> str:
        """The agent token in the instance's token file."""
        return (self.home / ".config" / "limn" / "paper.token").read_text().strip()


@pytest.fixture
def instance(tmp_path) -> Iterator[Instance]:
    """The instance `paper` with its config and token file; its server is not running yet."""
    config = tmp_path / ".config" / "limn"
    config.mkdir(parents=True)
    (tmp_path / "state").mkdir()
    (tmp_path / "source").mkdir()
    (tmp_path / "source" / "notes.md").write_text("# Notes\n\nOne line.\n\nAnother line.\n")
    made = Instance(tmp_path, free_port())
    (config / "paper.env").write_text(f'PORT="{made.port}"\nSTATE_DIR="{tmp_path / "state"}"\n')
    created = made.run("token", "create", "paper", "--save")
    assert created.returncode == 0, created.stderr
    yield made
    made.stop()


def test_pins_come_back_when_a_person_has_the_last_word_and_not_after_an_agents_answer(instance):
    """The whole round on a real server: new, answered, replied to, edited after an answer, and closed."""
    once = ("wait", "paper", "--quiet", "0", "--timeout", "0")
    instance.start()
    assert instance.run(*once).returncode == 3
    number = instance.call("POST", "/api/pin", {"file": "notes.md", "lo": 3, "hi": 3, "note": "Which line?"})["id"]
    ready = instance.run(*once)
    assert ready.returncode == 0, ready.stderr
    assert ready.stdout == f"1 pin is ready: {number}\nRead http://127.0.0.1:{instance.port}/pins.md\n"
    answer = {"text": "Do you mean the first one?"}
    instance.call("POST", f"/api/pins/{number}/reply", answer, instance.token())
    assert instance.run(*once).returncode == 3
    instance.call("POST", f"/api/pins/{number}/reply", {"text": "Yes."})
    assert instance.run(*once).returncode == 0
    instance.call("POST", f"/api/pins/{number}/reply", answer, instance.token())
    assert instance.run(*once).returncode == 3
    pin = instance.call("GET", f"/api/pins/{number}")["pin"]
    assert isinstance(pin, dict)
    instance.call("POST", f"/api/pins/{number}/edit", {"note": "The first line.", "base_rev": pin["rev"]})
    assert instance.run(*once).returncode == 0
    instance.call("POST", f"/api/pins/{number}/close", {"reply": "Done."}, instance.token())
    timed_out = instance.run(*once, "--json")
    assert timed_out.returncode == 3
    assert json.loads(timed_out.stdout)["result"] == "timeout"


def test_a_limit_exactly_a_minute_longer_is_taken():
    """0.14 + 1 is a little more than 1.14 in binary fractions; the person wrote a minute."""
    assert parse_wait(["--url", "http://127.0.0.1:1", "--quiet", "0.14", "--timeout", "1.14"]).timeout == 1.14


def test_a_pin_just_made_waits_for_the_quiet_time(instance):
    """Within the quiet time the pin is not reported, although it is an agent's turn."""
    instance.start()
    instance.call("POST", "/api/pin", {"file": "notes.md", "lo": 3, "hi": 3, "note": "Which line?"})
    assert instance.run("wait", "paper", "--quiet", "5", "--timeout", "0").returncode == 3


def test_the_time_zone_of_the_shell_does_not_end_the_quiet_time(instance):
    """The server writes its local time, and a unit gets no TZ from a shell: read as a zone further east, a pin made
    just now would be hours old."""
    instance.start()
    instance.call("POST", "/api/pin", {"file": "notes.md", "lo": 3, "hi": 3, "note": "Which line?"})
    assert instance.run("wait", "paper", "--quiet", "5", "--timeout", "0", TZ="EAST-14").returncode == 3


def test_url_takes_the_token_from_the_environment_and_never_prints_it(instance):
    """The same server by address: an agent with LIMN_TOKEN, a person without it, a refusal with a wrong one."""
    instance.start()
    instance.call("POST", "/api/pin", {"file": "notes.md", "lo": 3, "hi": 3, "note": "Which line?"})
    base = f"http://127.0.0.1:{instance.port}"
    once = ("wait", "--url", base + "/", "--quiet", "0", "--timeout", "0", "--json")
    good = instance.run(*once, LIMN_TOKEN=instance.token())
    assert good.returncode == 0, good.stderr
    assert json.loads(good.stdout) == {"result": "ready", "pins": [1], "pins_md": base + "/pins.md"}
    person = instance.run(*once)
    assert person.returncode == 1
    assert "limn token create" in person.stderr
    refused = instance.run(*once, LIMN_TOKEN=TOKEN)
    assert refused.returncode == 1
    assert "HTTP 401" in refused.stderr
    failure = json.loads(refused.stdout)
    assert failure["result"] == "failed"
    assert "HTTP 401" in failure["message"]
    for result in (good, person, refused):
        assert instance.token() not in result.stdout + result.stderr
        assert TOKEN not in result.stdout + result.stderr


@pytest.mark.parametrize(
    ("args", "status", "words"),
    [
        (("wait",), 2, "instance name or --url"),
        (("wait", "paper", "--url", "http://127.0.0.1:1"), 2, "instance name or --url"),
        (("wait", "paper", "--quiet", "-1"), 2, "minutes"),
        (("wait", "paper", "--timeout", "nan"), 2, "minutes"),
        (("wait", "--url", "http://127.0.0.1:1", "--timeout", "5.9"), 2, "a minute longer than --quiet"),
        (("wait", "nobody"), 1, "nobody"),
        (("wait", "../paper"), 1, "name must match"),
        (("wait", "--url", "ftp://host.example.com"), 1, "--url takes an address"),
        (("wait", "--url", "https://host.example.com:port"), 1, "Port"),
        (("wait", "--url", "https://alice:secret@host.example.com"), 1, "no user name or password"),
    ],
)
def test_what_cannot_work_is_refused_before_waiting(instance, args, status, words):
    """Wrong usage is 2 and an unknown instance or address 1, each with its reason and no traceback."""
    result = instance.run(*args)
    assert (result.returncode, result.stdout) == (status, "")
    assert words in result.stderr
    assert "Traceback" not in result.stderr
    assert "secret" not in result.stderr


@pytest.mark.parametrize("end", ["\r", "\n", "\r\n", " ", "\u00a0"])
def test_a_token_with_a_stray_character_is_refused_without_printing_it(instance, end):
    """An .env file with Windows line ends leaves one. The HTTP library names the whole header in its error."""
    result = instance.run(
        "wait", "--url", "https://host.invalid", "--quiet", "0", "--timeout", "0", LIMN_TOKEN=TOKEN + end
    )
    assert (result.returncode, result.stdout) == (1, "")
    assert "LIMN_TOKEN" in result.stderr
    assert TOKEN not in result.stderr


def test_the_token_goes_only_to_this_accounts_listener(instance, monkeypatch):
    """Ours: sent. Another account's: refused for good. Nobody's: a server that may be restarting. Ours
    a moment later: it came up between the two looks. No file: none."""
    monkeypatch.setenv("LIMN_CONFIG_DIR", str(instance.home / ".config" / "limn"))
    here = f"http://127.0.0.1:{instance.port}"
    assert instance_target("paper", lambda port: port == instance.port).token(here) == Token(instance.token())
    assert instance_target("paper", lambda _port: False).token(here) == NobodyListens()
    with socket.create_server(("127.0.0.1", instance.port)):
        refused = instance_target("paper", lambda _port: False).token(here)
        answers = iter([False, True])
        assert instance_target("paper", lambda _port: next(answers)).token(here) == Token(instance.token())
    assert isinstance(refused, TokenUnusable)
    assert instance.token() not in refused.why
    (instance.home / ".config" / "limn" / "paper.token").unlink()
    assert instance_target("paper", lambda _port: False).token(here) == NoToken()


def test_an_instance_is_followed_to_another_port_and_missed_when_it_is_removed(instance, monkeypatch):
    """The config is read before every request: the address it gives now, or that the instance is gone."""
    monkeypatch.setenv("LIMN_CONFIG_DIR", str(instance.home / ".config" / "limn"))
    config = instance.home / ".config" / "limn" / "paper.env"
    target = instance_target("paper", lambda _port: True)
    assert target.base() == f"http://127.0.0.1:{instance.port}"
    config.write_text('PORT="18999"\n')
    assert target.base() == "http://127.0.0.1:18999"
    config.unlink()
    gone = target.base()
    assert isinstance(gone, Gone)
    assert "limn list" in gone.why


@pytest.mark.parametrize("options", [(), ("--json",)])
def test_a_result_nobody_gets_is_a_failure_with_a_reason(instance, options):
    """Status 0 would say that the numbers were told; Python's own 120 is in no table of exit statuses."""
    instance.start()
    instance.call("POST", "/api/pin", {"file": "notes.md", "lo": 3, "hi": 3, "note": "Which line?"})
    reader, writer = os.pipe()
    os.close(reader)
    lost = subprocess.run(
        [sys.executable, "-m", "limn", "wait", "paper", "--quiet", "0", "--timeout", "0", *options],
        stdout=writer,
        stderr=subprocess.PIPE,
        text=True,
        timeout=60,
        env=instance.environment(),
        check=False,
    )
    os.close(writer)
    assert lost.returncode == 1
    assert "the result could not be printed" in lost.stderr
    assert "Exception ignored" not in lost.stderr


@pytest.mark.parametrize("options", ["", "--json"])
def test_a_result_for_a_closed_stdout_is_a_failure_with_a_reason(instance, options):
    """Python prints into a closed stdout without an error, so the numbers went nowhere and nothing said so."""
    instance.start()
    lost = subprocess.run(
        ["sh", "-c", 'exec "$0" -m limn wait paper --quiet 0 --timeout 0 %s >&-' % options, sys.executable],
        stderr=subprocess.PIPE,
        text=True,
        timeout=60,
        env=instance.environment(),
        check=False,
    )
    assert lost.returncode == 1
    assert lost.stderr.endswith("limn: the result could not be printed: stdout is closed\n")


def test_a_missing_bash_is_named_and_not_taken_for_another_accounts_server(instance, tmp_path):
    """Without bash nobody can tell whose the port is: the message names bash, and the token is not sent."""
    instance.start()
    (tmp_path / "bin").mkdir()
    refused = instance.run("wait", "paper", "--timeout", "1", PATH=str(tmp_path / "bin"))
    assert refused.returncode == 1
    assert "bash is required" in refused.stderr
    assert "this account" not in refused.stderr
    assert instance.token() not in refused.stdout + refused.stderr


def test_an_address_token_stays_off_plain_http_and_off_foreign_local_ports():
    """https anywhere, plain http only on the loopback address of this account's own server."""

    def asked(address: str, value: str | None, own_listener: Callable[[int], bool]) -> TokenChoice:
        """What `limn wait --url <address>` would send there."""
        return url_target(address, value, own_listener, lambda _url: None).token(address)

    assert asked("https://host.example.com", TOKEN, lambda _port: False) == Token(TOKEN)
    assert asked("http://localhost:8000", TOKEN, lambda port: port == 8000) == Token(TOKEN)
    assert asked("http://host.example.com", None, lambda _port: False) == NoToken()
    with pytest.raises(ValueError, match="plain http") as refused:
        url_target("http://host.example.com", TOKEN, lambda _port: True, lambda _url: None)
    assert TOKEN not in str(refused.value)
    with socket.create_server(("127.0.0.1", 0)) as foreign:
        address = "http://127.0.0.1:%d" % foreign.getsockname()[1]
        assert isinstance(asked(address, TOKEN, lambda _port: False), TokenUnusable)


def test_a_paper_of_a_connected_home_is_asked_with_the_token_kept_for_the_home(tmp_path):
    """LIMN_TOKEN still comes first, and the file is read each time under the rules of every token file."""
    kept = tmp_path / "home.token"
    address = "https://limn.example.ts.net/p/heat-pump/"

    def target(value: str | None, url: str = address):
        """What the command asks for `url`."""
        return url_target(url, value, lambda _port: False, lambda asked: kept if asked.startswith(address) else None)

    other = "limn_" + "b" * 43
    asked = target(None)
    assert asked.name == address.rstrip("/")
    assert asked.token(asked.name) == NoToken()
    kept.write_text(TOKEN + "\n")
    assert isinstance(asked.token(asked.name), TokenUnusable)
    kept.chmod(0o600)
    assert asked.token(asked.name) == Token(TOKEN)
    assert target(other).token(address) == Token(other)
    assert target(None, "https://limn.example.ts.net/").token(address) == NoToken()


def test_a_token_file_is_used_only_when_it_is_private_and_regular(tmp_path):
    """The rules of token_of in instances.sh: no link, no folder, no pipe, nothing others can read, one token line."""
    good = tmp_path / "good"
    good.write_text(TOKEN + "\n")
    good.chmod(0o600)
    assert read_private_token(good, AGAIN) == StoredToken(TOKEN)
    assert read_private_token(tmp_path / "missing", AGAIN) == NoTokenFile()
    link, folder, pipe, shared, other = (tmp_path / name for name in ("link", "folder", "pipe", "shared", "other"))
    link.symlink_to(good)
    folder.mkdir(mode=0o700)
    os.mkfifo(pipe, 0o600)
    shared.write_text(TOKEN)
    shared.chmod(0o640)
    other.write_text("hunter2\n")
    other.chmod(0o600)
    for path in (link, folder, pipe, shared, other):
        refused = read_private_token(path, AGAIN)
        assert isinstance(refused, RefusedTokenFile), path
        assert "hunter2" not in refused.why
        assert TOKEN not in refused.why


def test_a_home_is_not_waited_for_as_one_paper(instance):
    """Its pins are in several papers, each with an address of its own."""
    (instance.home / ".config" / "limn" / "lab.env").write_text('KIND="home"\nPORT="%d"\n' % instance.port)
    asked = instance.run("wait", "lab")
    assert asked.returncode == 1 and "limn wait --url" in asked.stderr
