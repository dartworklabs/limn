"""A home as an agent's computer sees it: the HTTP contract of docs/superpowers/plans/2027-01-01-paper-home.md §홈 HTTP의
모양 and the pin API of its papers, kept in memory. For the tests of limn.connect."""

import json
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = "limn_" + "Tk7" * 14
Reply = tuple[int, object]


def paper(name: str, repository: str | None = "example/heat-pump", main: str = "paper/main.tex") -> dict[str, object]:
    """A Paper of GET /api/papers that is ready."""
    return {
        "id": name,
        "url": "/p/%s/" % name,
        "title": "A paper on %s" % name,
        "main": main,
        "source": "folder" if repository is None else "github",
        "repository": repository,
        "branch": None if repository is None else "draft",
        "state": "ready",
        "answering": True,
        "starting": False,
        "stopped": False,
        "error": None,
        "open": 1,
        "review": 0,
    }


def pin(number: int, note: str = "Shorten this.", **more: object) -> dict[str, object]:
    """An open line pin as GET /api/pins gives it."""
    return {
        "id": number,
        "rev": 1,
        "state": "open",
        "done": False,
        "doc": "main",
        "file": "/srv/papers/x/sections/method.tex",
        "rel_path": "sections/method.tex",
        "page": 3,
        "lo": 10,
        "hi": 12,
        "kind": "para",
        "quote": "The pump",
        "note": note,
        "author": {"login": "alice@example.com", "name": "Alice"},
        "thread": [],
        **more,
    }


@dataclass(frozen=True)
class Seen:
    """One request the home got."""

    method: str
    path: str
    headers: dict[str, str]
    body: object


@dataclass
class FakeHome:
    """What the home holds, and what it was asked. A test changes it before or between requests."""

    codes: dict[str, str] = field(default_factory=lambda: {"GOOD-CODE": TOKEN})  # fresh code -> the token it gives
    tokens: set[str] = field(default_factory=set)
    papers: list[dict[str, object]] = field(default_factory=lambda: [paper("heat-pump")])
    pins: dict[str, list[dict[str, object]]] = field(default_factory=lambda: {"heat-pump": [pin(1)]})
    seen: list[Seen] = field(default_factory=list)
    instead: dict[str, Callable[[BaseHTTPRequestHandler], None]] = field(default_factory=dict)  # path -> another answer
    address: str = ""
    version: str = "0.0.1"

    def answer(self, asked: Seen) -> Reply:
        """The status and the JSON body of one request."""
        if (asked.method, asked.path) == ("POST", "/api/agents/redeem"):
            return self.redeem(asked.body)
        if asked.headers.get("authorization", "").removeprefix("Bearer ") not in self.tokens:
            return 401, {"error": "토큰이 맞지 않습니다.", "reason": "bad_token"}
        if (asked.method, asked.path) == ("GET", "/api/version"):
            return 200, {"name": "limn", "version": self.version}
        if (asked.method, asked.path) == ("GET", "/api/papers"):
            return 200, {"papers": self.papers}
        parts = asked.path.split("/")
        if len(parts) < 5 or parts[1] != "p":
            return 404, {"error": "없는 경로입니다", "reason": "not_found"}
        if parts[2] not in self.pins:
            return 404, {"error": "없는 논문입니다.", "reason": "no_such_paper"}
        return self.pin_api(self.pins[parts[2]], asked, parts[3:])

    def redeem(self, body: object) -> Reply:
        """One code gives one token, once."""
        assert isinstance(body, dict)
        token = self.codes.pop(body["code"], None)
        if token is None:
            return 400, {"error": "코드가 만료되었거나 이미 쓰였습니다.", "reason": "bad_code"}
        self.tokens.add(token)
        return 200, {
            "token": token,
            "id": "t1",
            "login": "alice@example.com",
            "name": "Alice",
            "address": self.address,
        }

    def pin_api(self, pins: list[dict[str, object]], asked: Seen, rest: list[str]) -> Reply:
        """The pin API of one paper, for the calls an agent makes."""
        if rest == ["api", "meta?light=1"]:
            return 200, {"pins_rev": "1", "me": {"login": "agent:laptop", "name": "laptop", "role": "agent"}}
        if rest == ["api", "pins"]:
            return 200, [one for one in pins if not one["done"]]
        found = next((one for one in pins if rest[:2] == ["api", "pins"] and str(one["id"]) == rest[2]), None)
        if asked.method == "GET":
            if found is None:
                return 404, {"error": "그런 핀이 없습니다.", "reason": "pin_not_found"}
            return 200, {"pin": found}
        if found is None:
            return 200, {"ok": False, "pin": None}
        body = asked.body if isinstance(asked.body, dict) else {}
        if body.get("base_rev", found["rev"]) != found["rev"]:
            return 409, {"error": "conflict", "reason": "conflict", "pin": found}
        if rest[3] == "claim" and found.get("claimed_by"):
            return 409, {"error": "claimed", "reason": "claimed", "claimed_by": found["claimed_by"], "pin": found}
        found["rev"] = int(str(found["rev"])) + 1
        if rest[3] == "claim":
            found["claimed_by"] = {"login": "agent@example.com", "name": "Agent"}
        if rest[3] == "close":
            found.update(done=True, state="review", close_reply=body.get("reply"))
        if rest[3] == "reply":
            assert isinstance(found["thread"], list)
            found["thread"].append({"by": {"name": "Agent"}, "text": body.get("text")})
            return 200, {"ok": True, "pin": found, "state": found["state"], "reopened": False}
        return 200, {"ok": True, "pin": found, "state": found["state"]}


def _handler(home: FakeHome) -> type[BaseHTTPRequestHandler]:
    """The request handler of one fake home."""

    class Handler(BaseHTTPRequestHandler):
        """Reads the request whole, notes it, and answers."""

        def log_message(self, format: str, *args: object) -> None:
            """Nothing on stderr: the tests read it."""

        def _serve(self) -> None:
            """One request."""
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            asked = Seen(
                self.command,
                self.path,
                {name.lower(): value for name, value in self.headers.items()},
                json.loads(raw) if raw else None,
            )
            home.seen.append(asked)
            if self.path in home.instead:
                home.instead[self.path](self)
                return
            send(self, *home.answer(asked))

        do_GET = do_POST = _serve

    return Handler


def send(handler: BaseHTTPRequestHandler, status: int, body: object, headers: dict[str, str] | None = None) -> None:
    """Answer with JSON, or with bytes as they are."""
    raw = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
    handler.send_response(status)
    handler.send_header("Content-Length", str(len(raw)))
    for name, value in (headers or {}).items():
        handler.send_header(name, value)
    handler.end_headers()
    handler.wfile.write(raw)


@contextmanager
def serving(home: FakeHome) -> Iterator[FakeHome]:
    """The home on a loopback port of its own, with `address` set."""
    with ThreadingHTTPServer(("127.0.0.1", 0), _handler(home)) as server:
        home.address = "http://127.0.0.1:%d" % server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        try:
            yield home
        finally:
            server.shutdown()
            thread.join()
