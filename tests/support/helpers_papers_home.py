"""A home in this process for tests, over stand-ins for its papers' servers and for GitHub.

The home's own threads and its HTTP are the real ones. A stand-in paper server is a process started the way the real one
is; it answers every request with what it was sent, so that a test sees what the home let through."""

import contextlib
import http.client
import json
import random
import socket
import sys
import textwrap
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

from limn.home.application import Home, HomeNeeds, HomeOptions, assemble_home
from limn.home.contracts import Other
from limn.home.launch_service import Folders
from limn.home.readers_service import Adder
from limn.home.values import FolderSource, Login, MainFile, Paper, PaperId
from limn.platform.text import is_text
from limn.runtime import startup
from limn.runtime.args import ServeOptions
from limn.security.token_parse import TokenRow
from limn.web.connections import BoundedServer

ALICE, BOB, CAROL = "alice@example.com", "bob@example.com", "carol@example.com"  # owner, editor, viewer
DAVE = "dave@example.com"  # on no list
ELSEWHERE = "100.100.1.2"  # the tailnet address of their computer, which tailscaled adds to what it hands on

CHILD = textwrap.dedent(
    """
    import json, os, pathlib, socketserver, sys, threading, time
    from http.server import BaseHTTPRequestHandler
    args = sys.argv[1:]
    launch = json.loads(pathlib.Path(args[args.index("--home") + 1]).read_text())
    state = pathlib.Path(args[args.index("--state-dir") + 1])
    (state / "args.json").write_text(json.dumps(args))
    class Child(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        def log_message(self, *a): pass
        def answer(self, method):
            size = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(size).decode()
            with (state / "asked").open("a") as log: log.write(method + " " + self.path + chr(10))
            if self.path == "/_home/summary":
                said = (state / "summary.json")
                out = said.read_text() if said.exists() else "{}"
                time.sleep(json.loads(out).get("hang", 0))
            elif self.path == "/_home/snapshot":
                from limn.runtime.state_copy import copy_state
                copy_state(state, pathlib.Path(json.loads(body)["to"]))
                out = "{}"
            elif self.path == "/die":
                os._exit(3)
            elif self.path == "/half":
                self.send_response(200); self.send_header("Content-Length", "100"); self.end_headers()
                self.wfile.write(b"ten bytes."); self.wfile.flush(); os._exit(3)
            else:
                out = json.dumps({"method": method, "path": self.path, "body": body, "paper": launch["paper"],
                                  "headers": [[k, v] for k, v in self.headers.items()]})
            data = out.encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Secret-Of-The-Paper", "1")
            self.end_headers()
            self.wfile.write(data)
        def do_GET(self): self.answer("GET")
        def do_POST(self): self.answer("POST")
    class Listener(socketserver.ThreadingUnixStreamServer):
        daemon_threads = True
    path = pathlib.Path(launch["socket"]); path.unlink(missing_ok=True)
    server = Listener(str(path), Child)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    while sys.stdin.read(1): pass
    """
)


def free_port() -> int:
    """A port nobody listens on, for a server that is started a moment later. It is none that the system gives to others
    meanwhile, as it would do with one it chose itself."""
    while True:
        port = random.randrange(20000, 32000)
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) != 0:
                return port


def until(true: Callable[[], object], within: float = 15) -> None:
    """Wait for true, or fail."""
    end = time.monotonic() + within
    while not true():
        assert time.monotonic() < end, "it did not happen in %d seconds" % within
        time.sleep(0.01)


def write_people(data: Path, roles: Mapping[str, str]) -> None:
    """Make the folder of a home's people, each with a role."""
    access = data / "access"
    access.mkdir(mode=0o700, parents=True, exist_ok=True)
    flag = {"version": 1, "managed": True, "managed_at": "2027-01-01 00:00:00", "managed_by": ALICE}
    (access / "access.json").write_text(json.dumps(flag))
    people = [{"login": login, "name": login.split("@")[0].title(), "role": role} for login, role in roles.items()]
    (access / "people.json").write_text(json.dumps({"version": 1, "people": people}))


class Answer:
    """A response read whole."""

    def __init__(self, response: http.client.HTTPResponse) -> None:
        """Read it."""
        self.status: int = response.status
        self.headers = response.headers
        self.body: bytes = response.read()

    @property
    def json(self) -> dict:
        """The body as an object."""
        return json.loads(self.body)


