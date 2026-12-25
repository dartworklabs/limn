"""Pins on a file whose name is spelled composed in one place and taken apart in another (limn.platform.files).

A pin recorded on macOS names its file in NFD, a checkout on Linux has it in NFC, and an agent may type either. The pin
is on the file the disk has, under the name the disk gives it, so its place, its overlaps and its commit meet.

Run: uv run pytest -q src/limn/pins/tests/test_name_forms.py
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

from limn.pins.lifecycle.input import CloseChange, parse_close_changes
from limn.pins.location.lookup import locate_file
from limn.pins.pairing import git_queries
from limn.pins.pairing.git_queries import Budget
from limn.pins.pairing.model import FileRel
from limn.pins.revision import revision_pin
from limn.revisions import scope as scoping
from limn.revisions.scope import RepoRange
from limn.security.access import LOCAL_ACTOR

from helpers import Base, add_pin, ps, records, req, split_resp, write_records
from helpers_folder_names import two_spellings

NFC = unicodedata.normalize("NFC", "서론")
NFD = unicodedata.normalize("NFD", NFC)


class Places(unittest.TestCase):
    """Where a stored path is (locate_file)."""

    def setUp(self):
        """A manuscript whose folder and file have the names NFD gives them, and a state folder beside it."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root, self.state = base / "ms", base / "state"
        self.real = NFD + "/" + NFD + ".tex"
        (self.root / NFD).mkdir(parents=True)
        (self.root / self.real).write_text("one\ntwo\n", encoding="utf-8")

    def rel(self, file: str, file_rel: str | None) -> str | None:
        """The place of a record that stores file and file_rel."""
        found = locate_file(file, file_rel, self.root, self.state, None)
        return None if found is None else found.rel

    def test_a_record_is_on_the_file_under_the_name_the_disk_lists(self):
        """In place, from a moved checkout by its file_rel, and by the tail of an older record without one."""
        asked = NFC + "/" + NFC + ".tex"
        self.assertEqual(self.rel(str(self.root / asked), asked), self.real)
        self.assertEqual(self.rel("/srv/old/ms/" + asked, asked), self.real)
        self.assertEqual(self.rel("/srv/old/ms/" + asked, None), self.real)

    def test_two_files_of_the_two_spellings_keep_their_own_pins(self):
        """With both files in the folder each record stays on its own."""
        two_spellings(self.root)
        for name in (NFC, NFD):
            (self.root / (name + ".md")).write_text(ascii(name), encoding="utf-8")
        for name in (NFC, NFD):
            self.assertEqual(self.rel(str(self.root / (name + ".md")), name + ".md"), name + ".md")
            self.assertEqual(self.rel("/srv/old/ms/" + name + ".md", name + ".md"), name + ".md")

    def test_a_close_records_the_real_files_name(self):
        """The changes an agent reports name the file it changed, however it typed the name."""
        got = parse_close_changes([{"file": NFC + "/" + NFC + ".tex", "lo": 1, "hi": 2}], self.root, self.state)
        self.assertEqual(got, (CloseChange(str(self.root / self.real), 1, 2),))


class Overlaps(Base):
    """What the running application says of two pins on one file (GET /api/pins)."""

    def test_pins_that_spell_one_file_two_ways_overlap(self):
        """Two pins whose records spell one file differently, as an older server stored them, are on one file: the
        answer names it alike for both and each overlaps the other."""
        real = ps.APP.C.src / (NFD + ".tex")
        real.write_text("one\ntwo\nthree\n", encoding="utf-8")
        for name in (NFD, NFC):
            add_pin({"file": str(real), "lo": 2, "hi": 2, "note": "n"}, LOCAL_ACTOR)
            stored = records(ps.APP.snapshot_pins())
            stored[-1].update(file=str(real.with_name(name + ".tex")), file_rel=name + ".tex")
            write_records(stored)
        code, _, body = split_resp(self.talk(req("GET", "/api/pins")))
        self.assertEqual(code, 200, body)
        first, second = json.loads(body)
        self.assertEqual((first["file"], second["file"]), (str(real), str(real)))
        self.assertEqual([[r["id"] for r in pin["rel"]] for pin in (first, second)], [[second["id"]], [first["id"]]])


