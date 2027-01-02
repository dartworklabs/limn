"""The version of a file a pin was last matched on, as the running application has it when the file is edited next
(docs/handbook/domain.md §줄 번호 재동기화).

With that version a pin follows an edit of its own lines by the line diff; without it only the first and last line of
its text can be looked for, and rewording one of them loses the pin.

Run: uv run pytest -q src/limn/pins/tests/test_synced_versions.py
"""

from __future__ import annotations

import os
import subprocess
import unittest
from unittest import mock

from limn.builds import built_source
from limn.pins.location import synced_service
from limn.pins.location.copies_store import SyncedCopies
from limn.pins.location.synced_rules import Stood, version_matched
from limn.platform.text import SourceLine
from limn.security.access import LOCAL_ACTOR

from helpers import Base, add_pin, edit_pin, ps, records

LINES = ["Sentence number %d tells one more thing about pumps." % k for k in range(1, 21)]


class Versions(Base):
    """A manuscript file beside the document's main file, and one upkeep pass at a time."""

    def setUp(self):
        """The file is there, and no pin is on it."""
        super().setUp()
        self.file = ps.APP.C.src / "intro.tex"
        self.clock = 1_700_000_000
        self.write(LINES)

    def write(self, lines: list[str]) -> None:
        """Save the file a minute after it was last saved."""
        self.file.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
        self.clock += 60
        os.utime(self.file, (self.clock, self.clock))

    def pin_on(self, lo: int, hi: int) -> None:
        """A new pin on these lines, as an agent makes one: nothing was picked first."""
        add_pin({"file": str(self.file), "lo": lo, "hi": hi, "note": "n"}, LOCAL_ACTOR)

    def reword(self) -> None:
        """One save puts a sentence at the top and changes a word of the sixth line, now the seventh."""
        self.write(["A new opening.", *LINES[:5], LINES[5].replace("one more thing", "another thing"), *LINES[6:]])

    def assert_at(self, lo: int, hi: int) -> None:
        """After an upkeep pass the last pin made is on these lines."""
        ps.APP.assembly.pins.startup.maintain()
        pin = records(ps.APP.snapshot_pins())[-1]
        self.assertEqual((pin["lo"], pin["hi"], pin.get("stale")), (lo, hi, None), pin)


class FirstPin(Versions):
    """The first pin of a file: no re-sync has read the file yet."""

    def test_the_first_pin_of_a_file_follows_an_edit_made_right_after_it(self):
        """The version the pin was saved on is kept, so the reworded line is known to be the pinned one."""
        self.pin_on(6, 6)
        self.reword()
        self.assert_at(7, 7)

    def test_a_pin_put_on_another_file_follows_an_edit_made_right_after_that(self):
        """An edit that gives a pin a place in a file no pin was on keeps the version that place was counted in too."""
        pin = add_pin({"file": str(ps.APP.docs[0].main), "lo": 1, "hi": 1, "note": "n"}, LOCAL_ACTOR)
        place = {"loc": {"file": str(self.file), "lo": 6, "hi": 6}, "base_rev": 0}
        edit_pin(pin.core.id, place, dict(LOCAL_ACTOR))
        self.assertEqual(records(ps.APP.snapshot_pins())[-1]["lo"], 6)
        self.reword()
        self.assert_at(7, 7)


EQUATIONS = [
    line for k in range(6) for line in (LINES[k], r"\begin{equation}", "x_%d = %d" % (k, k), r"\end{equation}")
]


class PutBack(Versions):
    """Text that goes from its file and comes again: another branch checked out for a while, an edit undone."""

    def lose(self) -> list[str]:
        """Pin the third equation, whose first and last line every equation has, and take it out of the file. Returns
        the file without it."""
        self.write(EQUATIONS)
        self.pin_on(10, 12)
        without = [*EQUATIONS[:9], *EQUATIONS[12:]]
        self.write(without)
        self.assertIsNone(self.place(), "the text is gone")
        return without

    def place(self) -> tuple[int, int] | None:
        """Where the pin is after an upkeep pass, None when it is lost."""
        ps.APP.assembly.pins.startup.maintain()
        pin = records(ps.APP.snapshot_pins())[-1]
        return None if pin.get("stale") else (pin["lo"], pin["hi"])

    def test_a_pin_is_back_with_its_text(self):
        """The file is as it was: so is the pin."""
        self.lose()
        self.write(EQUATIONS)
        self.assertEqual(self.place(), (10, 12))

    def test_a_pin_is_back_after_other_edits(self):
        """Two saves without the text and new lines above it do not keep the pin from it."""
        without = self.lose()
        self.write(["A new opening.", *without])
        self.assertIsNone(self.place())
        self.write(["A new opening.", "And one more.", *EQUATIONS])
        self.assertEqual(self.place(), (12, 14))

    def test_a_pin_is_back_among_indented_rows(self):
        """A row between two rules is back with one rule more above it. Only the row's own line tells which rules are the
        pin's, and it is indented: the lines are compared as they are written."""
        rows = ["\\hline", "\\hline", "  dry & 3 \\\\", "\\hline"]
        self.write(rows)
        self.pin_on(2, 4)
        self.write(["Something else entirely."])
        self.assertIsNone(self.place(), "the text is gone")
        self.write(["\\hline", *rows])
        self.assertEqual(self.place(), (3, 5))

    def test_a_pin_stays_lost_when_another_text_comes_in_its_place(self):
        """An equation put where the pinned one stood begins and ends alike, and is not its text."""
        without = self.lose()
        self.write([*without[:9], r"\begin{equation}", "y = 3", r"\end{equation}", *without[9:]])
        self.assertIsNone(self.place())