class Bench:
    """One home, listening on a loopback port. `root` is whether its connections count as opened by tailscaled, `account`
    whose they are when not."""

    def __init__(
        self, folder: Path, run: Path, auth: str = "tailscale", command: object = None, **more: object
    ) -> None:
        """Put it together over folder; run is a short path for its sockets."""
        self.data, self.run = folder / "home", run
        write_people(self.data, {ALICE: "owner", BOB: "editor", CAROL: "viewer"})
        self.papers = folder / "papers"
        self.papers.mkdir()
        (self.data / "settings.json").write_text(json.dumps({"version": 1, "roots": [str(self.papers)]}))
        child = folder / "child.py"
        child.write_text(CHILD)
        self.root, self.account = True, 12345
        self.claims: dict[str, str] = {}
        self.others: dict[str, Other] = {}  # by the folder or the repository
        self.said: list[str] = []
        self.one_start: Path = more.pop("one_start", folder / "homes.lock")
        options = ServeOptions("")
        options.auth = auth
        for name in ("trusted_proxies", "public_host", "local_user"):
            if name in more:
                setattr(options, name, more.pop(name))
        access = startup.access_options(options)
        assert not isinstance(access, startup.StartupRefused), access
        self.server = BoundedServer(("127.0.0.1", 0), lambda *args: self.handler(*args), max_connections=64)
        self.port: int = self.server.server_port
        given = {"address": "https://limn.example.ts.net", "ui_lang": None, "turns": 2, "key": "key-of-this-run"}
        given["opened_by"] = lambda _client, _ours: 0 if self.root else self.account
        self.home: Home = assemble_home(
            HomeOptions(
                folders=Folders(self.data, run),
                port=self.port,
                access=access,
                name="limn",
                version="9.9.9",
                command=command or (lambda *args: (sys.executable, str(child), *args)),
                **{**given, **more},
            ),
            self.needs(),
        )
        self.handler = self.home.handler()
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        self.home.start()

    def needs(self) -> HomeNeeds:
        """What the other features would do, small enough to be looked at."""
        from limn.administration import AgentOf, token_create, token_revoke
        from limn.connect import served_message

        def create(folder: Path, login: str, device: str, record: object) -> tuple[TokenRow, str]:
            """The real token writer."""
            return token_create(folder, None, record, AgentOf(login, device))

        return HomeNeeds(
            claimed=lambda _folder, _args, paper, _former: self.claims.get(paper),
            others=lambda folder, _args, repository, _main: tuple(
                other for place, other in self.others.items() if place == (repository or str(folder))
            ),
            one_start=self.one_start,
            create_token=create,
            revoke_token=token_revoke,
            mcp=served_message,
            tokens_css=":root{--primary:#123}",
            font_version="1",
            messages={},
            shared_file=lambda _path: None,
            now=lambda: time.strftime("%Y-%m-%d %H:%M:%S"),
            say=self.said.append,
        )

    def close(self) -> None:
        """End it."""
        self.server.shutdown()
        self.server.server_close()
        self.home.close()

    # ------------------------------------------------------------ asking

    def ask(
        self,
        method: str,
        path: str,
        login: str | None = ALICE,
        body: object = None,
        headers: Mapping[str, str] | None = None,
        port: int | None = None,
    ) -> Answer:
        """One request, as tailscale serve would hand it on for login."""
        sent: dict[str, str] = {"Host": "limn.example.ts.net"}
        if login is not None:
            sent["X-Forwarded-For"] = ELSEWHERE
            sent["Tailscale-User-Login"] = login
            sent["Tailscale-User-Name"] = login.split("@")[0].title()
        raw: bytes | None = None
        if body is not None or method == "POST":
            raw = body if isinstance(body, bytes) else json.dumps({} if body is None else body).encode()
            sent["Content-Type"] = "application/json"
        sent.update(headers or {})
        connection = http.client.HTTPConnection("127.0.0.1", port or self.port, timeout=30)
        with contextlib.closing(connection):
            connection.request(method, path, body=raw, headers=sent)
            return Answer(connection.getresponse())

    def get(self, path: str, login: str | None = ALICE, **more: object) -> Answer:
        """A GET."""
        return self.ask("GET", path, login, **more)

    def post(self, path: str, body: object = None, login: str | None = ALICE, **more: object) -> Answer:
        """A POST."""
        return self.ask("POST", path, login, body, **more)

    # ------------------------------------------------------------ papers

    def manuscript(self, name: str, text: str = "\\documentclass{article}\n\\title{On %s}\n") -> Path:
        """A folder with a manuscript."""
        folder = self.papers / name
        folder.mkdir(parents=True)
        (folder / "main.tex").write_text(text % name if "%s" in text else text)
        return folder

    def add(self, name: str, login: str = ALICE, summary: Mapping[str, object] | None = None) -> str:
        """A folder's paper that answers; its id."""
        folder = self.manuscript(name)
        added = self.home.desk.add_folder(folder, MainFile("main.tex"), Adder(Login(login)))
        paper = added.paper
        until(lambda: type(self.home.desk.reach(paper.id)).__name__ == "Listening")
        self.summary(paper.id, **(summary or {}))
        return paper.id

    def forget_clones(self) -> None:
        """Have the folders looked at anew, as they are some seconds later."""
        self.home.desk.readers.repositories.__self__._held.clear()

    def summary(self, paper: str, **said: object) -> None:
        """What a paper's server says of it from now on."""
        whole = {
            "pins": 0,
            "open": 0,
            "review": {},
            "cover": "pages/a/page-1.png",
            "updated": "2027-01-01T10:00:00+09:00",
        }
        (self.data / "papers" / paper / "state" / "summary.json").write_text(json.dumps({**whole, **said}))
        self.home.summaries.forget(PaperId(paper))

    def asked(self, paper: str) -> list[str]:
        """Every request the paper's server got but the home's own."""
        log = self.data / "papers" / paper / "state" / "asked"
        lines = log.read_text().splitlines() if log.exists() else []
        return [line for line in lines if "/_home/" not in line]

    def line(self, paper: str, login: str = ALICE) -> dict:
        """The paper's line in the list."""
        return next(one for one in self.get("/api/papers", login).json["papers"] if one["id"] == paper)


@contextlib.contextmanager
def bench(folder: Path, run: Path, **more: object) -> Iterator[Bench]:
    """A home that is ended at the end."""
    made = Bench(folder, run, **more)
    try:
        yield made
    finally:
        made.close()


def folder_paper(wanted: str, folder: Path) -> Paper:
    """A paper of a folder, as the list keeps one."""
    from limn.home.values import BuildRoot, Moment, Ready, Title

    when = Moment("2027-01-01 09:00:00")
    source = FolderSource(folder, False)
    return Paper(
        PaperId(wanted), Ready(), source, MainFile("main.tex"), BuildRoot("."), Title(wanted), Login(ALICE), when
    )


def headers_of(echoed: Answer) -> dict[str, str]:
    """The headers a stand-in paper server got."""
    return {name: value for name, value in echoed.json["headers"] if is_text(name)}
