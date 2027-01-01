"""`limn doctor` as a person runs it: the commands it prints are run, against real servers and an own home folder.

`tailscale`, `systemctl`, `docker` and the TeX tools are small scripts here, and PATH holds nothing else of the testing
machine but the programs in SYSTEM. Every run of the command is checked to leave the home and the manuscript as they were.
"""

import http.server
import inspect
import json
import os
import random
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
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from limn.administration import doctor_service
from limn.runtime import startup

from helpers_docker import refusing_docker

ROOT = Path(__file__).resolve().parents[4]
SRC = ROOT / "src"
SYSTEM = (
    *("bash", "sh", "awk", "sed", "grep", "cat", "cut", "tr", "head", "tail", "sort", "uniq", "wc", "id", "uname"),
    *("dirname", "basename", "readlink", "realpath", "mkdir", "mktemp", "mv", "cp", "rm", "chmod", "ln", "ls", "stat"),
    *("date", "sleep", "env", "curl", "git", "ss", "lsof", "hostname", "touch", "flock", "timeout", "tee", "find"),
    "sync",
)
TEX = ("latexmk", "synctex", "pdfinfo", "pdftoppm", "pdftotext")
HOST = "laptop.tail0000.ts.net"
# `limn` with a few ports of its own in place of 18300 to 18399, where `limn serve` chooses and `limn doctor` looks. Another
# test run on this machine would take a port there that doctor has just named, and its doctor would ask the servers here.
OWN_PORTS = """
import sys
from limn.administration import doctor_service
from limn.cli import main
from limn.runtime import startup
first, last = int(sys.argv.pop(1)), int(sys.argv.pop(1))
doctor_service.SERVE_PORTS = range(first, last + 1)
startup.free_port.__defaults__ = (first, last + 1)
sys.exit(main())
"""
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
    settings: dict[str, str] = field(default_factory=dict)
    first_port: int = field(default_factory=lambda: free_port(in_a_row=20))  # the first of those its limn knows

    def program(self, name: str, script: str = "exit 0") -> None:
        """Put a shell script on this account's PATH."""
        file = self.programs / name
        file.unlink(missing_ok=True)
        file.write_text("#!/bin/sh\n%s\n" % script)
        file.chmod(0o755)

    def tailscale(self, state: str = "Running", login: str | None = "alice@example.com", serve: str = "{}") -> None:
        """A tailscale that is connected as `login`, or tagged, and leads the tailnet ports of `serve` here."""
        own = {"DNSName": HOST + ".", "UserID": 7} | ({} if login else {"Tags": ["tag:server"]})
        user = {"LoginName": login or "tagged-devices"}
        status = json.dumps({"BackendState": state, "Self": own, "User": {"7": user}})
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
            **self.settings,
        }

    def words(self, *args: str) -> list[str]:
        """The command line of `limn` with this account's ports."""
        return [sys.executable, "-u", "-c", OWN_PORTS, str(self.first_port), str(self.first_port + 19), *args]

    def limn(self, *args: str) -> subprocess.CompletedProcess[str]:
        """Run `limn` to its end."""
        return subprocess.run(
            self.words(*args),
            capture_output=True,
            text=True,
            timeout=60,
            env=self.environment(),
            check=False,
        )

    def pin(self, address: str, file: str, note: str = "Which line?") -> None:
        """Leave a pin on line 3 of a document, as the viewer does."""
        body = json.dumps({"file": file, "lo": 3, "hi": 3, "note": note}).encode()
        asked = urllib.request.Request(address + "api/pin", body, {"Content-Type": "application/json"})
        urllib.request.urlopen(asked, timeout=10).close()

    def files(self) -> dict[Path, tuple[int, int]]:
        """Every file and folder of the home, the manuscript among them, with size and time of the last change."""
        return {
            path: (stat.st_size, stat.st_mtime_ns)
            for path in sorted(self.home.rglob("*"))
            if path.name != "server.log" and (stat := path.lstat())
        }

    def doctor(self, path: Path | None = None) -> Answer:
        """Run `limn doctor` on the manuscript folder, or on `path`, and see that it changed nothing. A server that
        runs meanwhile writes by itself, and its files come and go, so then they are neither read nor compared."""
        before = None if self.servers else self.files()
        ran = self.limn("doctor", str(path or self.paper))
        assert before is None or self.files() == before
        assert "Traceback" not in ran.stderr
        return Answer(ran.returncode, ran.stdout, ran.stderr)

    def serve(self, words: list[str]) -> str:
        """Run a printed `limn serve` command as it stands, and give the address it prints once it answers."""
        assert words[:2] == ["limn", "serve"]
        log = self.home / "server.log"
        with log.open("wb") as out:
            self.servers.append(
                subprocess.Popen(self.words(*words[1:]), stdout=out, stderr=out, env=self.environment())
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


def test_doctor_looks_where_serve_chooses():
    """The other tests here give both the same few ports, so they would not see the two part."""
    chosen = inspect.signature(startup.free_port).parameters
    assert range(chosen["start"].default, chosen["end"].default) == doctor_service.SERVE_PORTS


def free_port(in_a_row: int = 1) -> int:
    """The first of `in_a_row` ports that nothing listens on right now. They are below those that a system gives by
    itself (from 32768 on Linux, from 49152 on macOS): out of these, any connection of this computer could take the port
    that doctor has just named before the test starts its server there."""
    while True:
        first = random.randrange(20000, 32000)
        with suppress(OSError):
            for port in range(first, first + in_a_row):
                socket.create_server(("127.0.0.1", port)).close()
            return first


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
    assert again.section("Open now").splitlines() == [
        *("yes, by a `limn serve` started by hand", "  on this computer   %s" % address, "  on other devices   no")
    ]
    assert "Do not start another server" in again.section("Next")
    assert "limn serve --manuscript" not in again.text

    account.pin(address, "notes.md")
    promised = account.doctor().command("limn add")
    account.stop()
    [kept] = account.home.glob(".local/share/limn/serve/*")
    assert promised[promised.index("--state-dir") + 1] == str(kept)
    later = account.doctor().command("limn add")
    assert later[later.index("--state-dir") + 1] == str(kept)
    added = account.limn(*promised[1:], "--no-start")
    assert added.returncode == 0, added.stdout + added.stderr


def test_two_documents_of_one_folder_keep_their_pins_apart(account):
    """`limn serve` names the state folder after the manuscript folder, so the second document would show the pins of
    the first as its own, or not start while the first is open."""
    (account.paper / "other.md").write_text("# Other\n\nOne line.\n")
    notes, other = account.paper / "notes.md", account.paper / "other.md"
    first = account.serve(account.doctor(notes).command("limn serve"))
    account.pin(first, "notes.md")
    beside = account.doctor(other)
    assert "Its pins go to a folder of their own" in beside.section("Next")
    second = account.serve(beside.command("limn serve"))
    account.pin(second, "other.md")
    account.stop()

    serve, add = (account.doctor(other).command(start) for start in ("limn serve", "limn add"))
    assert serve == beside.command("limn serve")
    assert add[add.index("--state-dir") + 1] == serve[serve.index("--state-dir") + 1]
    assert "--state-dir" not in account.doctor(notes).command("limn serve")
    with urllib.request.urlopen(account.serve(serve) + "pins.md", timeout=10) as answer:
        text = answer.read().decode()
    assert "other.md" in text
    assert "notes.md" not in text


def test_a_server_with_documents_of_its_own_is_registered_with_the_same_ones(account):
    """Pins belong to the key of a document: under another key they would be those of a document that is gone."""
    (account.paper / "sub").mkdir()
    (account.paper / "sub" / "paper.tex").write_text("\\documentclass{article} \\input{../macros}")
    for name in TEX:
        account.program(name)
    options = ["--doc", "ms=The notes:notes.md", "--doc", "tex=Paper:.::sub/paper.tex"]
    folder = account.home / "pins of the notes"
    account.serve(
        ["limn", "serve", "--manuscript", str(account.paper), *options, "--state-dir", str(folder)]
        + ["--auth", "local", "--no-build"]
    )
    add = account.doctor(account.paper / "notes.md").command("limn add")
    assert add[3:11] == ["--manuscript", str(account.paper), *options, "--state-dir", str(folder)]


def test_the_people_kept_with_the_pins_are_named(account):
    """A pin records its author, and `--members-only` lets in everyone who is recorded."""
    account.pin(account.serve(account.doctor().command("limn serve")), "notes.md")
    account.stop()
    [kept] = account.home.glob(".local/share/limn/serve/*")
    people = [{"login": login, "name": login, "role": "editor"} for login in ("bob@example.com", "alice")]
    (kept / "people.json").write_text(json.dumps({"version": 1, "people": people}))
    text = account.doctor().section("Next")
    assert "People recorded in the folder of its pins can open it too: bob@example.com\n" in text
    assert "limn member remove my-paper <login>" in text

    (kept / "access.json").write_text(json.dumps({"version": 1, "managed": True}))
    text = account.doctor().section("Next")
    assert "The member list in the folder of its pins decides who opens it: bob@example.com." in text
    assert "limn member add my-paper alice@example.com --role owner" in text
    assert "The command is complete" not in text
    account.program("systemctl", "exit 1")
    text = account.doctor().section("Next")
    assert "The member list in the folder of its pins decides who opens it: bob@example.com." in text
    assert "and no other" not in text
    (kept / "pins.jsonl").unlink()  # `limn serve` takes the folder all the same, and `limn add` a new one
    assert "The member list in the folder of its pins decides" in account.doctor().section("Next")
    account.program("systemctl")
    assert "The command is complete" in account.doctor().section("Next")


def test_an_access_file_that_cannot_be_read_lets_nobody_in(account):
    """A server refuses everybody then, so no command for other devices would help."""
    account.pin(account.serve(account.doctor().command("limn serve")), "notes.md")
    account.stop()
    [kept] = account.home.glob(".local/share/limn/serve/*")
    (kept / "access.json").write_text("{")
    found = account.doctor()
    assert "%s, which says who may open it" % (kept / "access.json") in found.section("Next")
    assert "limn add" not in found.text
    assert found.command("limn serve")[-2:] == ["--auth", "local"]


def test_pins_left_under_another_key_come_back_with_it(account):
    """The document was served together with another one, under a key of its own."""
    (account.paper / "answer.md").write_text("# Answer\n\nOne line.\n")
    options = ["--doc", "ms=The notes:notes.md", "--doc", "answer=Answer:answer.md"]
    first = account.serve(["limn", "serve", "--manuscript", str(account.paper), *options, "--auth", "local"])
    account.pin(first, "notes.md", "Is this so?")
    account.pin(first, "answer.md")
    account.stop()
    found = account.doctor(account.paper / "notes.md")
    assert "Its folder keeps pins of other documents too, under `answer`." in found.section("Next")
    with urllib.request.urlopen(account.serve(found.command("limn serve")) + "pins.md", timeout=10) as answer:
        assert "Is this so?" in answer.read().decode()


def test_a_translation_stays_paired_with_its_original(account):
    """The pair is an option of the server, and `limn add` takes none for it."""
    for name in ("en", "ko"):
        (account.paper / (name + ".tex")).write_text("\\documentclass{article} %s" % name)
    for name in TEX:
        account.program(name)
    options = ["--doc", "en=Paper:.::en.tex", "--doc", "ko=Translation:.::ko.tex"]
    started = ["limn", "serve", "--manuscript", str(account.paper), *options, "--pair", "en=ko", "--no-build"]
    account.serve([*started, "--auth", "local"])
    found = account.doctor(account.paper / "ko.tex")
    assert found.command("limn doc pair") == ["limn", "doc", "pair", "my-paper", "en", "ko", "--restart"]
    account.program("systemctl", "exit 1")
    [phone] = [
        shlex.split(line) for line in account.doctor(account.paper / "ko.tex").text.splitlines() if "--allow" in line
    ]
    assert phone[phone.index("--pair") + 1] == "en=ko"
    account.program("systemctl")
    account.stop()
    for words in (found.command("limn add") + ["--no-start"], found.command("limn doc pair")[:-1]):
        ran = account.limn(*words[1:])
        assert ran.returncode == 0, ran.stdout + ran.stderr
    assert "en=ko" in (account.home / ".config" / "limn" / "my-paper.env").read_text()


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


@pytest.mark.parametrize("folder", ["O'Brien paper", "paper $5", "a;b"])
def test_a_folder_that_limn_add_cannot_store_is_opened_here_and_the_reason_said(account, folder):
    """The config file of an instance holds no quote and no `$`; `limn serve` has no such limit."""
    account.paper = account.paper.rename(account.home / folder)
    found = account.doctor()
    assert found.status == 0
    assert "limn add " not in found.text.replace("`limn add` takes", "")
    assert "not yet, because `limn add` takes no path that holds" in found.section("Next")
    account.serve(found.command("limn serve"))


def test_a_folder_with_a_long_name_gets_a_short_instance_name(account):
    """Without a repository the instance's name is its label too, which has a limit."""
    account.paper = account.paper.rename(account.home / ("a long name of a folder " * 4).strip())
    words = account.doctor().command("limn add")
    added = account.limn(*words[1:], "--no-start")
    assert added.returncode == 0, added.stdout + added.stderr


@pytest.mark.parametrize("name", ["a::b.md", "a\nb.md", "a\u2028b.md", os.fsdecode(b"r\xe9sum\xe9.md")])
def test_a_name_that_no_server_takes_is_to_be_changed_first(account, name):
    """No command is better than one that fails."""
    try:
        (account.paper / "notes.md").rename(account.paper / name)
    except OSError:
        pytest.skip("this disk takes no such name")
    found = account.doctor()
    assert (found.status, "Rename it" in found.section("Next")) == (1, True)
    assert "limn serve" not in found.text


def test_a_main_in_the_home_folder_is_to_be_moved_first(account):
    """Limn copies the folder of a main for each build, and here that is everything the person has."""
    (account.home / "main.tex").write_text("\\documentclass{article}")
    for name in TEX:
        account.program(name)
    found = account.doctor(account.home / "main.tex")
    assert (found.status, "home folder itself" in found.section("Next")) == (1, True)
    assert "limn serve" not in found.text


def test_a_name_that_was_used_before_is_not_offered(account):
    """`limn remove` leaves the state folder, whose pins and members would come back under the old name."""
    (account.home / ".local/share/limn/my-paper").mkdir(parents=True)
    account.instance("my-paper-2", 1)
    (account.home / ".config/limn/my-paper-2.env").write_text('PORT="1"\n')
    assert account.doctor().command("limn add")[2] == "my-paper-3"
    account.settings["LIMN_SOURCE_DIR"] = str(account.home / "dotfiles")
    (account.home / "dotfiles").mkdir()
    (account.home / "dotfiles" / "my-paper-3.env").write_text('PORT="1"\n')
    assert account.doctor().command("limn add")[2] == "my-paper-4"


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
    assert "not now: tailscale does not lead to https://%s:18211/" % HOST in found.section("Open now")
    assert "`limn start paper` leads" in found.section("Next")
    assert str(account.home / ".config/limn/paper.token") in found.section("Agents")
    assert "aaaa" not in found.text


def test_another_server_on_the_port_of_an_instance_is_not_taken_for_it(account):
    """The instance is off, and a server started by hand took its port meanwhile."""
    (account.paper / "other.md").write_text("# Other\n")
    port = free_port()
    account.instance("paper", port, 'TS_PORT="18211"')
    options = ["--manuscript", str(account.paper), "--doc", "main=Other:other.md", "--port", str(port)]
    account.serve(["limn", "serve", *options, "--auth", "local"])
    assert account.doctor(account.paper / "notes.md").command("limn start") == ["limn", "start", "paper"]
    other = account.doctor(account.paper / "other.md").section("Open now")
    assert other.splitlines()[:2] == [
        *("yes, by a `limn serve` started by hand", "  on this computer   http://127.0.0.1:%d/" % port)
    ]


def test_an_instance_behind_another_proxy_is_given_with_its_public_address(account):
    """tailscale has nothing to do with it, and "no" would send the person looking for a way it has."""
    port = free_port()
    account.instance("paper", port, 'TS_PORT="18211"', 'AUTH="trusted-proxy"', 'PUBLIC_HOSTS="paper.example.org,b.org"')
    options = ["--manuscript", str(account.paper), "--doc", "notes=Notes:notes.md", "--port", str(port)]
    account.serve(["limn", "serve", *options, "--auth", "local"])
    assert "  on other devices   https://paper.example.org/" in account.doctor().section("Open now")


def test_a_document_opened_through_a_link_is_found(account):
    """README.md is often a link, and a server tells the path of the file behind it."""
    (account.paper / "src").mkdir()
    (account.paper / "notes.md").rename(account.paper / "src" / "real.md")
    (account.paper / "notes.md").symlink_to("src/real.md")
    options = ["--manuscript", str(account.paper), "--doc", "main=Notes:notes.md", "--auth", "local"]
    account.serve(["limn", "serve", *options])
    assert account.doctor().section("Open now").startswith("yes")


def test_a_main_file_that_is_a_link_is_known_by_the_file_behind_it(tmp_path):
    """A server started with --main tells the name of the link instead (serve_documents.pick_documents)."""
    (tmp_path / "paper-v2.tex").write_text("\\documentclass{article}")
    (tmp_path / "main.tex").symlink_to("paper-v2.tex")
    answers = {
        "/pins.md": "원고: `%s`\n" % tmp_path,
        "/api/docs": json.dumps({"docs": [{"key": "main", "name": "Paper", "path": "main.tex", "kind": "tex"}]}),
        "/api/meta?light=1": "{}",
    }

    class Recorded(http.server.BaseHTTPRequestHandler):
        """Gives the answers of such a server."""

        def do_GET(self) -> None:
            """Send the recorded answer for the path."""
            body = answers[self.path].encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            """Print nothing."""

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Recorded) as server:
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        found = doctor_service.answering(server.server_address[1])
        server.shutdown()
    assert found is not None
    assert found.documents == {(tmp_path / "paper-v2.tex").resolve()}