class AfterRestart(Versions):
    """A server that starts again keeps no version; the manuscript's repository has most of them."""

    def commit(self) -> None:
        """Commit every file half a minute after the last save, making the repository first when there is none."""
        root = str(ps.APP.C.src)
        at = "%d +0000" % (self.clock + 30)
        env = {**os.environ, "GIT_COMMITTER_DATE": at, "GIT_AUTHOR_DATE": at}
        who = ["-c", "user.name=Alice", "-c", "user.email=alice@example.com"]
        steps = [["add", "-A"], ["commit", "-q", "-m", "x"]]
        if not (ps.APP.C.src / ".git").exists():
            steps.insert(0, ["init", "-q", "-b", "main"])
        for args in steps:
            subprocess.run(["git", "-C", root, *who, *args], check=True, capture_output=True, env=env)

    def restart(self) -> None:
        """What the run remembers of the files is gone."""
        SyncedCopies.__init__(ps.APP.assembly.pins.commands.RT.pin_copies)

    def assert_lost(self) -> None:
        """After an upkeep pass the last pin made is lost where it was."""
        ps.APP.assembly.pins.startup.maintain()
        pin = records(ps.APP.snapshot_pins())[-1]
        self.assertEqual((pin["lo"], pin["hi"], pin.get("stale")), (6, 6, True), pin)

    def test_a_pin_on_a_committed_version_follows_an_edit_made_while_no_server_ran(self):
        """The file was checked out, so its time is after its commit; its sixth line is reworded and moved."""
        self.commit()
        self.clock += 600
        self.write(LINES)
        self.pin_on(6, 6)
        self.restart()
        self.reword()
        self.assert_at(7, 7)

    def test_a_pin_on_a_version_committed_later_follows_the_next_edit(self):
        """The pin was made on lines not yet committed; the commit that came half a minute later has them."""
        self.write(["Something else.", *LINES])
        self.commit()
        self.write(LINES)
        self.pin_on(6, 6)
        self.commit()
        self.restart()
        self.reword()
        self.assert_at(7, 7)

    def test_of_two_versions_with_the_pin_the_later_one_is_taken(self):
        """The pinned line stands where it stood in the commit before the pin and in the one after it. The lines around it
        were written between the two, and only they tell where the short line went when it is reworded."""
        title = "Loads in the cold winter"
        self.write([*LINES[:5], title, *LINES[6:]])
        self.commit()
        around = ["Another sentence, number %d." % k for k in range(20)]
        self.write([*around[:5], title, *around[6:]])
        self.pin_on(6, 6)
        self.commit()
        self.restart()
        self.write(["A new opening.", *around[:5], "Loads in the cold summer", *around[6:]])
        self.assert_at(7, 7)

    def test_a_pin_on_a_version_that_was_never_committed_is_lost_as_before(self):
        """No commit has the pinned line at its number: none of them is taken for the version."""
        self.write(["Something else.", *LINES])
        self.commit()
        self.write(LINES)
        self.pin_on(6, 6)
        self.restart()
        self.reword()
        self.assert_lost()

    def test_without_a_repository_the_pin_is_lost_as_before(self):
        """git has nothing to say of a folder of files."""
        self.pin_on(6, 6)
        self.restart()
        self.reword()
        self.assert_lost()

    def test_a_pin_on_a_version_a_build_read_follows_an_edit_made_while_no_server_ran(self):
        """Without git the pages of the last build tell what the file held, when a line of the pin is known by itself."""
        self.pin_on(6, 6)
        pages = ps.APP.docs[0].dir / "pages"
        pages.mkdir(parents=True, exist_ok=True)
        (pages / built_source.SOURCE_NAME).write_text(built_source.encode({"intro.tex": LINES}), encoding="utf-8")
        self.restart()
        self.reword()
        self.assert_at(7, 7)

    def test_git_is_not_asked_about_a_version_that_is_kept_or_did_not_change(self):
        """The upkeep runs every minute: a file that stands as its pins were matched, or whose version this run has,
        costs no process."""
        self.commit()
        self.pin_on(6, 6)
        with mock.patch.object(synced_service, "read_git", side_effect=AssertionError("git was run")):
            self.assert_at(6, 6)
            self.reword()
            self.assert_at(7, 7)

    def test_a_pass_stops_asking_git_when_its_time_is_up(self):
        """A server that starts waits for the pass, so a slow repository costs it no more than RECALL_S."""
        self.commit()
        self.pin_on(6, 6)
        self.restart()
        self.reword()
        with mock.patch.object(synced_service, "RECALL_S", 0.0):
            self.assert_lost()


