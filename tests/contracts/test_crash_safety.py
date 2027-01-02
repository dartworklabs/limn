"""What a person was told is saved is there after the machine fails at any point (domain.md, 저장소 안전성).

Every operation that changes the state folder runs once on a disk that forgets (tests/support/helpers_crash.py). For
every folder a loss of power or a kill can leave at any point of it, a new run is started, and what it shows must be
the state before the operation or the one after it, never a mixture, and the one after it once the person had the
answer. The whole measure, with every system call and real kills, is a tool outside this repository; this is the part
that is quick enough to run every time.

Run: uv run pytest -q tests/contracts/test_crash_safety.py
"""

import contextlib
import errno
import io
import itertools
import json
import shutil
import sys
import unittest
from collections.abc import Callable

from helpers import ApplicationFixture, ps
from helpers_access import ALICE, CLEAR_BODY, AccessBase, member_add, token_create, token_revoke
from helpers_crash import REFUSALS, Disk, Tree, lay_out, tree_of

SAVES = {
    "a new pin": ("POST", "/api/pin", {"lo": 4, "hi": 5, "page": 1, "note": "new"}),
    "a reply": ("POST", "/api/pins/1/reply", {"text": "new"}),
    "an edited note": ("POST", "/api/pins/1/edit", {"note": "new", "base_rev": 0}),
    "an assignee": ("POST", "/api/pins/1/edit", {"assignee": "bob@example.com", "base_rev": 0}),
    "a claim": ("POST", "/api/pins/1/claim", {}),
    "a close": ("POST", "/api/pins/1/close", {"reply": "done", "review": True}),
    "a confirmation": ("POST", "/api/pins/2/confirm", {}),
    "a reopening": ("POST", "/api/pins/2/reopen", {"reason": "new"}),
    "a drop": ("POST", "/api/pins/1/drop", {}),
    "a restore": ("POST", "/api/pins/3/restore", {}),
    "a purge": ("POST", "/api/pins/3/purge", {}),
    "a cleared list": ("POST", "/api/clear", CLEAR_BODY),
}


