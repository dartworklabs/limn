"""Pins whose file was renamed, moved or deleted (docs/adr/0096-a-pin-whose-file-is-gone.md, docs/handbook/domain.md
§파일이 사라진 핀).

An agent edits what a pin names. A pin that goes on naming a file that is not there sends it nowhere, so the upkeep
either finds the one file that is certainly the same - git's rename, or the only file that holds the text - and moves
the pin there like any pin whose text moved, or marks the pin's place as lost.

Run: uv run pytest -q src/limn/pins/tests/test_missing_files.py
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest import mock

from limn.pins.location import missing_service
from limn.pins.location.copies_store import SyncedCopies
from limn.pins.location.missing_rules import Gone, MovedTo, holder, likeness
from limn.pins.location.missing_service import MissingFiles, PinnedFile
from limn.security.access import LOCAL_ACTOR

from helpers import Base, add_pin, ps, records, req, split_resp, write_records

LINES = ["Sentence number %d tells one more thing." % k for k in range(1, 21)]
TEXT = "".join(line + "\n" for line in LINES)


class Holder(unittest.TestCase):
    """The decision over texts already read (missing_rules)."""

    def test_the_only_file_with_the_text_is_it(self):
        """Another file that is nearly the same does not make the exact one uncertain."""
        text = [*LINES, "", "The end."]
        near = [*text[:-1], "Changed."]
        self.assertEqual(holder(text, {Path("a"): text, Path("b"): near}), MovedTo(Path("a")))

    def test_an_edited_copy_is_it_when_it_is_the_only_one_like_it(self):
        """Four lines in five must be common; two such files, or one below that, are no answer."""
        near, far = [*LINES[:-4], "w", "x", "y", "z"], [*LINES[:-5], "v", "w", "x", "y", "z"]
        self.assertEqual(likeness(LINES, near), Fraction(4, 5))
        self.assertEqual(holder(LINES, {Path("a"): near, Path("b"): far}), MovedTo(Path("a")))
        self.assertEqual(holder(LINES, {Path("b"): far}), Gone())
        self.assertEqual(holder(LINES, {Path("a"): near, Path("c"): near}), Gone())

    def test_two_files_with_the_text_and_a_text_of_nothing_are_no_answer(self):
        """A guess between two equal files is not made, and an empty file is like every other empty file."""
        self.assertEqual(holder(LINES, {Path("a"): LINES, Path("b"): LINES}), Gone())
        self.assertEqual(holder(["", "  "], {Path("a"): ["", "  "]}), Gone())
        self.assertEqual(holder(LINES, {}), Gone())


class Upkeep(Base):
    """A pin after its file went away, as the running application keeps and answers it."""

    def setUp(self):
        """A pin on the sixth line of a file beside the document's main file, seen by one upkeep pass."""
        super().setUp()
        self.root = ps.APP.C.src
        self.old = self.root / "intro.tex"
        self.old.write_text(TEXT, encoding="utf-8")
        self.pin = add_pin({"file": str(self.old), "lo": 6, "hi": 7, "note": "n"}, LOCAL_ACTOR)
        self.upkeep()

    def upkeep(self) -> None:
        """One pass, as the maintenance thread makes one when a watched file changes."""
        ps.APP.assembly.pins.startup.maintain()

    def git(self, *args: str) -> None:
        """git in the manuscript folder, as a person with a name."""
        who = ["-c", "user.name=Alice", "-c", "user.email=alice@example.com"]
        subprocess.run(["git", "-C", str(self.root), *who, *args], check=True, capture_output=True)

    def commit(self) -> None:
        """Commit every file, making the repository first when there is none."""
        if not (self.root / ".git").exists():
            self.git("init", "-q", "-b", "main")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "x")

    def answered(self) -> dict:
        """The pin as GET /api/pins answers it, checked to be the one GET /api/pins/{id} answers."""
        code, _, body = split_resp(self.talk(req("GET", "/api/pins")))
        self.assertEqual(code, 200, body)
        (listed,) = json.loads(body)
        code, _, body = split_resp(self.talk(req("GET", "/api/pins/%d" % listed["id"])))
        self.assertEqual(code, 200, body)
        one = json.loads(body)["pin"]
        self.assertEqual([one.get(k) for k in PLACE], [listed.get(k) for k in PLACE])
        return listed

    def shown(self) -> str:
        """pins.md as it is on disk."""
        return ps.APP.C.pins_md.read_text(encoding="utf-8")

    def assert_at(self, name: str, lo: int, hi: int) -> None:
        """The pin is on lines lo-hi of the manuscript file name, by a write that agents see, and pins.md says so. The
        name a card shows is that file's too."""
        pin = self.answered()
        self.assertEqual((pin["rel_path"], pin["lo"], pin["hi"], pin.get("stale")), (name, lo, hi, None), pin)
        self.assertEqual((pin["rev"], pin["name"]), (1, name.rpartition("/")[2]))
        self.assertIn(name, self.shown())
        self.assertNotIn("위치 잃음", self.shown())

    def assert_lost(self) -> None:
        """The pin keeps the place it had and says that it is lost, in both answers and in pins.md."""
        pin = self.answered()
        self.assertEqual((pin.get("stale"), pin.get("sync"), pin["rev"]), (True, "lost", 1), pin)
        self.assertEqual((pin["file"], pin["name"], pin["lo"], pin["hi"]), (str(self.old), "intro.tex", 6, 7))
        self.assertIn("위치 잃음", self.shown())

    def test_a_deleted_file_loses_the_pin(self):
        """Nothing holds the text any more: the place is lost, once - further passes write nothing."""
        self.old.unlink()
        self.upkeep()
        self.assert_lost()
        before = ps.APP.C.pins_jsonl.stat().st_mtime_ns
        self.upkeep()
        self.assertEqual(ps.APP.C.pins_jsonl.stat().st_mtime_ns, before)

    def test_a_file_that_comes_back_has_its_pin_back(self):
        """The same file again, with its old time or a new one: the pin stands where it stood and is not lost."""
        away = self.root.parent / "away.tex"
        for again in (False, True):
            os.rename(self.old, away)
            self.upkeep()
            self.assertTrue(self.answered()["stale"])
            os.rename(away, self.old)
            if again:
                os.utime(self.old)
            self.upkeep()
            pin = self.answered()
            self.assertEqual((pin["file"], pin["lo"], pin["hi"], pin.get("stale")), (str(self.old), 6, 7, None))
            self.assertNotIn("위치 잃음", self.shown())

    def test_a_pin_without_text_to_look_for_is_back_with_its_file(self):
        """A pin of blank lines, whose anchor is empty, and one an old version saved without an anchor stand where they
        stood, by a write that agents see."""
        away = self.root.parent / "away.tex"
        self.old.write_text(TEXT.replace(LINES[5] + "\n" + LINES[6], "\n"), encoding="utf-8")
        for anchor in ({"anchor": {}}, {}):
            with self.subTest(anchor=anchor):
                (row,) = records(ps.APP.snapshot_pins())
                kept = {k: v for k, v in row.items() if k not in ("anchor", "stale", "sync", "rev", "synced_at")}
                write_records([{**kept, **anchor, "synced_at": self.old.stat().st_mtime}])
                os.rename(self.old, away)
                self.upkeep()
                self.assertEqual((self.answered()["stale"], self.answered()["rev"]), (True, 1))
                os.rename(away, self.old)
                self.upkeep()
                pin = self.answered()
                self.assertEqual((pin["lo"], pin["hi"], pin.get("stale"), pin.get("sync")), (6, 7, None, None))
                self.assertEqual(pin["rev"], 2)
                self.assertNotIn("위치 잃음", self.shown())

    def test_a_renamed_file_takes_its_pin_along(self):
        """A plain rename outside git: the only file with the text, in a folder of the document."""
        (self.root / "parts").mkdir()
        os.rename(self.old, self.root / "parts" / "opening.tex")
        self.upkeep()
        self.assert_at("parts/opening.tex", 6, 7)
        self.upkeep()
        self.assert_at("parts/opening.tex", 6, 7)

    def test_a_renamed_and_edited_file_takes_its_pin_along(self):
        """Two lines more above the pin and one line changed: nearly the same text, and the pin is on its own lines."""
        self.old.unlink()
        lines = ["New one.", "New two.", *LINES[:-1], "Changed."]
        (self.root / "opening.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.upkeep()
        self.assert_at("opening.tex", 8, 9)

    def test_two_files_with_the_text_leave_the_pin_lost(self):
        """Neither copy is chosen."""
        self.old.unlink()
        for name in ("one.tex", "two.tex"):
            (self.root / name).write_text(TEXT, encoding="utf-8")
        self.upkeep()
        self.assert_lost()

    def test_a_file_of_another_kind_or_outside_the_document_is_not_followed(self):
        """The text in a note, in a dot-named folder, or through a link that leads outside is no place for the pin."""
        self.old.unlink()
        (self.root / "opening.txt").write_text(TEXT, encoding="utf-8")
        (self.root / ".drafts").mkdir()
        (self.root / ".drafts" / "opening.tex").write_text(TEXT, encoding="utf-8")
        outside = self.root.parent / "outside.tex"
        outside.write_text(TEXT, encoding="utf-8")
        (self.root / "link.tex").symlink_to(outside)
        self.upkeep()
        self.assert_lost()

    def test_a_committed_rename_is_followed_after_a_restart(self):
        """git tells of a rename whose text this run never read: renamed twice, the second time with an edit."""
        self.commit()
        self.git("mv", "intro.tex", "first.tex")
        self.commit()
        self.git("mv", "first.tex", "second.tex")
        lines = ["New one.", *LINES]
        (self.root / "second.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.commit()
        with mock.patch.object(SyncedCopies, "get", return_value=None):
            self.upkeep()
        self.assert_at("second.tex", 7, 8)

    def test_a_staged_rename_is_followed_beside_a_second_copy(self):
        """`git mv` not committed yet: git names the file although another one has the same text."""
        self.commit()
        self.git("mv", "intro.tex", "opening.tex")
        (self.root / "copy.tex").write_text(TEXT, encoding="utf-8")
        self.upkeep()
        self.assert_at("opening.tex", 6, 7)

    def test_a_file_that_lost_the_pins_text_on_the_way_does_not_get_the_pin(self):
        """The file was renamed and the pin's own lines deleted: the pin is lost where it was, not put near."""
        self.commit()
        self.old.unlink()
        lines = [*LINES[:4], *LINES[8:]]
        (self.root / "opening.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.upkeep()
        self.assert_lost()

    def test_a_pin_already_lost_is_left_as_it_was(self):
        """Its text was gone before its file was: nothing is written for the file."""
        self.old.write_text("Other text.\n", encoding="utf-8")
        os.utime(self.old, (4e9, 4e9))
        self.upkeep()
        (before,) = records(ps.APP.snapshot_pins())
        self.assertTrue(before["stale"])
        self.old.unlink()
        self.upkeep()
        self.assertEqual(records(ps.APP.snapshot_pins()), [before])


class Search(unittest.TestCase):
    """What a look finds and when it looks (missing_service)."""

    def setUp(self):
        """A manuscript of one file, whose text the run keeps, and a clock the test moves."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "ms"
        self.root.mkdir()
        self.old = self.root / "a.md"
        self.old.write_text(TEXT, encoding="utf-8")
        copies = SyncedCopies()
        copies.put(str(self.old), 1.0, LINES)
        self.clock = 0.0
        self.files = MissingFiles(lambda: copies, frozenset({"diff"}), lambda: self.clock)

    def look(self, only: Path | None = None) -> object:
        """What one look says of the file for a document in the manuscript folder."""
        self.files.look([PinnedFile(self.old, self.root, self.root.parent / "state", self.root, only, 1.0)])
        return self.files.whereabouts(self.old, self.root)

    def test_a_copy_that_stood_beside_the_file_is_not_where_it_went(self):
        """A backup from before the file was last seen is another file; so is one in a folder of generated files."""
        other = self.root / "backup.md"
        other.write_text(TEXT, encoding="utf-8")
        self.addCleanup(setattr, missing_service, "CLOCK_SLACK_S", missing_service.CLOCK_SLACK_S)
        missing_service.CLOCK_SLACK_S = 0.0
        self.files._now = lambda: other.lstat().st_ctime + 1
        self.assertIsNone(self.look())
        self.old.unlink()
        (self.root / "diff").mkdir()
        self.assertEqual(self.look(), Gone())

    def test_a_document_of_one_file_keeps_its_pins(self):
        """A pin of a Markdown document can stand in no other file than the document's."""
        os.rename(self.old, self.root / "b.md")
        self.assertEqual(self.look(only=self.old), Gone())

    def test_a_missing_file_is_looked_for_again_after_a_while(self):
        """The new name can come later than the old one goes; edits in between do not search each time."""
        (self.root / "main.md").write_text("Another text.\n", encoding="utf-8")
        self.old.unlink()
        self.assertEqual(self.look(), Gone())
        (self.root / "b.md").write_text(TEXT, encoding="utf-8")
        self.clock = missing_service.AGAIN_S - 1
        self.assertEqual(self.look(), Gone())
        self.clock = missing_service.AGAIN_S
        self.assertEqual(self.look(), MovedTo(self.root / "b.md"))

    def test_an_empty_manuscript_folder_says_nothing(self):
        """A drive that is not mounted leaves an empty folder: no pin is lost over it."""
        self.old.unlink()
        self.assertIsNone(self.look())


PLACE = ("file", "rel_path", "lo", "hi", "stale", "sync", "rev")


if __name__ == "__main__":
    unittest.main()