def test_a_server_of_another_account_is_neither_given_nor_asked(account):
    """What listens on a port of another account may say anything about this account's documents."""
    port = account.first_port
    table = account.home / "net"
    table.mkdir()
    row = "0: 0100007F:%04X 00000000:0000 0A 00000000:00000000 00:00000000 00000000 %d 0 1" % (port, os.getuid() + 1)
    (table / "tcp").write_text("header\n%s\n" % row)
    with another_server(port) as asked:
        assert account.doctor().status == 0
        assert asked
        asked.clear()
        account.settings["LIMN_PROC_NET"] = str(table)
        assert account.doctor().status == 0
        assert not asked


def claim(account: Account, address: str) -> None:
    """Commit, as far as Limn looks, the document to one address."""
    subprocess.run(["git", "init", "-q", str(account.paper)], check=True)
    (account.paper / ".limn").mkdir()
    entry = {"url": address, "label": "paper", "documents": ["notes.md"]}
    (account.paper / ".limn" / "claims.json").write_text(json.dumps({"format": "limn-claims/1", "instances": [entry]}))


def test_a_document_that_another_address_serves_is_not_opened_here(account):
    """The repository's claims file names the one place that keeps the pins of this document. The same port on another
    machine is another place."""
    claim(account, "https://other.tail0000.ts.net:18211/")
    account.instance("old", 1, 'TS_PORT="18211"')  # `limn start` would refuse it
    found = account.doctor()
    assert found.status == 0
    assert "Open https://other.tail0000.ts.net:18211" in found.section("Next")
    assert "limn serve" not in found.section("Next")
    assert "limn start" not in found.section("Next")


