"""The changes view on repositories that are not the usual one: other object names, a history git cannot read, a history
that is not all here, and a long one.

Every case makes its own small Git repository and asks the routes, as the viewer does.

Run: uv run pytest -q src/limn/revisions/tests/test_any_repository.py
"""

import shutil
import subprocess
from pathlib import Path

from limn.revisions import core as revisions

from helpers import ps
from helpers_access import AccessBase


class AnyRepository(AccessBase):
    """A manuscript folder in which each test makes the repository it is about."""

    def setUp(self):
        """No repository yet."""
        super().setUp()
        if not shutil.which("git"):
            self.skipTest("git not available")

    def git(self, *args: str, cwd: Path | None = None) -> str:
        """Run a fixture git command, in the manuscript folder unless told otherwise; its stdout, stripped."""
        done = subprocess.run(["git", *args], cwd=cwd or self.src, capture_output=True, text=True, check=True)
        return done.stdout.strip()

    def init(self, *options: str) -> None:
        """Make the manuscript folder a repository whose objects stay loose, one file each."""
        self.git("init", "-q", "-b", "main", *options)
        for name, value in (("user.name", "Alice"), ("user.email", "alice@example.com"), ("gc.auto", "0")):
            self.git("config", name, value)

    def commits(self, count: int) -> list[str]:
        """Commit count versions of main.tex, each with one more line; the commits, newest first."""
        made: list[str] = []
        for number in range(count):
            self.main.write_text(self.main.read_text(encoding="utf-8") + "%% edit %d\n" % number, encoding="utf-8")
            self.git("add", "main.tex")
            self.git("commit", "-qm", "edit %d" % number)
            made.insert(0, self.git("rev-parse", "HEAD"))
        return made


class Sha256Names(AnyRepository):
    """A repository made with --object-format=sha256, whose commit ids have 64 digits."""

    def setUp(self):
        """Four commits; the first pin is closed with the second newest, by the first digits of its id."""
        super().setUp()
        try:
            self.init("--object-format=sha256")
        except subprocess.CalledProcessError:
            self.skipTest("this git has no SHA-256 repositories")
        self.ids = self.commits(4)

    def test_the_history_and_its_pages_name_the_commits(self):
        """The list has every commit with its parents, and a page goes on after one of them."""
        code, listed = self.call("GET", "/api/revisions")
        self.assertEqual((code, listed["available"]), (200, True))
        self.assertEqual([row["id"] for row in listed["revisions"]], self.ids)
        self.assertEqual([row["parents"] for row in listed["revisions"]], [[old] for old in self.ids[1:]] + [[]])
        code, page = self.call("GET", "/api/revisions?limit=1&before=" + self.ids[1])
        self.assertEqual((code, [row["id"] for row in page["revisions"]], page["more"]), (200, [self.ids[2]], True))
        code, refused = self.call("GET", "/api/revisions?before=" + self.ids[1][:-1])
        self.assertEqual((code, refused.get("reason")), (400, "bad_commit"))

    def test_a_commit_and_a_range_show_their_lines(self):
        """One commit's diff and the diff of two commits carry the lines each added."""
        code, one = self.call("GET", "/api/revision-diff?commit=" + self.ids[0])
        self.assertEqual(code, 200, one)
        self.assertIn("+% edit 3", one["diff"])
        self.assertNotIn("+% edit 2", one["diff"])
        code, both = self.call("GET", "/api/revision-diff?commit=%s&base=%s" % (self.ids[0], self.ids[2]))
        self.assertEqual((code, both.get("commits"), both.get("commit_ids")), (200, 2, self.ids[:2]), both)
        self.assertIn("+% edit 2", both["diff"])

    def test_a_pin_finds_its_commit_and_its_lines(self):
        """A close reference finds the commit by its first digits or by the whole id, and the pin owns the lines."""
        line = len(self.main.read_text(encoding="utf-8").splitlines())
        for ref in (self.ids[0][:9], self.ids[0]):
            pin = self.add(lo=line, hi=line, note="n")
            code, closed = self.call("POST", "/api/pins/%d/close" % pin, {"reply": "done", "ref": ref})
            self.assertEqual(code, 200, closed)
            code, shown = self.call("GET", "/api/revision-diff?pin=%d" % pin)
            self.assertEqual((code, shown.get("id")), (200, self.ids[0]), shown)
            self.assertNotEqual(shown["scope"]["source"], "none", shown)

    def test_a_comparison_pdf_has_its_two_sides(self):
        """The comparison of a commit names its first parent as the old side."""
        spec = revisions.revision_spec(ps.APP.docs[0], self.ids[1], None, ps.APP.revision_context())
        self.assertIsInstance(spec, revisions.RevisionSpec)
        self.assertEqual((spec.base, spec.head), (self.ids[2], self.ids[1]))