@unittest.skipIf(sys.platform == "darwin", "runs on Linux so far: the state is written by the same calls on macOS")
class CrashSafety(AccessBase):
    """Pin 1 is open, 2 waits for review and 3 is in the Trash; Alice owns the instance and Bob edits."""

    def setUp(self):
        """Make the state before, whole on the disk."""
        super().setUp()
        self.state = ps.APP.C.state
        self.set_people(
            [
                {"login": "alice@example.com", "name": "Alice", "role": "owner"},
                {"login": "bob@example.com", "name": "Bob", "role": "editor"},
            ]
        )
        for _ in range(3):
            self.pin_id(ALICE)
        self.done("POST", "/api/pins/2/close", {"reply": "done", "review": True})
        self.done("POST", "/api/pins/3/drop", {})
        token_create(self.state, "first")
        self.start()
        self.before = tree_of(self.state)
        self.shown: dict[frozenset[tuple[str, bytes]], dict[str, object]] = {}
        self.ends: dict[str, Tree] = {}

    def done(self, method: str, path: str, body: dict[str, object]) -> bool:
        """Send Alice's request; whether she was told that it is done."""
        if path == "/api/pin":
            body = {"file": str(self.main), **body}
        code, answer = self.call(method, path, body, ALICE)
        return code == 200 and answer.get("ok") is not False

    def start(self) -> None:
        """A new run on the state folder, as far as its pins go: the pass of a start, without a build."""
        ps.APP = ApplicationFixture(ps.APP.C, ps.new_runtime(ps.APP.RT.viewer))
        ps.Handler.app = ps.APP.web
        ps.APP.set_docs(None)
        ps.APP.init_seq()
        ps.APP.assembly.pins.startup.maintain()

    def put(self, tree: Tree) -> None:
        """Make tree the whole state folder."""
        shutil.rmtree(self.state)
        self.state.mkdir()
        lay_out(tree, self.state)

    def found(self, tree: Tree) -> dict[str, object]:
        """What people see after a start on tree, and the names of the tokens that let an agent in."""
        key = frozenset(tree.items())
        if key not in self.shown:
            self.put(tree)
            self.start()
            live = self.call("GET", "/api/pins?all=1", headers=ALICE)[1]
            trash = self.call("GET", "/api/pins/dropped", headers=ALICE)[1]
            people = json.loads((self.state / "people.json").read_text(encoding="utf-8"))["people"]
            tokens = json.loads((self.state / "tokens.json").read_text(encoding="utf-8"))["tokens"]
            listed = (self.state / "pins.md").read_text(encoding="utf-8")
            self.shown[key] = {
                "pins": [
                    (p["id"], p["note"], p["state"], p.get("assignee"), "claimed_by" in p)
                    + tuple(m["text"] for m in p.get("thread", ()))
                    for p in live
                ],
                "trash": [p["id"] for p in trash["dropped"]],
                "listed": ["\n| %d" % p["id"] in listed for p in live if p["state"] == "open"],
                "roles": [(p["login"], p.get("role")) for p in people],
                "tokens": [(t["name"], bool(t.get("revoked_at"))) for t in tokens],
            }
        return self.shown[key]

    def operations(self) -> dict[str, Callable[[], bool]]:
        """Every operation by name, each giving whether the person was told that it is done."""

        def step(work: Callable[[], object]) -> Callable[[], bool]:
            """A command: it told so unless it ended with an error."""
            return lambda: work() is not None

        return {
            **{name: (lambda request=request: self.done(*request)) for name, request in SAVES.items()},
            "a new member": step(lambda: member_add(self.state, "carol@example.com")),
            "a new token": step(lambda: token_create(self.state, "second")),
            "a withdrawn token": step(lambda: token_revoke(self.state, "first")),
        }

    def test_a_loss_of_power_leaves_the_state_before_or_after_and_never_takes_back_what_was_told(self):
        """At every point of every operation, for every set of changes that the disk may not have kept."""
        for name, operation in self.operations().items():
            with self.subTest(name):
                self.put(self.before)
                self.start()
                disk = Disk(self.state)
                with disk.watching():
                    self.assertTrue(operation(), "the operation itself")
                ended = tree_of(self.state)
                before, after = self.found(self.before), self.found(ended)
                self.assertNotEqual(before, after)
                for told, tree in disk.states():
                    self.assertIn(self.found(tree), (after,) if told else (before, after), sorted(tree))

    def test_a_line_that_cannot_be_read_is_never_lost_by_the_write_that_drops_it(self):
        """The original bytes of a damaged pins.jsonl are in a .bak copy before any state in which the file lacks them."""
        broken = b'{"id": 9, "note": "cut in ha'
        self.before["pins.jsonl"] += broken + b"\n"
        self.put(self.before)
        disk = Disk(self.state)
        with disk.watching(), contextlib.redirect_stderr(io.StringIO()):
            self.assertTrue(self.done(*SAVES["a reply"]))
        kept = [any(broken in content for content in tree.values()) for _, tree in disk.states()]
        self.assertEqual(kept, [True] * len(kept))

    def test_an_error_means_that_nothing_changed_and_the_same_request_again_does_it_once(self):
        """Every call that a full or failing disk can refuse, refused once. The one error that leaves the change in
        place is that of the flush after it: nobody can say then whether it lasts, and nobody is told that it does."""
        for name, operation in self.operations().items():
            for code in REFUSALS:
                for number in itertools.count():
                    self.put(self.before)
                    self.start()
                    disk = Disk(self.state, fail=(number, code))
                    with disk.watching(), contextlib.redirect_stderr(io.StringIO()):
                        try:
                            told = operation()
                        except OSError:
                            told = False
                    if not disk.failed:
                        break
                    with self.subTest(name, call=number, kind=disk.failed, error=errno.errorcode[code]):
                        ended = tree_of(self.state)
                        self.start()
                        again = told or disk.failed == "folder" or operation()
                        done = tree_of(self.state)
                        after = self.after(name, operation)
                        if disk.failed == "folder" and not told:
                            self.assertIn(self.found(ended), (self.found(self.before), after))
                        else:
                            self.assertEqual(self.found(ended), after if told else self.found(self.before))
                            self.assertTrue(again)
                            self.assertEqual(numberless(self.found(done)), numberless(after))

    def after(self, name: str, operation: Callable[[], bool]) -> dict[str, object]:
        """What people see after the operation of this name on a disk without a fault."""
        if name not in self.ends:
            self.put(self.before)
            self.start()
            self.assertTrue(operation(), "the operation itself")
            self.ends[name] = tree_of(self.state)
        return self.found(self.ends[name])


def numberless(shown: dict[str, object]) -> dict[str, object]:
    """shown without the numbers of its pins: a number that a failed request took is not given again."""
    return {**shown, "pins": [pin[1:] for pin in shown["pins"]]}