def home(account: Account, state: str, **more: str) -> None:
    """Write the config of a home whose one paper is notes.md."""
    data, rows = account.home / "papers", {"KIND": "home", "PORT": "18108", "TS_PORT": "18008", **more}
    config = account.home / ".config" / "limn"
    for folder in (data, config):
        folder.mkdir(parents=True, exist_ok=True)
    (config / "lab.env").write_text("".join('%s="%s"\n' % row for row in {**rows, "STATE_DIR": str(data)}.items()))
    source = {"kind": "folder", "folder": str(account.paper), "pulled": False}
    paper = {"id": "pump", "state": state, "source": source, "main": "notes.md", "build_root": "."}
    (data / "papers.json").write_text(json.dumps({"schema": "limn-papers/1", "papers": [paper]}))


@pytest.mark.parametrize(
    ("more", "address"),
    [
        ({}, "https://%s:18008/p/pump/" % HOST),
        ({"AUTH": "local"}, "http://127.0.0.1:18108/p/pump/"),
        (
            {"AUTH": "trusted-proxy", "PUBLIC_HOSTS": "limn.example.org,other.example.org"},
            "https://limn.example.org/p/pump/",
        ),
        ({"ADDRESS": "https://papers.example.org"}, "https://papers.example.org/p/pump/"),
    ],
)
def test_a_paper_of_a_home_is_opened_there(account, more, address):
    """The instance it was before is still set up, and turning it on would split the pins."""
    account.instance("old", 1)
    home(account, "ready", **more)
    found = account.doctor()
    assert found.status == 0
    assert "the home `lab`" in found.section("Open now") and "`old`" not in found.text
    assert "Open " + address in found.section("Next").splitlines()[0]


