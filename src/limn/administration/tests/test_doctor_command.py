"""`limn doctor` as a person runs it: the commands it prints are run, against real servers and an own home folder.

`tailscale`, `systemctl`, `docker` and the TeX tools are small scripts here, and PATH holds nothing else of the testing
machine but the programs in SYSTEM. Every run of the command is checked to leave the home and the manuscript as they were.
"""

import http.server
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
SRC = ROOT / "src"
SYSTEM = (
    *("bash", "sh", "awk", "sed", "grep", "cat", "cut", "tr", "head", "tail", "sort", "uniq", "wc", "id", "uname"),
    *("dirname", "basename", "readlink", "realpath", "mkdir", "mktemp", "mv", "cp", "rm", "chmod", "ln", "ls", "stat"),
    *("date", "sleep", "env", "curl", "git", "ss", "lsof", "hostname", "touch", "flock", "timeout", "tee", "find"),
)
TEX = ("latexmk", "synctex", "pdfinfo", "pdftoppm", "pdftotext")
HOST = "laptop.tail0000.ts.net"
ADDRESS = re.compile(r"^address +(http://127\.0\.0\.1:(\d+)/)", re.MULTILINE)


@dataclass
class Answer:
    """What one run of `limn doctor` printed, by section."""

    status: int
    text: str
    errors: str

    def section(self, heading: str) -> str:
        """The lines beside one heading, without the indent of the column."""
        lines = self.text.splitlines()
        start = next(number for number, line in enumerate(lines) if line.startswith(heading))
        taken = [lines[start][11:]]
        for line in lines[start + 1 :]:
            if line[:1].strip() or not line:
                break
            taken.append(line[11:])
        return "\n".join(taken)

    def command(self, start: str) -> list[str]:
        """The words of the one printed command that starts so, as a shell reads them."""
        [line] = [line.strip() for line in self.text.splitlines() if line.strip().startswith(start)]
        return shlex.split(line)


@dataclass
class Account:
    """A home folder with a manuscript folder and a PATH of its own, and the servers started in it."""

    home: Path
    paper: Path
    programs: Path
    servers: list[subprocess.Popen[bytes]] = field(default_factory=list)

    def program(self, name: str, script: str = "exit 0") -> None:
        """Put a shell script on this account's PATH."""
        file = self.programs / name
        file.unlink(missing_ok=True)
        file.write_text("#!/bin/sh\n%s\n" % script)
        file.chmod(0o755)

    def tailscale(self, state: str = "Running", login: str = "alice@example.com", serve: str = "{}") -> None:
        """A tailscale that is connected as `login` and leads the tailnet ports of `serve` to this machine."""
        own = {"DNSName": HOST + ".", "UserID": 7}
        status = json.dumps({"BackendState": state, "Self": own, "User": {"7": {"LoginName": login}}})
        self.program(
            "tailscale",
            'case "$*" in "status --json") cat <<"X"\n%s\nX\n;; "serve status --json") cat <<"X"\n%s\nX\n;; esac'
            % (status, serve),
        )

    def environment(self) -> dict[str, str]:
        """The environment of every process here, without the LIMN_* and XDG_* settings of the testing machine."""
        env = {key: value for key, value in os.environ.items() if not key.startswith(("LIMN_", "XDG_"))}
        return env | {
            "PATH": str(self.programs),
            "PYTHONPATH": str(SRC),
            "PYTHONDONTWRITEBYTECODE": "1",
            "HOME": str(self.home),
            "USER": "alice",
        }

    def limn(self, *args: str) -> subprocess.CompletedProcess[str]:
        """Run `limn` to its end."""
        return subprocess.run(
            [sys.executable, "-m", "limn", *args],
            capture_output=True,
            text=True,
            timeout=60,
            env=self.environment(),
            check=False,
        )

    def files(self) -> dict[Path, tuple[int, int]]:
        """Every file and folder of the home, the manuscript among them, with size and time of the last change."""
        return {
            path: (stat.st_size, stat.st_mtime_ns)
            for path in sorted(self.home.rglob("*"))
            if path.name != "server.log" and (stat := path.lstat())
        }

    def doctor(self, path: Path | None = None) -> Answer:
        """Run `limn doctor` on the manuscript folder, or on `path`, and see that it changed nothing. A server that
        runs meanwhile writes by itself, so then the files are not compared."""
        before = self.files()
        ran = self.limn("doctor", str(path or self.paper))
        assert self.servers or self.files() == before
        assert "Traceback" not in ran.stderr
        return Answer(ran.returncode, ran.stdout, ran.stderr)

    def serve(self, words: list[str]) -> str:
        """Run a printed `limn serve` command as it stands, and give the address it prints once it answers."""
        assert words[:2] == ["limn", "serve"]
        log = self.home / "server.log"
        with log.open("wb") as out:
            self.servers.append(
                subprocess.Popen(
                    [sys.executable, "-u", "-m", "limn", *words[1:]], stdout=out, stderr=out, env=self.environment()
                )
            )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and self.servers[-1].poll() is None:
            if (printed := ADDRESS.search(log.read_text())) is not None:
                try:
                    urllib.request.urlopen(printed[1] + "api/meta?light=1", timeout=10).close()
                except OSError:
                    pass
                else:
                    return printed[1]
            time.sleep(0.05)
        pytest.fail(log.read_text())

    def stop(self) -> None:
        """End the servers as Ctrl+C does."""
        for server in self.servers:
            server.send_signal(signal.SIGINT)
            server.wait(20)
        self.servers.clear()

    def instance(self, name: str, port: int, *more: str) -> None:
        """Write the config of an instance that serves notes.md."""
        config = self.home / ".config" / "limn"
        config.mkdir(parents=True, exist_ok=True)
        rows = ['MANUSCRIPT="%s"' % self.paper, 'DOCS="notes=Notes:notes.md"', 'PORT="%d"' % port, *more]
        (config / (name + ".env")).write_text("\n".join(rows) + "\n")


