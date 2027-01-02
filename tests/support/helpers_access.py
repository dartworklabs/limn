"""Shared fixtures of the handler-level access tests: the tailnet identities, the access settings reset, the CLI
state helpers (tokens, members), a socketpair request from a chosen TCP peer, and the test bases built on them -
AccessBase, ScopedRepo (a git repository with pin-scoped commits) and MovedManuscriptBase (a checkout renamed between
two server runs).

A test module is not a fixture library (importing one runs its module code and couples the files), so what more
than one test file uses is here. None of the
classes holds a test, so importing one never collects a test twice.
"""

import dataclasses
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

from limn.administration import member_state, token_state
from limn.administration.targets import cli_audit
from limn.pins.store import dump_jsonl
from limn.revisions.jobs import WORKER_THREAD
from limn.runtime import config
from limn.security import access
from limn.security.access import LOCAL_ACTOR
from limn.security.access_store import staged_access
from limn.viewer import assemble

from helpers import (
    DEFAULT_ACCESS,
    VIEWER_FILES,
    ApplicationFixture,
    Base,
    add_pin,
    fresh_runtime,
    ps,
    records,
    req,
    run_config,
    set_config,
    shut_wr,
    split_resp,
)

# Tailnet identities as the request headers `tailscale serve` adds. Every server-level module uses these three.
# A comparison's worker thread may outlast a slow runner's clock, so tests wait for the thread itself rather than poll
# its status against a deadline. The bound only turns a stuck worker into a failure instead of a hung suite.
REVISION_WORKER_JOIN_S = 60


def join_revision_workers(test) -> None:
    """Wait until every live comparison worker thread (named jobs.WORKER_THREAD + its key) has ended; fail the test if
    one still runs after REVISION_WORKER_JOIN_S."""
    for thread in [t for t in threading.enumerate() if t.name.startswith(WORKER_THREAD)]:
        thread.join(REVISION_WORKER_JOIN_S)
        if thread.is_alive():
            test.fail("revision worker %s did not finish" % thread.name)


ALICE = {"Tailscale-User-Login": "alice@example.com", "Tailscale-User-Name": "Alice Kim"}
BOB = {"Tailscale-User-Login": "bob@example.com", "Tailscale-User-Name": "Bob Park"}
CAROL = {"Tailscale-User-Login": "carol@example.com", "Tailscale-User-Name": "Carol Lee"}


def actor(h):
    """The {login, name} actor a tailnet identity's headers stand for (what the server stores as a pin's author)."""
    return {"login": h["Tailscale-User-Login"], "name": h["Tailscale-User-Name"]}


# The same identities as stored actors, for tests that call the server copy's functions directly.
ALICE_ACTOR = actor(ALICE)
# The headerless loopback agent as identify() decides it, for a test that renders GET /pins.md's text directly.
LOOPBACK_AGENT = access.Principal(dict(access.LOCAL_ACTOR), "agent", "loopback-agent")
BOB_ACTOR = actor(BOB)
# The body POST /api/clear requires.
CLEAR_BODY = {"confirm": "clear all pins"}
# Their logins, as events and people.json name people.
A_LOGIN, B_LOGIN, C_LOGIN = (h["Tailscale-User-Login"] for h in (ALICE, BOB, CAROL))
# A fourth person (the agent-role member where a test gives roles) and a tailnet host name as `tailscale serve` sends it.
DAVE = {"Tailscale-User-Login": "dave@example.com", "Tailscale-User-Name": "Dave Choi"}
TS_HOST = "box.tail1234.ts.net"


# The default access options by name (helpers.DEFAULT_ACCESS), for an older server copy whose settings are attributes.
ACCESS_DEFAULTS = {f.name: getattr(DEFAULT_ACCESS, f.name) for f in dataclasses.fields(DEFAULT_ACCESS)}