def test_a_paper_that_left_its_home_is_not_sent_back_there(account):
    """Its instance is what opens it again."""
    account.instance("old", 1)
    home(account, "removed")
    assert "limn start old" in account.doctor().section("Next")


def test_another_manuscript_of_a_paper_s_folder_is_not_taken_for_it(account):
    """The home serves one file of the folder."""
    home(account, "ready")
    (account.paper / "other.md").write_text("# Other\n")
    assert "limn serve" in account.doctor(account.paper / "other.md").section("Next")


def test_a_claims_file_that_cannot_be_read_is_to_be_corrected_first(account):
    """`limn add` refuses until then, and a server started anyway may be the second one of this document."""
    claim(account, "https://other.tail0000.ts.net:18211/")
    (account.paper / ".limn" / "claims.json").write_text("{")
    found = account.doctor()
    assert found.status == 1
    assert "claims.json cannot be used" in found.section("Next")
    assert "limn serve" not in found.text


def test_a_claim_that_leads_to_an_instance_of_another_document_is_still_a_claim(account):
    """`limn add` and `limn serve` refuse what is claimed for an address that is not theirs."""
    claim(account, "https://%s:18211/" % HOST)
    account.instance("paper", 1, 'TS_PORT="18211"')
    (account.paper / "other.md").write_text("# Other\n")
    config = account.home / ".config" / "limn" / "paper.env"
    config.write_text(config.read_text().replace("notes.md", "other.md"))
    assert "Open https://%s:18211" % HOST in account.doctor(account.paper / "notes.md").section("Next")


