"""`limn serve --home`: a paper server as its home starts it. The launch file decides where it listens and who people are;
nothing else may, and the server ends with its home."""

import contextlib
import http.client
import json
import os
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from unittest import mock

from limn import server
from limn.platform import files
from limn.runtime import home_start, startup
from limn.runtime.args import ServeOptions
from limn.runtime.home_launch import HomeLaunch
from limn.security.access import home_headers, token_hash
from limn.security.access_store import access_text

from helpers import DEFAULT_ACCESS, ROOT
from helpers_docker import fake_docker

KEY = "k" * 43
ALICE = {"login": "alice@example.com", "name": "앨리스 Kim"}
TOKEN = "limn_" + "a" * 43
ELSEWHERE = "limn_" + "b" * 43
MADE_BY_ALICE = "limn_" + "c" * 43
MADE_BY_BOB = "limn_" + "d" * 43


def launch_for(folder: Path, **over: object) -> HomeLaunch:
    """A launch of paper `heat-pump` with its files in folder."""
    given: dict[str, object] = {
        "paper": "heat-pump",
        "key": KEY,
        "socket": folder / "run" / "p.sock",
        "access": folder / "access",
        "port": 18311,
        "provider": "tailscale",
        "public_hosts": (("limn.example.com", 8443),),
        "pull_branch": None,
        "turns_folder": folder / "turns",
        "turns": 2,
    }
    return HomeLaunch(**{**given, **over})


class UnixConnection(http.client.HTTPConnection):
    """An HTTP connection over the unix socket at path."""

    def __init__(self, path: Path):
        """Connect to path when the first request is sent."""
        super().__init__("127.0.0.1", timeout=10)
        self._path = str(path)

    def connect(self) -> None:
        """Open the socket."""
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(10)
        self.sock.connect(self._path)


class LaunchFile(unittest.TestCase):
    """The launch file and the command line beside it."""

    def setUp(self) -> None:
        """A folder of its own."""
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.folder = Path(held.name)
        self.file = self.folder / "launch.json"

    def options(self, **over: object) -> ServeOptions:
        """The command line a home gives, with over replacing options."""
        options = ServeOptions("figure")
        options.manuscript, options.home, options.state_dir = "/m", str(self.file), str(self.folder / "state")
        for name, value in over.items():
            setattr(options, name, value)
        return options

    def test_what_is_written_is_what_is_read(self) -> None:
        """Every field survives the file, a host with its port and a name in any script among them."""
        for launch in (launch_for(self.folder), launch_for(self.folder, pull_branch="원고/main", public_hosts=())):
            self.file.write_text(launch.text(), encoding="utf-8")
            self.assertEqual(home_start.read_launch(self.file), launch)

    def test_an_incomplete_or_newer_launch_file_starts_nothing(self) -> None:
        """A file that misses a field, has another version or is no JSON is refused: nothing is guessed."""
        whole = json.loads(launch_for(self.folder).text())
        broken = [{k: v for k, v in whole.items() if k != name} for name in whole]
        broken += [dict(whole, schema="limn-launch/2"), dict(whole, provider="home"), dict(whole, port=0)]
        for text in ["", "[]", "{", *(json.dumps(one) for one in broken)]:
            with self.subTest(text=text[:60]):
                self.file.write_text(text, encoding="utf-8")
                self.assertIsInstance(home_start.read_launch(self.file), startup.StartupRefused)
        self.assertIsInstance(home_start.read_launch(self.folder / "absent"), startup.StartupRefused)

    def test_an_option_the_home_decides_is_refused(self) -> None:
        """Half a home is no home: an option about who gets in or where it listens, and every way to run a manuscript's
        code outside a container, stops the start."""
        self.file.write_text(launch_for(self.folder).text(), encoding="utf-8")
        unset = ServeOptions("figure")
        self.assertIsInstance(home_start.home_launch(self.options(), unset), HomeLaunch)
        refused: list[dict[str, object]] = [
            {"port": 18300},
            {"bind": "0.0.0.0"},
            {"auth": "local"},
            {"tex": "host"},
            {"doc_build": ["fig=make"]},
            {"no_origin_check": True},
            {"allow": "alice@example.com"},
            {"agent_loopback": True},
            {"i_know_this_is_insecure": True},
            {"state_dir": None},
        ]
        for over in refused:
            with self.subTest(over=over):
                self.assertIsInstance(home_start.home_launch(self.options(**over), unset), startup.StartupRefused)

    def test_a_server_of_its_own_is_as_before(self) -> None:
        """Without --home nothing of it applies."""
        unset = ServeOptions("figure")
        with mock.patch.object(home_start, "end_with_home", side_effect=AssertionError):
            way = home_start.way_in(self.options(home=None, auth="local"), unset)
        self.assertIsInstance(way, home_start.WayIn)
        self.assertEqual((way.home, way.access.auth), (None, "local"))