def reset_access(mod=ps):
    """Access settings back to the v0.1-equivalent defaults and no --allow, in a fresh process (the loopback-agent
    warning warns again, tokens.json and people.json are read again). The current server binds a RunConfig with them
    (set_config) and a fresh Runtime; an older copy (tests/data) has them set on its mutable Cfg and caches."""
    if hasattr(mod, "assemble_application"):
        set_config(mod, access=DEFAULT_ACCESS, allow=frozenset())
        fresh_runtime(mod)
        return
    for k, v in ACCESS_DEFAULTS.items():
        setattr(mod.C, k, v)
    mod.C.allow = frozenset()
    mod.LOOPBACK_WARNING = access.WarnOnce(access.LOOPBACK_AGENT_DEPRECATION)
    mod.TOKENS_CACHE = access.FileCache()
    mod.ROLES_CACHE = access.FileCache()


def token_create(state, name=None):
    """`limn token create` on state as the CLI runs it: limn.security.access with targets.cli_audit -> (entry, plaintext)."""
    return token_state.token_create(state, name, cli_audit(state))


def token_revoke(state, ref):
    """`limn token revoke` on state as the CLI runs it -> the removed entry, or None."""
    return token_state.token_revoke(state, ref, cli_audit(state))


def write_access(path, managed, at, by):
    """Write the access flag at path as the owner's switch does."""
    with staged_access(path, managed, at, by) as put:
        put()


def member_add(state, login, role=access.DEFAULT_ROLE, name=None):
    """`limn member add` on state as the CLI runs it, with targets.cli_audit -> the new entry."""
    return member_state.member_add(state, login, role, name, cli_audit(state))


def member_remove(state, login):
    """`limn member remove` on state as the CLI runs it -> the removed entry, or None."""
    return member_state.member_remove(state, login, cli_audit(state))


def member_set_role(state, login, role):
    """`limn member role` on state as the CLI runs it -> the updated entry, or None."""
    return member_state.member_set_role(state, login, role, cli_audit(state))


def load_people_file(state, mod=ps):
    """people.json as `limn member list` reads it (strict: ValueError for an unreadable file)."""
    return member_state.load_people_file(state)


def talk_to(mod, raw: bytes, peer: str = "127.0.0.1") -> bytes:
    """One request over a socketpair to mod.Handler, from the given TCP peer address."""
    a, b = socket.socketpair()

    def serve():
        try:
            mod.Handler(b, (peer, 0), None)
        finally:
            b.close()

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    a.sendall(raw)
    shut_wr(a)
    a.settimeout(10)
    out = b""
    try:
        while True:
            chunk = a.recv(65536)
            if not chunk:
                break
            out += chunk
    finally:
        a.close()
    t.join(10)
    return out