@pytest.mark.parametrize("state", ["Running", "Stopped"])
def test_the_claim_of_an_instance_here_does_not_send_the_person_away(account, state):
    """Also while tailscale is down and this machine does not know its own name."""
    claim(account, "https://%s:18211/" % HOST)
    account.instance("paper", 1, 'TS_PORT="18211"')
    account.tailscale(state)
    assert account.doctor().command("limn start") == ["limn", "start", "paper"]


def test_the_claim_of_an_instance_behind_another_proxy_does_not_send_the_person_away(account):
    """Its address is a public host of its config, which tailscale knows nothing of."""
    claim(account, "https://b.example.org:8443/")
    hosts = 'PUBLIC_HOSTS="paper.example.org,b.example.org:8443"'
    account.instance("paper", 1, 'TS_PORT="18211"', 'AUTH="trusted-proxy"', hosts)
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
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    try:
        yield asked
    finally:
        server.shutdown()
        server.server_close()


def test_no_token_goes_to_a_server_that_asks_for_one(account):
    """The look at a port tells an unknown server nothing about this account."""
    port = account.first_port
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
    assert "minutes and about 1.4 GB" in to_make.section("Tools")
    assert "Run that once first" in to_make.section("Next")

    account.program("docker", "echo sha256:1")
    made = account.doctor()
    assert "Nothing to install" in made.section("Tools")
    assert "Run that once first" not in made.text