@pytest.fixture
def account(tmp_path) -> Iterator[Account]:
    """An account with a Markdown manuscript, tailscale and a service manager, and no TeX."""
    programs, home = tmp_path / "bin", tmp_path / "home"
    paper = home / "my paper"
    programs.mkdir()
    paper.mkdir(parents=True)
    (paper / "notes.md").write_text("# Notes\n\nOne line.\n")
    for name in SYSTEM:
        if (found := shutil.which(name)) is not None:
            (programs / name).symlink_to(found)
    (programs / "python3").symlink_to(sys.executable)
    made = Account(home, paper, programs)
    made.program("systemctl")
    made.tailscale()
    yield made
    made.stop()


def free_port() -> int:
    """A port of the range Limn uses, which nothing listens on right now."""
    for port in range(18400, 18299, -1):
        try:
            socket.create_server(("127.0.0.1", port)).close()
        except OSError:
            continue
        return port
    pytest.skip("every port from 18300 to 18400 is taken")


def latex(account: Account, text: str = "") -> None:
    """Turn the manuscript into a LaTeX one."""
    (account.paper / "notes.md").unlink()
    (account.paper / "main.tex").write_text("\\documentclass{article}\n\\begin{document}\n%s\n\\end{document}\n" % text)


# ── the printed commands ──


def test_the_printed_command_opens_the_document_and_the_next_look_finds_it(account):
    """The whole round of a person without any setup: ask, run what it says, ask again, and keep the pin."""
    first = account.doctor()
    assert (first.status, first.section("Open now"), first.section("Tools")) == (0, "no", "none needed")
    address = account.serve(first.command("limn serve"))
    again = account.doctor(account.paper / "notes.md")
    assert again.status == 0
    assert again.section("Open now") == "yes, by a `limn serve` started by hand, on this computer only: %s" % address
    assert "Do not start another server" in again.section("Next")
    assert "limn serve --manuscript" not in again.text

    body = json.dumps({"file": "notes.md", "lo": 3, "hi": 3, "note": "Which line?"}).encode()
    headers = {"Content-Type": "application/json"}
    urllib.request.urlopen(urllib.request.Request(address + "api/pin", body, headers), timeout=10).close()
    promised = account.doctor().command("limn add")
    account.stop()
    [kept] = account.home.glob(".local/share/limn/serve/*")
    assert promised[-2:] == ["--state-dir", str(kept)]
    assert account.doctor().command("limn add") == promised


def test_the_printed_add_command_registers_the_document_and_the_next_look_turns_it_on(account):
    """`limn add` takes the line as printed: a folder with a space, the login, and the options of the server."""
    words = account.doctor().command("limn add")
    assert words[2] == "my-paper"
    added = account.limn(*words[1:], "--no-start")
    assert added.returncode == 0, added.stdout + added.stderr
    config = (account.home / ".config" / "limn" / "my-paper.env").read_text()
    assert "--no-build --members-only --allow alice@example.com" in config
    found = account.doctor()
    assert (found.status, found.command("limn start")) == (0, ["limn", "start", "my-paper"])
    assert "limn serve" not in found.text


