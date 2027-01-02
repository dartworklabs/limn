"""A small HTTP server that answers the home's contract, for tests of the home page (src/limn/home/page).

Stub holds what the home would know - who is asking, the papers, the sources, the agents - as plain data a test changes
between two looks of the page, and writes down every POST. It serves the page's files through limn.home.page_answer, so
the page runs under its real Content-Security-Policy. Names and paths here are made up.
"""

import json
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from limn.home.page_answer import HomePage, home_page_answer, read_home_page

from helpers import blank_png

PACKAGE = Path(__file__).resolve().parents[2] / "src" / "limn"
FONTS = PACKAGE / "vendor" / "pretendard"
FONT_VERSION = "1.3.9"
MARKUP_TITLE = "<img src=x onerror=\"document.body.dataset.broken='yes'\"> and <b>bold</b>"
LONG_TITLE = ("On the Slow Exchange of Heat between Shaded Walls and Open Courtyards in Dry Summers " * 3)[:200]


def stamp(**ago: float) -> str:
    """The server's text for a time that long ago (timedelta's arguments)."""
    return (datetime.now() - timedelta(**ago)).strftime("%Y-%m-%d %H:%M:%S")


def home_page(ui_lang: str | None = None) -> HomePage:
    """The page as the home would read it at its start, with the viewer's real tokens."""
    tokens = (PACKAGE / "viewer" / "css" / "tokens.css").read_text(encoding="utf-8")
    return read_home_page(tokens, ui_lang, font_version=FONT_VERSION)


def paper(name: str, **fields: object) -> dict[str, object]:
    """One entry of GET /api/papers: a repository's paper that opens and has no pins, with fields replaced."""
    entry: dict[str, object] = {
        "id": name,
        "url": "/p/%s/" % name,
        "title": name.replace("-", " ").title(),
        "main": "paper/main.tex",
        "build_root": "paper",
        "source": "github",
        "repository": "example/" + name,
        "branch": "main",
        "folder": None,
        "state": "ready",
        "step": None,
        "answering": True,
        "starting": False,
        "stopped": False,
        "reason": None,
        "error": None,
        "updated": stamp(minutes=12),
        "by": "Alice",
        "review": 0,
        "open": 0,
        "cover": None,
        "building": False,
        "stale": False,
        "sync": None,
        "fetching": False,
        "seen_by": None,
        "can": may(),
    }
    return {**entry, **fields}


def may(*actions: str) -> dict[str, bool]:
    """A paper's `can` with these actions allowed."""
    return {name: name in actions for name in ("readers", "retry", "restart", "refetch", "follow", "remove")}


def link(name: str, **fields: object) -> dict[str, object]:
    """One entry of the list's links, with fields replaced."""
    entry: dict[str, object] = {
        "id": "link-" + name,
        "title": name.replace("-", " ").title(),
        "address": "https://%s.example.ts.net:18015/" % name,
        "seen_by": None,
        "can": {"readers": False, "remove": False},
    }
    return {**entry, **fields}


def person(login: str, role: str, name: str | None = None) -> dict[str, object]:
    """One entry of GET /api/people."""
    return {"login": login, "name": name or login, "role": role, "picture": None, "last_seen": None}


def every_state() -> list[dict[str, object]]:
    """A list with one paper in each state the contract has, the counts adding up to 3 pins to check."""
    return [
        paper(
            "heat-pump",
            title="Defrost Cycles of Small Heat Pumps",
            review=2,
            open=3,
            cover="/p/heat-pump/cover.png",
            seen_by=3,
            can=may("readers", "remove"),
        ),
        paper("old-window", title="낡은 창호의 틈새바람을 재는 간단한 방법", review=1, can=may("remove")),
        paper("fresh", title="Queues at a Campus Bakery", state="connecting", step="build", updated=None, by=None),
        paper(
            "broken",
            title="Rust on Garden Gates",
            state="failed",
            reason="clone_failed",
            error="GitHub에서 저장소를 받지 못했습니다.",
            can=may("retry", "remove"),
        ),
        paper(
            "halted",
            title="Echoes in Stairwells",
            stopped=True,
            reason="crashed",
            error="논문 서버가 10분 안에 다섯 번 꺼졌습니다.",
            can=may("restart", "remove"),
        ),
        paper("silent", title="Dust on Library Shelves", answering=False, updated=stamp(hours=3)),
        paper("older", title="A Rule of Thumb for Drying Laundry", stale=True, open=1, updated=stamp(days=1)),
        paper(
            "forked",
            title="Counting Snails after Rain",
            sync={"reason": "diverged", "error": "원격의 이력이 바뀌어 새 내용을 받을 수 없습니다.", "diverged": True},
            can=may("refetch", "remove"),
        ),
        paper("markup", title=MARKUP_TITLE, by="<i>Bob</i>", building=True),
        paper(
            "long",
            title=LONG_TITLE,
            source="folder",
            repository=None,
            branch=None,
            folder="/srv/papers/" + "a-long-folder-name" * 6,
            by=None,
            updated=stamp(days=20),
        ),
    ]