def test_an_account_that_may_not_use_docker_is_told_so(account):
    """Docker runs, so "start Docker" would send the person in circles."""
    latex(account)
    refusing_docker(account.programs)
    found = account.doctor()
    assert found.status == 1
    assert "this account may not use it" in found.section("Tools")
    assert "https://docs.docker.com/engine/install/linux-postinstall/" in found.section("Next")
    assert "start Docker" not in found.text and "limn serve" not in found.text


def test_an_account_that_may_not_use_docker_is_told_so_beside_a_program_to_install(account):
    """A Typst document needs limn-typst, which no container stands in for, and Poppler, which one does. The person
    hears of both, and not that Docker, which runs, has to be started."""
    (account.paper / "main.typ").write_text("= Title\n")
    refusing_docker(account.programs)
    found = account.doctor(account.paper / "main.typ")
    assert found.status == 1
    assert "this account may not use it" in found.section("Tools")
    assert "limn-typst" in found.section("Next")
    assert "https://docs.docker.com/engine/install/linux-postinstall/" in found.section("Next")
    assert "start Docker" not in found.text


def test_docker_is_not_asked_where_tex_is_installed(account):
    """A Docker that is slow to answer costs the ordinary machine nothing."""
    latex(account)
    for name in TEX:
        account.program(name)
    account.program("docker", "touch '%s'" % (account.programs / "asked"))
    assert account.doctor().section("Tools") == "ready: latexmk, synctex, pdfinfo, pdftoppm, pdftotext"
    assert not (account.programs / "asked").exists()


def test_docker_is_not_asked_for_a_document_without_tex(account):
    """A Docker that hangs would hold up the answer about a Markdown file."""
    account.program("docker", "touch '%s'" % (account.programs / "asked"))
    assert account.doctor().section("Tools") == "none needed"
    assert not (account.programs / "asked").exists()


def test_docker_is_not_recommended_where_only_a_part_of_tex_is_missing(account):
    """The container is for a machine without latexmk."""
    latex(account)
    for name in TEX:
        if name != "synctex":
            account.program(name)
    found = account.doctor()
    assert (found.status, found.section("Tools")) == (1, "missing: synctex")
    assert "Docker" not in found.section("Next")
    assert "latexmk texlive-latex-extra" in found.section("Next")