def test_the_add_command_comes_with_whose_login_it_admits_and_who_makes_the_pdf(account):
    """An agent that cannot tell whose login that is asks the user for it, and `--no-build` alone reads as "no PDF"."""
    rebuild = "Limn makes the PDF at the first start, and the viewer's rebuild button makes a new one after an edit."
    markdown = account.doctor().section("Next")
    assert "The command is complete: alice@example.com is the login this computer has on its tailnet" in markdown
    assert rebuild not in markdown
    latex(account)
    for name in TEX:
        account.program(name)
    assert rebuild in account.doctor().section("Next")


def test_a_name_that_was_used_before_is_not_offered(account):
    """`limn remove` leaves the state folder, whose pins and members would come back under the old name."""
    (account.home / ".local/share/limn/my-paper").mkdir(parents=True)
    account.instance("my-paper-2", 1)
    (account.home / ".config/limn/my-paper-2.env").write_text('PORT="1"\n')
    assert account.doctor().command("limn add")[2] == "my-paper-3"


# ── a document that is open or set up ──


def test_a_running_instance_is_given_with_both_addresses_and_its_token_file(account):
    """An agent needs the address for the person, the local one and the token file, and no new server."""
    port = free_port()
    account.instance("paper", port, 'TS_PORT="18211"')
    web = {HOST + ":18211": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:%d" % port}}}}
    account.tailscale(serve=json.dumps({"Web": web}))
    account.serve(
        ["limn", "serve", *shlex.split("--manuscript '%s'" % account.paper), "--port", str(port)]
        + ["--doc", "notes=Notes:notes.md", "--auth", "local"]
    )
    found = account.doctor()
    assert found.status == 0
    assert "yes, by the instance `paper`" in found.section("Open now")
    assert "on this computer   http://127.0.0.1:%d/" % port in found.section("Open now")
    assert "on other devices   https://%s:18211/" % HOST in found.section("Open now")
    assert "limn token create paper --save" in found.section("Agents")
    assert "limn serve" not in found.text
    assert "limn add" not in found.text

    (account.home / ".config/limn/paper.token").write_text("limn_" + "a" * 43)
    account.tailscale()
    found = account.doctor()
    assert "not now: tailscale does not lead to it. `limn start paper` sets" in found.section("Open now")
    assert str(account.home / ".config/limn/paper.token") in found.section("Agents")
    assert "aaaa" not in found.text


def claim(account: Account, address: str) -> None:
    """Commit, as far as Limn looks, the document to one address."""
    subprocess.run(["git", "init", "-q", str(account.paper)], check=True)
    (account.paper / ".limn").mkdir()
    entry = {"url": address, "label": "paper", "documents": ["notes.md"]}
    (account.paper / ".limn" / "claims.json").write_text(json.dumps({"format": "limn-claims/1", "instances": [entry]}))


def test_a_document_that_another_address_serves_is_not_opened_here(account):
    """The repository's claims file names the one place that keeps the pins of this document."""
    claim(account, "https://other.tail0000.ts.net:18011/")
    account.instance("old", 1, 'TS_PORT="18211"')  # `limn start` would refuse it
    found = account.doctor()
    assert found.status == 0
    assert "Open https://other.tail0000.ts.net:18011" in found.section("Next")
    assert "limn serve" not in found.section("Next")
    assert "limn start" not in found.section("Next")


@pytest.mark.parametrize("state", ["Running", "Stopped"])
def test_the_claim_of_an_instance_here_does_not_send_the_person_away(account, state):
    """Also while tailscale is down and this machine does not know its own name."""
    claim(account, "https://%s:18211/" % HOST)
    account.instance("paper", 1, 'TS_PORT="18211"')
    account.tailscale(state)
    assert account.doctor().command("limn start") == ["limn", "start", "paper"]


@contextmanager
def another_server(port: int) -> Iterator[list[dict[str, str]]]:
    """A server of this account on `port` that wants a login; the headers it was sent."""
    asked: list[dict[str, str]] = []

    class Closed(http.server.BaseHTTPRequestHandler):
        """Refuses every request."""

        def do_GET(self) -> None:
            """Note the headers and refuse."""
            asked.append({name.lower(): value for name, value in self.headers.items()})
            self.send_error(401)

        def log_message(self, format: str, *args: object) -> None:
            """Print nothing."""

    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Closed)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield asked
    finally:
        server.shutdown()
        server.server_close()