class Started(unittest.TestCase):
    """One paper server in a process of its own, as a home starts it."""

    process: subprocess.Popen[str]

    @classmethod
    def setUpClass(cls) -> None:
        """Start the server over a one-file manuscript, nothing built."""
        held = tempfile.TemporaryDirectory()
        cls.addClassCleanup(held.cleanup)
        cls.folder = Path(held.name).resolve()
        for name in ("run", "access", "m", "state"):
            (cls.folder / name).mkdir(mode=0o700)
        (cls.folder / "m" / "paper.typ").write_text("= Heat pumps\n\nText.\n", encoding="utf-8")
        cls.launch = launch_for(cls.folder)
        (cls.folder / "launch.json").write_text(cls.launch.text(), encoding="utf-8")
        people = [dict(ALICE, role="owner"), {"login": "bob@example.com", "name": "Bob", "role": "viewer"}]
        (cls.folder / "access" / "people.json").write_text(json.dumps({"people": people}), encoding="utf-8")
        tokens: list[dict[str, str]] = [
            {"id": "1", "name": "server", "hash": token_hash(TOKEN)},
            {"id": "2", "name": "old", "hash": token_hash(ELSEWHERE), "paper": "other"},
            {
                "id": "3",
                "name": "a",
                "hash": token_hash(MADE_BY_ALICE),
                "owner": "alice@example.com",
                "device": "laptop",
            },
            {"id": "4", "name": "b", "hash": token_hash(MADE_BY_BOB), "owner": "bob@example.com", "device": "laptop"},
        ]
        (cls.folder / "access" / "tokens.json").write_text(json.dumps({"tokens": tokens}), encoding="utf-8")
        listed = access_text(True, "2027-01-01 09:00:00", "alice@example.com")
        (cls.folder / "access" / "access.json").write_text(listed, encoding="utf-8")
        cls.process = cls.start()
        cls.addClassCleanup(cls.stop)

    @classmethod
    def start(cls) -> "subprocess.Popen[str]":
        """Start the server and wait until it listens."""
        tools = cls.folder / "bin"
        if not tools.exists():
            tools.mkdir()
            fake_docker(tools, "sha256:tools", cls.folder / "docker.log")  # nothing is built here
        command = [sys.executable, "-m", "limn", "serve", "--home", str(cls.folder / "launch.json"), "--no-build"]
        command += ["--manuscript", str(cls.folder / "m"), "--state-dir", str(cls.folder / "state")]
        cls.log = (cls.folder / "log").open("w+")
        until = time.monotonic() + 30
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=cls.log,
            stderr=subprocess.STDOUT,
            text=True,
            env=dict(os.environ, PYTHONPATH=str(ROOT / "src"), PATH="%s:%s" % (tools, os.environ["PATH"])),
        )
        while not cls.listens():
            if process.poll() is not None or time.monotonic() > until:
                raise AssertionError((cls.folder / "log").read_text())
            time.sleep(0.02)
        return process

    @classmethod
    def listens(cls) -> bool:
        """Whether the server takes a connection."""
        with socket.socket(socket.AF_UNIX) as probe:
            return probe.connect_ex(str(cls.launch.socket)) == 0

    @classmethod
    def stop(cls) -> None:
        """End what a test left running."""
        if cls.process.poll() is None:
            cls.process.kill()
        cls.process.communicate()
        cls.log.close()

    def call(
        self, method: str, path: str, headers: Mapping[str, str] | None = None, body: object = None
    ) -> tuple[int, str]:
        """One request to the server over its socket."""
        connection = UnixConnection(self.launch.socket)
        sent = dict(headers or {})
        data = None if body is None else json.dumps(body)
        if data is not None:
            sent["Content-Type"] = "application/json"
        try:
            connection.request(method, path, data, sent)
            answer = connection.getresponse()
            return answer.status, answer.read().decode()
        finally:
            connection.close()