@pytest.mark.parametrize(
    ("name", "tools", "missing"),
    [
        ("plan.hwp", ("rhwp", "pdfunite"), "rhwp, pdfunite"),
        ("plan.docx", ("libreoffice", "pdftohtml"), "soffice, pdftohtml"),
    ],
)
def test_docker_stands_in_for_the_tools_of_a_hangul_or_word_document(account, name, tools, missing):
    """Nobody to ask, a daemon without the image, one that has it, and a machine that needs none of them."""
    (account.paper / "notes.md").unlink()
    (account.paper / name).write_bytes(b"not read here")
    nothing = account.doctor()
    assert (nothing.status, nothing.section("Tools").startswith("missing: " + missing)) == (1, True)
    assert "Docker" in nothing.section("Next")
    assert "latexmk" not in nothing.text
    assert "limn serve" not in nothing.text

    account.program("docker", '[ "$1" = version ]')
    to_make = account.doctor()
    assert (to_make.status, "paragraph numbers" in to_make.section("Document")) == (0, True)
    assert "minutes and about 0.7 GB" in to_make.section("Tools")
    assert "TeX" not in to_make.text
    # A service would show nobody why its start takes minutes, so it makes no image: a command of its own does.
    assert to_make.command("limn para") == ["limn", "para", "setup"]
    assert "main=%s:%s" % (name, name) in to_make.command("limn add")

    # The TeX image alone draws no such document.
    account.program("docker", 'case "$*" in version*|*limn-office:*) echo sha256:1 ;; *) exit 1 ;; esac')
    made = account.doctor()
    assert "Nothing to install" in made.section("Tools")
    assert "limn para" not in made.text

    account.program("docker", "touch '%s'" % (account.programs / "asked"))
    for tool in (*tools, "sha256sum", "pdfinfo", "pdftoppm", "pdftotext"):
        account.program(tool)
    assert account.doctor().section("Tools").startswith("ready: %s, %s" % tools)
    assert not (account.programs / "asked").exists()


def test_docker_stands_in_for_poppler_where_a_pdf_stands_alone(account):
    """A PDF needs Poppler alone. Docker is enough for it as for a paper, and either image of Limn has Poppler."""
    (account.paper / "notes.md").unlink()
    (account.paper / "review.pdf").write_bytes(b"%PDF-1.7")
    nothing = account.doctor()
    assert (nothing.status, nothing.section("Tools")) == (1, "missing: pdfinfo, pdftoppm, pdftotext")
    assert "start Docker" in nothing.section("Next") and "poppler-utils" in nothing.section("Next")

    account.program("docker", '[ "$1" = version ]')
    to_make = account.doctor()
    assert to_make.status == 0
    assert "minutes and about 0.7 GB" in to_make.section("Tools")
    assert "TeX" not in to_make.text
    assert to_make.command("limn para") == ["limn", "para", "setup"]

    for image in ("limn-office:", "limn-tex:"):
        account.program("docker", 'case "$*" in version*|*%s*) echo sha256:1 ;; *) exit 1 ;; esac' % image)
        made = account.doctor()
        assert "Nothing to install" in made.section("Tools")
        assert "limn para" not in made.text


def test_an_old_word_file_is_to_be_saved_as_docx(account):
    """Limn opens a .docx, whose pins lead to the text; a PDF would give that up."""
    (account.paper / "notes.md").unlink()
    (account.paper / "plan.doc").write_bytes(b"old")
    for path in (account.paper, account.paper / "plan.doc"):
        found = account.doctor(path)
        assert (found.status, "plan.doc" in found.text, ".docx" in found.section("Next")) == (1, True, True)


def test_a_program_that_does_not_answer_is_given_up_on(monkeypatch):
    """A tailscale without its daemon, or a git that asks for a password."""
    monkeypatch.setattr(doctor_service, "ASK_S", 0.2)
    began = time.monotonic()
    assert doctor_service.said("sleep", "30") is None
    assert time.monotonic() - began < 10


# ── other devices ──


def test_a_machine_without_a_service_manager_gets_two_commands_that_belong_together(account):
    """macOS: the port of the server is the one that tailscale leads to. Both ports are free ones, or the second command
    would publish another document, and the next look finds the server with its address."""
    account.program("systemctl", "exit 1")
    used = {"TCP": {"18200": {"TCPForward": "127.0.0.1:22"}, "18201": {"HTTPS": True}}}
    account.tailscale(serve=json.dumps(used | {"Web": {HOST + ":18201": {"Handlers": {"/docs": {"Path": "/srv"}}}}}))
    (account.paper / "other.md").write_text("# Other\n")
    alone = [
        shlex.split(line) for line in account.doctor(account.paper / "other.md").text.splitlines() if "--auth" in line
    ]
    first = account.serve(alone[0])

    found = account.doctor(account.paper / "notes.md")
    assert "limn add" not in found.text
    [phone] = [shlex.split(line) for line in found.text.splitlines() if "--allow" in line]
    port = phone[phone.index("--port") + 1]
    with another_server(int(port)):
        [later] = [line for line in account.doctor(account.paper / "notes.md").text.splitlines() if "--allow" in line]
    assert "--port %s " % port not in later
    assert first != "http://127.0.0.1:%s/" % port
    assert phone[-2:] == ["--allow", "alice@example.com"]
    published = ["tailscale", "serve", "--bg", "--https=18202", "http://127.0.0.1:%s" % port]
    assert found.command("tailscale serve --bg") == published
    assert account.serve(phone) == "http://127.0.0.1:%s/" % port

    web = {HOST + ":18202": {"Handlers": {"/": {"Proxy": published[-1].replace("127.0.0.1", "localhost")}}}}
    account.tailscale(serve=json.dumps({"Web": web}))
    again = account.doctor(account.paper / "notes.md")
    assert "  on other devices   https://%s:18202/" % HOST in again.section("Open now")
    assert "limn serve " not in again.section("Next")
    assert "tailscale serve" not in again.section("Next")