class Stub:
    """The home's answers as data. Change a field between two looks; `posts` holds each POST as (path, body)."""

    def __init__(self, ui_lang: str | None = None) -> None:
        """An owner's home with no paper, one readable repository list and no agents."""
        self.page = home_page(ui_lang)
        self.home: dict[str, object] = {
            "version": "0.9.0",
            "address": "https://limn.example.ts.net",
            "utc_offset": time.localtime().tm_gmtoff // 60,
            "me": {"login": "alice@example.com", "name": "Alice", "role": "owner", "picture": None},
            "can": {"add": True, "access": True, "connect": True},
            "sources": {"github": True, "folders": True},
            "agents": 0,
            "backup": {"at": stamp(minutes=1), "error": None, "same_disk": False},
        }
        self.papers: list[dict[str, object]] = []
        self.links: list[dict[str, object]] = []
        self.github: dict[str, object] = {
            "checked": stamp(minutes=1),
            "busy": False,
            "problems": [],
            "repositories": [
                {"id": 1, "name": "example/bakery-queue", "pushed": stamp(hours=3), "private": True, "added": 0},
                {"id": 2, "name": "example/snail-count", "pushed": stamp(days=1), "private": False, "added": 0},
                {"id": 3, "name": "example/heat-pump", "pushed": stamp(days=9), "private": False, "added": 1},
            ],
        }
        self.manuscripts: dict[str, object] = {
            "checked": stamp(minutes=1),
            "busy": False,
            "truncated": False,
            "error": None,
            "branch": "main",
            "branches": ["main"],
            "manuscripts": [
                {"main": "paper/main.tex", "title": "Queues at a Campus Bakery", "added": None, "former": None},
                {"main": "paper/supplement.tex", "title": None, "added": None, "former": "bakery-queue"},
                {"main": "old/main.tex", "title": "An Earlier Draft", "added": "bakery-queue-2", "former": None},
            ],
        }
        self.folders: list[dict[str, object]] = [
            {"folder": "/srv/papers/dust", "main": "main.tex", "title": "Shelf Dust", "added": None, "former": None},
            {"folder": "/srv/papers/dust", "main": "extra.tex", "title": None, "added": None, "former": None},
            {"folder": "/srv/papers/rust", "main": "main.tex", "title": "Gate Rust", "added": "rust", "former": None},
        ]
        self.agents: list[dict[str, object]] = []
        self.people: dict[str, object] = {
            "people": [
                person("alice@example.com", "owner", "Alice"),
                person("bob@example.com", "editor", "Bob"),
                person("carol@example.com", "viewer", "Carol"),
                person("dave@example.com", "viewer"),
            ],
            "groups": [{"id": "g1", "name": "난방팀", "people": ["bob@example.com", "carol@example.com"], "papers": 2}],
            "neighbours": [{"login": "erin@example.com", "name": "Erin"}],
            "can": {"change": True},
        }
        self.readers: dict[str, object] = {"readers": None, "shared": False, "unread": False}  # of every paper
        self.expires_in = 600
        self.posts: list[tuple[str, dict[str, object]]] = []
        # What a path answers instead: (status, body), or "drop" for a connection closed without an answer.
        self.instead: dict[str, tuple[int, dict[str, object]] | str] = {}
        self.slow: dict[str, threading.Event] = {}  # a path's answer waits for its event
        self.reads: list[str] = []
        self.on_post: Callable[[str, dict[str, object]], None] = lambda path, body: None

    def get(self, path: str, query: dict[str, list[str]]) -> dict[str, object] | None:
        """The answer to a GET, or None for a path the home does not have."""
        return {
            "/api/home": self.home,
            "/api/papers": {"papers": self.papers, "links": self.links},
            "/api/sources/github": self.github,
            "/api/sources/github/manuscripts": self.manuscripts,
            "/api/sources/folders": {"folders": self.folders},
            "/api/agents": {"agents": self.agents},
            "/api/people": self.people,
        }.get(path, self.readers if path.endswith("/readers") else None)

    def post(self, path: str, body: dict[str, object]) -> tuple[int, dict[str, object]]:
        """Write the POST down, let the test's on_post change the data, and answer it."""
        self.posts.append((path, body))
        self.on_post(path, body)
        if path == "/api/agents/code":
            n = sum(1 for asked, _ in self.posts if asked == path)
            command = (
                "uvx --from git+https://github.com/dartworklabs/limn@v0.9.0 limn connect "
                "https://limn.example.ts.net --code ABCDE-FGHJ%d" % n
            )
            address = "https://limn.example.ts.net"
            answer = {
                "code": "ABCDE-FGHJ%d" % n,
                "expires_in": self.expires_in,
                "address": address,
                "command": command,
            }
            return 200, answer
        if path == "/api/papers/add":
            return 202, {"ok": True, "paper": self.papers[-1], "restored": False}
        return 200, {"ok": True}