class PaperServer(Started):
    """What a paper server answers under its home."""

    def test_people_are_who_the_home_says_and_nobody_without_it(self) -> None:
        """A person's name arrives whole in any script; a request that states nobody, or states someone in the headers
        of a server on its own, is nobody's; someone not on the list stays outside."""
        code, body = self.call("GET", "/api/meta", home_headers(ALICE))
        self.assertEqual((code, json.loads(body)["me"]["name"]), (200, "앨리스 Kim"), body[:300])
        self.assertEqual(self.call("GET", "/api/meta")[0], 401)
        self.assertEqual(self.call("GET", "/api/meta", {"Tailscale-User-Login": "alice@example.com"})[0], 401)
        self.assertEqual(self.call("GET", "/api/meta", home_headers({"login": "eve@example.com", "name": "E"}))[0], 403)
        twice = UnixConnection(self.launch.socket)
        twice.putrequest("GET", "/api/meta")
        for login in ("bob@example.com", "alice@example.com"):
            twice.putheader("X-Limn-Login", login)
        twice.endheaders()
        self.assertEqual(twice.getresponse().status, 400)
        twice.close()

    def test_a_token_is_good_for_its_paper_and_while_its_maker_may_change_pins(self) -> None:
        """The server's own token and that of a person who may edit work; one of another paper and a viewer's do not."""
        asked = {
            name: self.call("GET", "/api/pins", {"Authorization": "Bearer " + token})[0]
            for name, token in (("own", TOKEN), ("paper", ELSEWHERE), ("alice", MADE_BY_ALICE), ("bob", MADE_BY_BOB))
        }
        self.assertEqual(asked, {"own": 200, "paper": 401, "alice": 200, "bob": 401})

    def test_who_may_not_see_the_paper_finds_nothing_here_either(self) -> None:
        """The paper's own server judges as the home does, on the next request, and names nobody who would not see it. A
        token nobody stands for, good for every paper, is no way around it."""
        file = self.folder / "access" / "readers.json"
        bob = home_headers({"login": "bob@example.com", "name": "Bob"})
        self.assertEqual(self.call("GET", "/api/meta", bob)[0], 200)
        self.assertIn("bob@example.com", self.call("GET", "/api/people", home_headers(ALICE))[1])
        try:
            for text in (
                json.dumps({"version": 1, "groups": [], "papers": {"heat-pump": {"people": [], "groups": []}}}),
                "{",  # a file nobody can read leaves the paper to its owners
            ):
                file.write_text(text, encoding="utf-8")
                for path in ("/", "/api/meta", "/api/pins", "/pins.md", "/nowhere"):
                    code, body = self.call("GET", path, bob)
                    self.assertEqual((code, json.loads(body)["reason"]), (404, "no_such_paper"), path)
                    self.assertNotIn("Heat pumps", body)
                asked = {token: {"Authorization": "Bearer " + token} for token in (TOKEN, MADE_BY_ALICE)}
                self.assertEqual(self.call("GET", "/api/pins", asked[TOKEN])[0], 404)
                self.assertEqual(self.call("GET", "/api/pins", asked[MADE_BY_ALICE])[0], 200)
                self.assertNotIn("bob@example.com", self.call("GET", "/api/people", home_headers(ALICE))[1])
                pin = {
                    "file": "paper.typ",
                    "lo": 1,
                    "hi": 1,
                    "page": 1,
                    "note": "@Bob look",
                    "assignee": "bob@example.com",
                }
                code, body = self.call("POST", "/api/pin", home_headers(ALICE), pin)
                self.assertEqual((code, json.loads(body)["reason"]), (400, "unknown_assignee"))
                del pin["assignee"]
                made = json.loads(self.call("POST", "/api/pin", home_headers(ALICE), pin)[1])["id"]
                answer = {"text": "@Bob here", "mentions": ["bob@example.com"]}
                self.assertEqual(self.call("POST", "/api/pins/%d/reply" % made, home_headers(ALICE), answer)[0], 200)
                events = self.folder / "state" / "events.jsonl"
                self.assertNotIn("bob@example.com", events.read_text("utf-8") if events.exists() else "")
        finally:
            file.unlink()
        self.assertEqual(self.call("GET", "/api/meta", bob)[0], 200)

    def test_a_manuscript_that_a_link_leads_away_answers_nothing(self) -> None:
        """The link could show another paper's files, which this server's account can read. Who may not see the paper is
        still told that there is none."""
        secret, main = self.folder / "secret", self.folder / "m" / "paper.typ"
        secret.mkdir()
        (secret / "paper.typ").write_text("= Another paper\n", encoding="utf-8")
        whole = self.folder / "m"
        for place in (main, whole):
            place.rename(self.folder / "was")
            place.symlink_to(secret / "paper.typ" if place == main else secret)
            try:
                for path in ("/", "/api/meta", "/api/source?file=paper.typ", "/pins.md"):
                    code, body = self.call("GET", path, home_headers(ALICE))
                    self.assertEqual((code, json.loads(body)["reason"]), (503, "manuscript_strays"), path)
                self.assertEqual(self.call("POST", "/api/rebuild", home_headers(ALICE), {})[0], 503)
                self.assertEqual(
                    self.call("GET", "/api/meta", home_headers({"login": "eve@example.com", "name": "E"}))[0], 403
                )
            finally:
                place.unlink()
                (self.folder / "was").rename(place)
        self.assertEqual(self.call("GET", "/api/meta", home_headers(ALICE))[0], 200)

    def test_the_pins_of_a_manuscript_that_was_led_away_stay_as_they_are(self) -> None:
        """The upkeep looks for a pin's words by itself, with nobody asking. What it finds in another paper would be kept
        in the pin and shown once the link is gone."""
        whole, secret = self.folder / "m", self.folder / "secret2"
        secret.mkdir()
        (secret / "paper.typ").write_text("= Heat pumps\n\nNew first line.\n\nText of a secret.\n", encoding="utf-8")
        pin = {"file": "paper.typ", "lo": 3, "hi": 3, "page": 1, "note": "stay"}
        self.assertEqual(self.call("POST", "/api/pin", home_headers(ALICE), pin)[0], 200)
        time.sleep(2.5)  # the upkeep has looked at the pin once
        pins, listing = self.folder / "state" / "pins.jsonl", self.folder / "state" / "pins.md"
        before = pins.read_text(encoding="utf-8")
        whole.rename(self.folder / "was")
        whole.symlink_to(secret)
        try:
            time.sleep(5)
            self.assertEqual(pins.read_text(encoding="utf-8"), before)
            self.assertNotIn("secret", listing.read_text(encoding="utf-8"))
        finally:
            whole.unlink()
            (self.folder / "was").rename(whole)
        self.assertEqual(self.call("GET", "/api/pins", home_headers(ALICE))[0], 200)
        self.assertNotIn("secret", pins.read_text(encoding="utf-8"))

    def test_an_agent_is_named_by_its_person_and_its_machine(self) -> None:
        """A pin made with a connected person's token says whose agent made it."""
        pin = {"file": "paper.typ", "lo": 1, "hi": 1, "page": 1, "note": "n"}
        code, body = self.call("POST", "/api/pin", {"Authorization": "Bearer " + MADE_BY_ALICE}, pin)
        self.assertEqual(code, 200, body)
        text = (self.folder / "state" / "pins.jsonl").read_text(encoding="utf-8")
        self.assertIn("alice의 에이전트 (laptop)", text)

    def test_pins_md_gives_the_papers_own_address(self) -> None:
        """An agent's next request goes to this paper: through the address it asked at, or this machine's home."""
        agent = {"Authorization": "Bearer " + TOKEN}
        self.assertIn("http://127.0.0.1:18311/p/heat-pump/api/", self.call("GET", "/pins.md", agent)[1])
        remote = self.call("GET", "/pins.md", dict(agent, Host="limn.example.ts.net"))[1]
        self.assertIn("https://limn.example.ts.net/p/heat-pump/api/", remote)

    def test_the_homes_own_calls_need_the_launchs_key(self) -> None:
        """The summary and the copy are not there for anyone who shows no key, a person or not."""
        for headers in ({}, {"X-Limn-Home-Key": "x"}, home_headers(ALICE)):
            self.assertEqual(self.call("GET", "/_home/summary", headers)[0], 404)
            self.assertEqual(self.call("POST", "/_home/snapshot", headers, {"to": "/nowhere"})[0], 404)
        code, body = self.call("GET", "/_home/summary", {"X-Limn-Home-Key": KEY})
        self.assertEqual(code, 200, body)
        self.assertLessEqual(
            {"open", "review", "cover", "building", "last_build", "sync", "updated", "by"}, set(json.loads(body))
        )

    def test_the_copy_holds_the_pins_and_no_build(self) -> None:
        """What the backup keeps of a paper is private, and has no lock file and no page image."""
        (self.folder / "state" / "pages-1").mkdir(exist_ok=True)
        (self.folder / "state" / "pages-1" / "p-1.png").write_bytes(b"x")
        pin = {"file": "paper.typ", "lo": 3, "hi": 3, "page": 1, "note": "kept"}
        self.assertEqual(self.call("POST", "/api/pin", home_headers(ALICE), pin)[0], 200)
        to = self.folder / "copy"
        code, body = self.call("POST", "/_home/snapshot", {"X-Limn-Home-Key": KEY}, {"to": str(to)})
        self.assertEqual(code, 200, body)
        state = self.folder / "state"
        self.assertEqual((to / "pins.jsonl").read_bytes(), (state / "pins.jsonl").read_bytes())
        self.assertEqual(stat.S_IMODE(to.stat().st_mode), 0o700)
        names = {path.name for path in to.rglob("*")}
        self.assertFalse({name for name in names if name.endswith(".lock") or name.startswith("pages-")}, names)

    def test_people_and_their_changes_are_kept_with_the_home(self) -> None:
        """A member change goes to the shared people, its record beside them, and management cannot be turned off."""
        change = {"login": "carol@example.com", "role": "editor"}
        code, body = self.call("POST", "/api/members/add", home_headers(ALICE), change)
        self.assertEqual(code, 200, body)
        self.assertIn("carol", (self.folder / "access" / "people.json").read_text(encoding="utf-8"))
        self.assertIn("carol", (self.folder / "access" / "audit.jsonl").read_text(encoding="utf-8"))
        self.assertFalse((self.folder / "state" / "people.json").exists())
        seen = json.loads(self.call("GET", "/api/access", home_headers(ALICE))[1])
        self.assertTrue(seen["managed"])
        self.assertNotIn("off_preview", seen)
        off = {"managed": False, "confirm": "manage access from the viewer"}
        code, body = self.call("POST", "/api/access/managed", home_headers(ALICE), off)
        self.assertEqual((code, json.loads(body).get("reason")), (409, "always_managed"))

    def test_the_socket_is_this_accounts_alone(self) -> None:
        """Nobody else on the machine can state a person to it."""
        self.assertEqual(stat.S_IMODE(self.launch.socket.stat().st_mode), 0o600)