class AccessBase(Base):
    """Base with the access settings reset to their defaults and the handler driven over a socketpair from a chosen
    TCP peer (call), so a test sees what a tailnet person, a proxy or the loopback agent is answered."""

    def setUp(self):
        """Base's fresh manuscript and state, access settings at their defaults, no people seen yet (a fresh Runtime)."""
        super().setUp()
        reset_access()

    def tearDown(self):
        """Put the access settings back for the next test module, then remove the temporary folders."""
        reset_access()
        super().tearDown()

    def call(self, method, path, body=None, headers=None, peer="127.0.0.1", token=None):
        """One request through the handler: body as JSON, headers as given, token as a Bearer header, from peer.
        Returns (status, parsed JSON or text body); the response headers are kept in self.last_headers."""
        h = dict(headers or {})
        raw = b""
        if body is not None:
            raw = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        if token is not None:
            h["Authorization"] = "Bearer %s" % token
        code, hdrs, out = split_resp(talk_to(ps, req(method, path, raw, h), peer))
        try:
            data = json.loads(out)
        except ValueError:
            data = out.decode("utf-8", "replace")
        self.last_headers = hdrs
        return code, data

    def pin_id(self, headers=None, token=None, lo=4, hi=5, peer="127.0.0.1"):
        """Add a pin on main.tex lines lo-hi over HTTP as the given identity; fails the test unless it is a 200."""
        code, d = self.call(
            "POST",
            "/api/pin",
            {"file": str(self.main), "lo": lo, "hi": hi, "page": 1, "note": "n"},
            headers,
            peer,
            token,
        )
        self.assertEqual(code, 200, d)
        return d["id"]

    def people_file(self):
        """The rows of people.json, or [] when the file does not exist."""
        return (
            json.loads(ps.APP.C.people_file.read_text(encoding="utf-8"))["people"]
            if ps.APP.C.people_file.exists()
            else []
        )

    def set_people(self, rows):
        """Write people.json with these rows, as `limn member` would store them."""
        ps.APP.C.people_file.write_text(
            json.dumps({"version": 1, "people": rows}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )


def configure(mod, src: Path, main: Path, state: Path) -> None:
    """The same run configuration Base uses, applied to any server module (v0.1 or current), with nobody seen yet:
    the current one binds a RunConfig (run_config) and a fresh Runtime, an older copy has its mutable Cfg filled in,
    its build state reset and its people memo cleared."""
    if hasattr(mod, "RunConfig"):
        run_cfg = run_config(src, main, state)
        mod.APP = ApplicationFixture(
            run_cfg,
            mod.new_runtime(assemble.serve_viewer(VIEWER_FILES, run_cfg.label, run_cfg.accent, run_cfg.ui_lang)),
        )
        mod.Handler.app = mod.APP.web
    else:
        C = mod.C
        C.src, C.main, C.state, C.build = src, main, state, state / "build"
        C.port, C.dpi, C.timeout = 18999, 150, 60
        C.envs = tuple(mod.DEFAULT_ENVS.split(","))
        C.allow = frozenset()
        C.origin_check, C.git_pull, C.pdfjs_dir = True, False, None
        C.label, C.accent, C.repo = "원고", config.ACCENT_PALETTE[0], None
        mod.BUILD_STATE.update(
            state="idle",
            phase=None,
            started_at=None,
            start_ts=None,
            seq=0,
            finished_at=None,
            last=None,
            errors=[],
            log_tail="",
            head=None,
            pull=None,
        )
        mod._PEOPLE_SEEN.clear()
    app = mod.APP if hasattr(mod, "APP") else mod
    app.set_docs(None)
    app.init_seq()
    if hasattr(mod, "TOKENS_CACHE"):
        reset_access(mod)


def get(mod, path, headers=None):
    """GET path from mod.Handler over a socketpair -> (status, body text)."""
    code, _, body = split_resp(talk_to(mod, req("GET", path, b"", headers)))
    return code, body.decode("utf-8")


TIME_LINE = re.compile(r"^갱신: \d{4}-\d\d-\d\d \d\d:\d\d  ·", re.M)


def mask(md: str) -> str:
    """pins.md with its header timestamp replaced by <갱신>, so two renderings compare byte for byte."""
    return TIME_LINE.sub("갱신: <갱신>  ·", md)


# The two pins.md guidance clauses docs/adr/0056-pins-md-requester-line.md rewrote: (as released before it, as now).
REWRITTEN_CLAUSES = (
    (
        '테일넷 주소로 닫는 에이전트는 요청이 사람 신원을 달고 가므로 본문에 `"review":true` 를 넣는다',
        "머리말 '요청자:' 줄의 신원 출처가 사람 신원(테일넷 헤더·프록시 헤더·로컬 소유자)이면 그 사람이 내가 일하는 "
        '사용자일 때만 닫고 본문에 `"review":true` 를 넣는다(아니면 닫지 말고 토큰을 요청한다)',
    ),
    (
        '(테일넷 주소로 닫을 때 `"review":true` 를 넣는 경우, `--auth local` 의 헤더 없는 curl)는 답글 본문에 '
        '`"reopen":false` 를 넣는다',
        "('요청자:' 줄의 신원 출처가 테일넷 헤더·프록시 헤더·로컬 소유자)는 그 사람이 내가 일하는 사용자일 때만 "
        '답글을 달고 본문에 `"reopen":false` 를 넣는다',
    ),
)


def as_before_requester_line(md: str) -> str:
    """pins.md as a release before ADR-0056 rendered the same state: its one requester line dropped and the two guidance
    clauses ADR-0056 rewrote put back as they were (REWRITTEN_CLAUSES); fails unless there is exactly one requester line."""
    out = without_requester(md)
    for before, now in REWRITTEN_CLAUSES:
        out = out.replace(now, before)
    return out


def without_requester(md: str) -> str:
    """pins.md without its one requester line (docs/adr/0056-pins-md-requester-line.md), to compare it with a release
    that has none; fails unless the text has exactly one line starting with '요청자: '."""
    lines = md.split("\n")
    kept = [ln for ln in lines if not ln.startswith("요청자: ")]
    if len(lines) - len(kept) != 1:
        raise AssertionError("expected exactly one requester line, got %d" % (len(lines) - len(kept)))
    return "\n".join(kept)


# ---------------------------------------------------------------- a git repository with pin-scoped commits (v0.3)

# The manuscript ScopedRepo commits first (three paragraphs, a pin each), and the version its fix commit writes.
REPO_OLD = """\\documentclass{article}
\\begin{document}
\\section{Intro}
Alpha paragraph talks about apples.

Filler one.
Filler two.
Filler three.
Filler four.

Beta paragraph talks about bananas.

Filler five.
Filler six.
Filler seven.
Filler eight.

Gamma paragraph talks about cherries.
\\end{document}
"""
# One commit touching three pins: alpha grows by a line (shifting everything below by +1), beta is rewritten, gamma is deleted.
REPO_NEW = (
    REPO_OLD.replace(
        "Alpha paragraph talks about apples.\n",
        "Alpha paragraph talks about apples and pears.\nA second alpha sentence.\n",
    )
    .replace("Beta paragraph talks about bananas.", "Beta paragraph talks about blueberries.")
    .replace("Gamma paragraph talks about cherries.\n", "")
)


class ScopedRepo(AccessBase):
    """A git repo whose second commit fixes three pins at once (alpha: recorded `changes`; beta and gamma: inferred),
    and a third commit that belongs entirely to a fourth pin."""

    def setUp(self):
        """Build the repository: first commit, three pins, the fix commit closing them, a fourth pin and its commit."""
        super().setUp()
        if not shutil.which("git"):
            self.skipTest("git not available")
        self.repo = self.src.parent
        self.main.write_text(REPO_OLD, encoding="utf-8")
        self.git("init", "--quiet")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "T")
        self.commit("first")
        self.p1 = self.add(lo=4, hi=4, note="alpha")
        self.p2 = self.add(lo=11, hi=11, note="beta")
        self.p3 = self.add(lo=18, hi=18, note="gamma")
        self.write(REPO_NEW)
        self.fix = self.commit("fix three pins")
        self.call(
            "POST",
            "/api/pins/%d/close" % self.p1,
            {"ref": self.fix[:8], "changes": [{"file": "main.tex", "lo": 4, "hi": 5}]},
        )
        self.call("POST", "/api/pins/%d/close" % self.p2, {"ref": self.fix[:8]})
        self.call("POST", "/api/pins/%d/close" % self.p3, {"ref": self.fix[:8]})
        self.p4 = self.add(lo=8, hi=8, note="filler")
        self.write(REPO_NEW.replace("Filler two.", "Filler two, reworded."))
        self.solo = self.commit("fix the filler pin")
        self.call("POST", "/api/pins/%d/close" % self.p4, {"ref": self.solo[:8]})

    def git(self, *args):
        """Run git in the repository; returns its stdout (a failure raises)."""
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout

    def write(self, text):
        """Write main.tex with an mtime 5 s ahead, so the server sees the file as changed."""
        self.main.write_text(text, encoding="utf-8")
        t = time.time() + 5
        os.utime(self.main, (t, t))

    def commit(self, msg):
        """Commit the manuscript folder; returns the new commit hash."""
        self.git("add", "ms")
        self.git("commit", "--quiet", "-m", msg)
        return self.git("rev-parse", "HEAD").strip()

    def diff(self, commit, pin=None):
        """GET /api/revision-diff for commit (scoped to pin when given) -> (status, body)."""
        q = "/api/revision-diff?commit=%s" % commit + ("&pin=%s" % pin if pin is not None else "")
        return self.call("GET", q)

    def diff_ok(self, commit, pin=None):
        """The body of a revision-diff request that must succeed. A failure shows the server's answer; a 500 used to
        surface only as KeyError: 'scope'."""
        code, d = self.diff(commit, pin)
        self.assertEqual(code, 200, d)
        return d