def test_a_login_with_a_quote_stays_one_word(account):
    """An address may hold an apostrophe. The config of an instance may not, so there it is added afterwards."""
    account.tailscale(login="o'brien@example.com")
    found = account.doctor()
    assert found.command("limn add")[-1] == "--no-build --members-only"
    assert "limn member add my-paper <login> --role owner" in found.section("Next")
    account.program("systemctl", "exit 1")
    [phone] = [shlex.split(line) for line in account.doctor().text.splitlines() if "--allow" in line]
    assert phone[-1] == "o'brien@example.com"


def test_a_tagged_machine_without_a_service_manager_does_not_publish(account):
    """There is no login to put after --allow, and without one the server lets in the whole tailnet."""
    account.program("systemctl", "exit 1")
    account.tailscale(login=None)
    found = account.doctor()
    assert found.status == 0
    assert "tailscale serve" not in found.text
    assert "not yet, because tailscale has no login for this machine" in found.section("Next")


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
    assert (found.status, found.command("limn serve")[-2:]) == (0, ["--auth", "local"])
    assert words in found.section("Next")
    assert "limn add" not in found.text
    account.serve(found.command("limn serve"))
    again = account.doctor().section("Next")
    assert words in again
    assert "stop that server" not in again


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


@pytest.mark.parametrize(
    ("lock", "documents"),
    [("~$port.docx", ["port.docx", "report.docx"]), (".~lock.report.docx#", ["report.docx"]), ("~$gone.docx", [])],
)
def test_a_lock_file_is_said_to_be_one_and_never_opened(account, lock, documents):
    """A file manager lists it beside the document under nearly the same name. The document's own command follows."""
    for name in ("port.docx", "report.docx", lock):
        (account.paper / name).write_bytes(b"PK")
    found = account.limn("doctor", str(account.paper / lock))
    assert (found.returncode, found.stderr) == (1, "")
    assert "%s is not the document" % lock in found.stdout and "Save it" not in found.stdout
    printed = [shlex.split(line)[-1] for line in found.stdout.splitlines() if line.strip().startswith("limn doctor ")]
    assert printed == [str(account.paper / name) for name in documents]


def test_wrong_usage_and_an_absent_path_end_with_their_reason(account):
    """2 for wrong usage and 1 for a path that is not there, each on stderr without a traceback."""
    usage = account.limn("doctor", "a", "b")
    assert (usage.returncode, usage.stdout) == (2, "")
    lock = account.limn("doctor", "~$main.docx")  # what Word leaves beside an open file
    assert (lock.returncode, lock.stderr) == (1, "limn: no such folder or file: ~$main.docx\n")
    absent = account.limn("doctor", str(account.home / "nowhere"))
    assert (absent.returncode, absent.stdout) == (1, "")
    assert absent.stderr == "limn: no such folder or file: %s\n" % (account.home / "nowhere")


# ── pins that are gone or damaged ──


def test_pins_that_vanished_are_said_with_what_to_do(account):
    """An emptied pins.jsonl shows a person an empty list. The doctor says which pins are gone and where their notes are,
    for the folder of a server that has ended and for an instance's."""
    answer = account.doctor()
    assert "Pins\n" not in answer.text
    address = account.serve(answer.command("limn serve"))
    account.pin(address, str(account.paper / "notes.md"))
    account.stop()
    [pins] = account.home.rglob("pins.jsonl")
    pins.write_text("")
    account.instance("notes", free_port(), 'STATE_DIR="%s"' % pins.parent)
    for _ in range(2):
        said = " ".join(account.doctor().text.split())
        assert "Pins ! %s no longer holds #1" % pins in said
        assert "Stop the server, put pins.jsonl back from a backup" in said
        (account.home / ".config" / "limn" / "notes.env").unlink(missing_ok=True)