def test_no_token_goes_to_a_server_that_asks_for_one(account):
    """The look at a port tells an unknown server nothing about this account."""
    port = free_port()
    (account.home / ".config/limn").mkdir(parents=True)
    (account.home / ".config/limn/paper.token").write_text("limn_" + "a" * 43)
    with another_server(port) as asked:
        found = account.doctor()
    assert found.section("Open now") == "no"
    assert asked
    assert not [headers for headers in asked if "authorization" in headers or "limn_" in str(headers)]


# ── the tools ──


def test_docker_stands_in_for_a_missing_tex(account):
    """Without TeX: nobody to ask, a daemon without the image, and one that has it."""
    latex(account)
    nothing = account.doctor()
    assert nothing.status == 1
    assert nothing.section("Tools") == "missing: latexmk, synctex, pdfinfo, pdftoppm, pdftotext"
    assert "start Docker" in nothing.section("Next")
    assert "limn serve" not in nothing.text

    account.program("docker", '[ "$1" = version ]')
    to_make = account.doctor()
    assert to_make.status == 0
    assert "minutes and about 1.3 GB" in to_make.section("Tools")
    assert "Run that once first" in to_make.section("Next")

    account.program("docker", "echo sha256:1")
    made = account.doctor()
    assert "Nothing to install" in made.section("Tools")
    assert "Run that once first" not in made.text


def test_docker_is_not_asked_where_tex_is_installed(account):
    """A Docker that is slow to answer costs the ordinary machine nothing."""
    latex(account)
    for name in TEX:
        account.program(name)
    account.program("docker", "touch '%s'" % (account.programs / "asked"))
    assert account.doctor().section("Tools") == "ready: latexmk, synctex, pdfinfo, pdftoppm, pdftotext"
    assert not (account.programs / "asked").exists()


# ── other devices ──


def test_a_machine_without_a_service_manager_gets_two_commands_that_belong_together(account):
    """macOS: the port of the server is the one that tailscale leads to."""
    account.program("systemctl", "exit 1")
    found = account.doctor()
    assert "limn add" not in found.text
    [_, phone] = [line.strip() for line in found.text.splitlines() if line.strip().startswith("limn serve")]
    assert phone.endswith("--port 18300 --allow alice@example.com")
    assert found.command("tailscale serve --bg") == [
        *("tailscale", "serve", "--bg", "--https=18200", "http://127.0.0.1:18300")
    ]


@pytest.mark.parametrize(
    ("state", "words"),
    [(None, "tailscale is not installed"), ("NeedsLogin", "tailscale is installed but not connected")],
)
def test_a_machine_that_no_phone_reaches_says_why(account, state, words):
    """The document still opens on this computer."""
    if state is None:
        (account.programs / "tailscale").unlink()
    else:
        account.tailscale(state)
    found = account.doctor()
    assert (found.status, len(found.command("limn serve"))) == (0, 8)
    assert words in found.section("Next")
    assert "limn add" not in found.text


# ── what a person has to choose or do ──


def test_several_documents_are_a_question_and_each_answer_is_a_command(account):
    """Nothing in the folder says which one is meant, so the agent asks."""
    for name in ("first", "second"):
        (account.paper / name).mkdir()
        (account.paper / name / "paper.tex").write_text("\\documentclass{article}")
    (account.paper / "notes.md").unlink()
    found = account.doctor()
    assert found.status == 1
    assert "Ask which one is meant" in found.section("Next")
    printed = [shlex.split(line)[2] for line in found.section("Next").splitlines() if "limn doctor" in line]
    assert printed == [str(account.paper / name / "paper.tex") for name in ("first", "second")]


def test_wrong_usage_and_an_absent_path_end_with_their_reason(account):
    """2 for wrong usage and 1 for a path that is not there, each on stderr without a traceback."""
    usage = account.limn("doctor", "a", "b")
    assert (usage.returncode, usage.stdout) == (2, "")
    absent = account.limn("doctor", str(account.home / "nowhere"))
    assert (absent.returncode, absent.stdout) == (1, "")
    assert absent.stderr == "limn: no such folder or file: %s\n" % (account.home / "nowhere")