# ---------------------------------------------------------------- a manuscript moved between two server runs (v0.3.2)

# The manuscript MovedManuscriptBase moves: main.tex \input's sections/x.tex (20 numbered lines, two of them comments)
# and sections/long.tex (one line over 600 characters).
MOVED_MAIN = (
    "\\documentclass{article}\n\\begin{document}\n\\input{sections/x}\n\\input{sections/long}\n\\end{document}\n"
)
MOVED_X_LINES = [
    "%% line %d" % i if i in (1, 2) else "Sentence number %d about topic%d." % (i, i) for i in range(1, 21)
]
MOVED_X = "\n".join(MOVED_X_LINES) + "\n"
MOVED_LONG = "Long line " + "word " * 150 + "\n"  # one line over 600 characters (the «…» quote rule)


class MovedManuscriptBase(AccessBase):
    """A manuscript with \\input'ed sections at <tmp>/paper-a, pins placed there, then the folder renamed to paper-b."""

    def setUp(self):
        """Write the manuscript at paper-a, add a current pin, a legacy pin and a quoted legacy pin there."""
        super().setUp()
        root = Path(self.tmp.name)
        self.a, self.b = root / "paper-a", root / "paper-b"
        (self.a / "sections").mkdir(parents=True)
        (self.a / "main.tex").write_text(MOVED_MAIN, encoding="utf-8")
        (self.a / "sections" / "x.tex").write_text(MOVED_X, encoding="utf-8")
        (self.a / "sections" / "long.tex").write_text(MOVED_LONG, encoding="utf-8")
        self.use_root(self.a)
        self.p_new = self.pin_at("sections/x.tex", 5, 6)
        self.p_old = self.pin_at("sections/x.tex", 10, 11)
        self.p_quote = add_pin(
            {
                "file": str(self.a / "sections" / "long.tex"),
                "lo": 1,
                "hi": 1,
                "scope": "raw",
                "quote": "Long line word word",
                "note": "q",
            },
            dict(LOCAL_ACTOR),
        ).record["id"]
        self.make_legacy(self.p_old, self.p_quote)  # as 0.3.0 wrote them: no file_rel

    def use_root(self, root: Path):
        """Point the server at a manuscript root, as `limn serve --manuscript <root>` would."""
        set_config(src=root, main=root / "main.tex")

    def pin_at(self, rel, lo, hi, note="n"):
        """Add a line pin on the manuscript file rel (relative to the current root); returns its id."""
        return add_pin({"file": str(ps.APP.C.src / rel), "lo": lo, "hi": hi, "note": note}, dict(LOCAL_ACTOR)).record[
            "id"
        ]

    def stored(self):
        """The stored records of pins.jsonl by id, as read from disk."""
        return {r["id"]: r for r in records(ps.APP.read_pins()[0])}

    def rewrite(self, fn):
        """Edit pins.jsonl directly (a state written by another version, or by hand). The records are read as a writer
        reads them (pin_store()): fn may change a nested value in place, and the pins a read-only reader hands out are
        shared with every later reader."""
        rows = records(ps.APP.pin_store().read_pins()[0])
        fn(rows)
        ps.APP.C.pins_jsonl.write_text(dump_jsonl(rows), encoding="utf-8")

    def make_legacy(self, *ids):
        """Drop file_rel from these pins' stored records, as 0.3.0 wrote them."""
        self.rewrite(lambda rows: [r.pop("file_rel", None) for r in rows if r["id"] in ids])

    def move(self):
        """Stop, rename the checkout, start again on the new path (the handler has no state beyond C and the files)."""
        os.rename(self.a, self.b)
        self.use_root(self.b)

    def api_pins(self):
        """GET /api/pins as a dict by id; fails the test unless it is a 200."""
        code, rows = self.call("GET", "/api/pins")
        self.assertEqual(code, 200, rows)
        return {r["id"]: r for r in rows}

    def pins_md(self):
        """GET /pins.md; fails the test unless it is a 200."""
        code, md = self.call("GET", "/pins.md")
        self.assertEqual(code, 200)
        return md