class VersionMatched(unittest.TestCase):
    """The decision over texts already read (synced_rules)."""

    FIGURE = ("\\begin{figure}", "\\includegraphics{a}", "\\end{figure}")

    def stood(self, text, lo, hi) -> Stood:
        """A pin matched on lines lo..hi of text."""
        first, last = SourceLine(lo), SourceLine(hi)
        return Stood(first, last, text[lo - 1], first, text[hi - 1], last)

    def test_every_pin_must_stand_on_the_version(self):
        """One pin of three stands in the first version, all of them in the second."""
        older = [*LINES[:3], "A sentence that went.", *LINES[3:]]
        pins = [self.stood(LINES, k, k) for k in (1, 5, 9)]
        self.assertEqual(version_matched([older, LINES], pins), LINES)
        self.assertIsNone(version_matched([older], pins))
        self.assertIsNone(version_matched([older], []))

    def test_lines_that_every_figure_has_tell_no_version(self):
        """A figure's first and last line stand in many versions, whatever figure it was."""
        text = [LINES[0], *self.FIGURE, LINES[1]]
        self.assertIsNone(version_matched([text], [self.stood(text, 2, 4)]))
        self.assertEqual(version_matched([text], [self.stood(text, 2, 4), self.stood(text, 5, 5)]), text)

    def test_a_line_tells_its_version_when_it_is_long_and_stands_once(self):
        """Twelve letters and digits, whatever stands between them, on one line of the file."""
        for line, tells in (("Pump 12, valve 3.", True), ("Pump 1, valve 3.", False)):
            text = ["One.", line, "Two."]
            self.assertEqual(version_matched([text], [self.stood(text, 2, 2)]), text if tells else None)
        twice = [LINES[0], "One.", LINES[0]]
        self.assertIsNone(version_matched([twice], [self.stood(twice, 1, 1)]))

    def test_a_version_has_the_first_and_the_last_line_at_their_own_numbers(self):
        """They need not be the ends of the pin's lines, and a version too short for any of the lines has no such pin."""
        pin = Stood(*map(SourceLine, (2, 5)), LINES[2], SourceLine(3), LINES[3], SourceLine(4))
        self.assertEqual(version_matched([LINES], [pin]), LINES)
        self.assertEqual(version_matched([LINES[:5]], [pin]), LINES[:5])
        for other in (LINES[:4], [*LINES[:2], "x", *LINES[3:]], [*LINES[:3], "x", *LINES[4:]]):
            self.assertIsNone(version_matched([other], [pin]))
        for lines in (LINES[:2], LINES[:3]):
            self.assertIsNone(version_matched([lines], [self.stood(LINES, 3, 4)]))

    def test_two_versions_that_differ_inside_a_pin_tell_nothing(self):
        """Both hold the pin's first and last line where it stood, with another figure between them."""
        text = [LINES[0], *self.FIGURE, LINES[1]]
        other = [LINES[0], self.FIGURE[0], "\\includegraphics{b}", self.FIGURE[2], LINES[1]]
        pins = [self.stood(text, 2, 4), self.stood(text, 5, 5)]
        self.assertIsNone(version_matched([text, other], pins))
        self.assertEqual(version_matched([text, [*text, "More."]], pins), text)

    def test_the_same_version_read_by_a_build_and_by_git_is_one(self):
        """A build hands its lines over in a tuple and git in a list."""
        pins = [self.stood(LINES, 6, 6)]
        self.assertEqual(list(version_matched([tuple(LINES), list(LINES)], pins) or ()), list(LINES))


if __name__ == "__main__":
    unittest.main()