class GitNames(unittest.TestCase):
    """Names git gives against names the disk gives. git on macOS takes every path composed and names every file
    composed (core.precomposeunicode), whatever the disk lists; composed_git puts that in front of this system's git."""

    def setUp(self):
        """A repository in a folder with a Korean name, whose one commit holds the file composed."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name).resolve() / NFC
        self.top.mkdir()
        self.git("init", "-q", "-b", "main")
        (self.top / (NFC + ".tex")).write_text("one\ntwo\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("-c", "user.name=Alice", "-c", "user.email=alice@example.com", "commit", "-q", "-m", "first")

    def git(self, *args: str) -> str:
        """Run git in the repository and give its output."""
        done = subprocess.run(["git", "-C", str(self.top), *args], capture_output=True, text=True, check=True)
        return done.stdout

    def test_a_change_of_the_pins_file_is_the_pins(self):
        """The commit names the file composed and the pin taken apart: the commit's change is still the pin's."""
        block = scoping.Block(1, 1, 1, 1)
        lines = ((b"one\n", b"two\n"), (b"one\n", b"TWO\n"))
        file = scoping.FileChange(NFC + ".tex", NFC + ".tex", *lines, (block,), False)
        pin = revision_pin({"id": 1, "file": "/x", "lo": 2, "hi": 2, "anchor": None}, relative_path=NFD + ".tex")
        self.assertEqual(scoping.attribute_blocks([file], pin, []), ("inferred", {(0, 0)}))
        self.assertEqual(scoping.attribute_blocks([file], pin, [RepoRange(NFD + ".tex", 2, 2)]), ("changes", {(0, 0)}))

    def test_a_commit_with_both_spellings_keeps_the_two_files_apart(self):
        """The pin's own spelling is among the commit's files: the other file's change is not the pin's."""
        block = scoping.Block(1, 1, 1, 1)
        lines = ((b"one\n", b"two\n"), (b"one\n", b"TWO\n"))
        files = [scoping.FileChange(n + ".tex", n + ".tex", *lines, (block,), False) for n in (NFC, NFD)]
        pin = revision_pin({"id": 1, "file": "/x", "lo": 2, "hi": 2, "anchor": None}, relative_path=NFD + ".tex")
        self.assertEqual(scoping.attribute_blocks(files, pin, []), ("inferred", {(1, 0)}))

    def test_what_git_says_of_a_file_comes_back_under_the_name_it_was_asked_by(self):
        """The repository, the files git tracks and holds, and a change of one, each asked by the disk's spelling."""
        real_git = git_queries.read_git

        def composed_git(args, cwd, *more):
            """git as macOS builds it: its paths composed on the way in, as the repository here has them."""
            return real_git([unicodedata.normalize("NFC", a) for a in args], self.top, *more)

        root = self.top.parent / NFD
        budget = Budget(60)
        with mock.patch.object(git_queries, "read_git", composed_git):
            repo = git_queries.repository(root, budget)
            assert isinstance(repo, git_queries.Repository), repo
            self.assertEqual((repo.top, repo.prefix), (root, ""))
            asked = [FileRel(NFD + ".tex"), FileRel("none.tex")]
            self.assertEqual(git_queries.tracked(repo, asked, budget), frozenset(asked[:1]))
            self.assertEqual(git_queries.in_head(repo, asked, budget), frozenset(asked[:1]))
            (self.top / (NFC + ".tex")).write_text("one\nTWO\n", encoding="utf-8")
            changed = git_queries.uncommitted(repo, asked[:1], [], budget)
            assert isinstance(changed, git_queries.Changed), changed
            self.assertEqual({file for file, _line in changed.lines}, {asked[0]})


if __name__ == "__main__":
    unittest.main()