class WhereThePaperIs(Started):
    """A server of a home settles at its start where the manuscript is, and reads no other place."""

    def test_a_manuscript_that_is_a_link_by_now_starts_no_server(self) -> None:
        """The home looked before it started the server. What came in between is not followed."""
        other = self.folder / "other"
        (self.folder / "m").rename(other)
        (self.folder / "m").symlink_to(other)
        self.stop()
        with self.assertRaisesRegex(AssertionError, "leads elsewhere"):
            self.start()

    def started(self, *steps: str, documents: Sequence[str] = ()) -> tuple[bool, set[Path]]:
        """Whether the start goes on to the first writing when a link to another paper is there during the named steps and
        gone after each, and the folders that were settled."""
        place, other = self.folder / "own", self.folder / "another"
        for folder in (place, other):
            (folder / "sub").mkdir(parents=True, exist_ok=True)
            for name in ("main.tex", "sub/notes.md"):
                (folder / name).write_text("\\documentclass{article}\n", encoding="utf-8")

        def led(step: str) -> Callable[..., object]:
            """The step, with the link there while it runs."""
            real: Callable[..., object] = getattr(server, step)

            def run(*args: object) -> object:
                """Put the link, take the step, and put the folder back."""
                place.rename(self.folder / "aside")
                place.symlink_to(other)
                try:
                    return real(*args)
                finally:
                    place.unlink()
                    (self.folder / "aside").rename(place)

            return run

        argv = ["--manuscript", str(place), "--state-dir", str(self.folder / "state"), *documents]
        options = server.build_arg_parser().parse_args(argv, ServeOptions("figure"))
        with contextlib.ExitStack() as patches:
            held: set[Path] = patches.enter_context(mock.patch.object(files, "_held_roots", set[Path]()))
            for step in steps:
                patches.enter_context(mock.patch.object(server, step, led(step)))
            run = server.configure_run(options, DEFAULT_ACCESS, self.launch)
            if isinstance(run, startup.StartupRefused):
                return False, held
            app = mock.Mock(environment=mock.Mock(C=run.config, docs=[], confined=None))
            patches.enter_context(mock.patch.object(startup, "drop_unfinished_writes", side_effect=InterruptedError))
            try:
                refused = server.prepare(app, run.docs, True)
            except InterruptedError:
                return True, held
            self.assertIn("led elsewhere", str(refused))
            return False, held

    def test_a_link_that_stands_only_while_the_server_starts_starts_none(self) -> None:
        """Whoever may start the paper again can wait for a pull that brings the link. Before the documents are looked for,
        or when they are made, the other paper would be registered as this one."""
        several = ["--doc", "main=A:.::main.tex", "--doc", "b=B:sub/notes.md"]
        for documents, steps in (([], ["single_document"]), (several, ["pick_documents", "docs_of"])):
            self.assertEqual(self.started(documents=documents), (True, {self.folder / "own"}))
            for step in steps:
                with self.subTest(step=step):
                    self.assertFalse(self.started(step, documents=documents)[0])

    def test_the_repository_of_the_place_is_settled_before_anything_is_read(self) -> None:
        """For the pulls; a server of its own settles nothing."""
        (self.folder / "r" / ".git").mkdir(parents=True)
        root = self.folder / "r" / "paper"
        root.mkdir()
        document = mock.Mock(
            src=root, main=root / "paper.typ", write_fences=lambda: [], registered_in=lambda _root: True
        )
        for home in (None, self.launch):
            app = mock.Mock(environment=mock.Mock(C=mock.Mock(home=home, src=root), docs=[], confined=None))
            with (
                mock.patch.object(startup, "drop_unfinished_writes", side_effect=InterruptedError),
                self.assertRaises(InterruptedError),
            ):
                server.prepare(app, [document], True)
            confined = app.environment.confined
            if home is None:
                self.assertIsNone(confined)
            else:
                self.assertEqual((confined.repository, confined.manuscript), (self.folder / "r", root))
                self.assertEqual(confined.within, (root, root / "paper.typ"))


class TheHomesEnd(Started):
    """A home that is gone, killed or not, leaves no server behind."""

    def test_the_server_ends_when_the_homes_end_of_the_pipe_closes(self) -> None:
        """The state folder is free for the next start, and the socket a killed server left is no obstacle."""
        self.process.stdin.close()
        self.process.stdin = None
        self.assertIn(self.process.wait(timeout=15), (0, -signal.SIGTERM))
        type(self).process = self.start()
        self.assertEqual(self.call("GET", "/api/meta", home_headers(ALICE))[0], 200)