def handler_of(stub: Stub) -> type[BaseHTTPRequestHandler]:
    """The request handler that answers from stub."""

    class Handler(BaseHTTPRequestHandler):
        """Answers the page's files, the fonts, a paper's stand-in page and the home's API."""

        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: object) -> None:
            """Write nothing."""

        def send(self, code: int, body: bytes, media: str, csp: str | None = None) -> None:
            """Send one whole answer; a browser that has gone away is no matter."""
            try:
                self.send_response(code)
                self.send_header("Content-Type", media)
                self.send_header("Content-Length", str(len(body)))
                if csp:
                    self.send_header("Content-Security-Policy", csp)
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                self.close_connection = True

        def special(self, path: str) -> bool:
            """Wait as the test asked, then give the answer it set for path, if any; True when one was given."""
            if path in stub.slow:
                stub.slow[path].wait(20)
            other = stub.instead.get(path)
            if other is None:
                return False
            if isinstance(other, str):
                self.close_connection = True
            else:
                self.send(other[0], json.dumps(other[1]).encode(), "application/json; charset=utf-8")
            return True

        def do_GET(self) -> None:
            """Answer a GET."""
            url = urlparse(self.path)
            stub.reads.append(url.path)
            file = home_page_answer(stub.page, url.path)
            if file is not None:
                return self.send(file.code, file.body, file.ctype, file.csp)
            if url.path.startswith("/vendor/pretendard/"):
                font = FONTS / Path(url.path).name
                media = "text/css; charset=utf-8" if font.suffix == ".css" else "font/woff2"
                return self.send(200, font.read_bytes(), media)
            if url.path.startswith("/p/"):
                if url.path.endswith(".png"):
                    return self.send(200, blank_png(212, 300), "image/png")
                return self.send(
                    200, b"<!doctype html><title>a paper</title><h1>paper</h1>", "text/html; charset=utf-8"
                )
            if url.path in ("/favicon.ico", "/apple-touch-icon.png"):
                return self.send(200, blank_png(16, 16), "image/png")
            if self.special(url.path):
                return None
            answer = stub.get(url.path, parse_qs(url.query))
            code = 404 if answer is None else 200
            return self.send(
                code, json.dumps(answer or {"error": "없습니다.", "reason": "not_found"}).encode(), "application/json"
            )

        def do_POST(self) -> None:
            """Answer a POST of JSON from the same origin; anything else is refused as the home refuses it."""
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            path = urlparse(self.path).path
            origin = "http://" + str(self.headers.get("Host"))
            if self.headers.get("Content-Type") != "application/json" or self.headers.get("Origin") != origin:
                return self.send(403, b'{"error": "x", "reason": "bad_origin"}', "application/json")
            if path in stub.instead or path in stub.slow:
                stub.posts.append((path, json.loads(raw)))
                if self.special(path):
                    return None
                stub.posts.pop()
            code, answer = stub.post(path, json.loads(raw))
            return self.send(code, json.dumps(answer).encode(), "application/json; charset=utf-8")

    return Handler


class StubServer:
    """A Stub on a loopback port of its own, for as long as a `with` block."""

    def __init__(self, stub: Stub) -> None:
        """Listen on a free port; the thread starts with the block."""
        self.stub = stub
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler_of(stub))
        self.server.daemon_threads = True
        self.address = "http://127.0.0.1:%d" % self.server.server_address[1]

    def __enter__(self) -> "StubServer":
        """Start answering."""
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        return self

    def __exit__(self, *_: object) -> None:
        """Let every held answer go and stop."""
        for held in self.stub.slow.values():
            held.set()
        self.server.shutdown()
        self.server.server_close()


def wait_for(true: Callable[[], bool], timeout: float = 8.0) -> None:
    """Wait until the server side shows something (a POST that came in); fails after timeout seconds."""
    end = time.monotonic() + timeout
    while not true():
        assert time.monotonic() < end, "not true after %ss" % timeout
        time.sleep(0.02)
