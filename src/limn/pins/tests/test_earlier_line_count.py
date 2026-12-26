"""Pins stored by a release that ended a line at a form feed or U+2028 (through 0.6.0), read by today's count of lines
(docs/adr/0095-lines-end-at-lf.md, docs/handbook/domain.md §줄을 세는 법).

STORED is the pins.jsonl that 0.6.0 wrote for TEXT, record by record, with the folder, the person and the time replaced.
UpdatedState opens it with the server; Recount drives resync over the cases a state folder cannot show.

Run: uv run pytest -q src/limn/pins/tests/test_earlier_line_count.py
"""

import os
import unittest

from limn.pins.location import anchor_resync, line_diff
from limn.pins.location.line_anchors import anchor_of
from limn.pins.location.tex_lines import norm
from limn.pins.model import parse_pin
from limn.platform.text import split_lines
from limn.runtime.documents import Doc

from helpers import Base, ps, records, write_records

TEXT = (
    "# Title\n\nOpening words.\x0cA part after a form feed.\n\nThe same line.\n\n"
    "Alpha paragraph starts here\u2028and goes on after a separator.\n\nThe same line.\n\n"
    "Omega paragraph.\nOmega second line.\n"
)
ALPHA = "Alpha paragraph starts here"
AFTER = "and goes on after a separator."
# id -> (lo, hi, anchor head, anchor tail) as 0.6.0 stored it, and the range that holds the same text today.
STORED = {
    1: ((4, 4, "A part after a form feed.", "A part after a form feed."), (3, 3)),
    2: ((9, 9, AFTER, AFTER), (7, 7)),
    3: ((11, 11, "The same line.", "The same line."), (9, 9)),
    4: ((13, 14, "Omega paragraph.", "Omega second line."), (11, 12)),
    5: ((1, 1, "# Title", "# Title"), (1, 1)),
    6: ((8, 9, ALPHA, AFTER), (7, 7)),
}


class UpdatedState(Base):
    """A Markdown document nt (notes.md) holding TEXT, and the state folder 0.6.0 left for it."""

    def setUp(self):
        """Serve nt and put the stored pins in place, synced at the file's time as 0.6.0 left them."""
        super().setUp()
        self.md = self.src / "notes.md"
        self.md.write_text(TEXT, encoding="utf-8")
        ps.APP.set_docs([Doc("nt", "Notes", "markdown", self.src, self.md, paths=ps.APP.C.paths)])
        self.addCleanup(ps.APP.set_docs, None)
        write_records([self.stored(pid) for pid in STORED])

    def stored(self, pid):
        """Pin pid as 0.6.0 stored it."""
        (lo, hi, head, tail), _ = STORED[pid]
        return {
            "file": str(self.md),
            "name": "notes.md",
            "lo": lo,
            "hi": hi,
            "scope": "raw",
            "kind": "lines",
            "note": "n%d" % pid,
            "at": "2026-01-01 10:00:00",
            "id": pid,
            "author": {"login": "alice@example.com", "name": "Alice"},
            "anchor": {"head": head, "tail": tail, "head_off": 0, "tail_off": 0},
            "synced_at": os.stat(self.md).st_mtime,
            "doc": "nt",
            "rev": 0,
            "file_rel": "notes.md",
        }

    def kept(self):
        """The records after one upkeep pass, by id."""
        ps.APP.assembly.pins.startup.maintain()
        return {r["id"]: r for r in records(ps.APP.snapshot_pins())}

    def test_every_pin_is_on_its_text_after_the_update(self):
        """The file did not change: the first pass gives each pin the number of the line its text stands in, with that
        line as its anchor. The text did not move, so no pin says it did; rev grows where the numbers changed."""
        lines = split_lines(TEXT)
        for pid, r in self.kept().items():
            with self.subTest(pin=pid):
                (lo, hi, _, _), today = STORED[pid]
                self.assertEqual((r["lo"], r["hi"]), today)
                self.assertEqual(r["anchor"], anchor_of(lines, *today))
                self.assertEqual((r.get("sync"), r.get("stale"), r["rev"]), (None, None, int((lo, hi) != today)))

    def test_a_second_pass_changes_nothing(self):
        """Pins numbered today stay as they are."""
        self.assertEqual(self.kept(), self.kept())

    def test_an_edit_made_while_the_server_was_down_is_followed_too(self):
        """Two lines added above and the title gone before the first pass: each other pin is on its text, the title's
        pin is lost."""
        self.md.write_text(TEXT.replace("# Title", "New one.\nNew two.\nNew title"), encoding="utf-8")
        os.utime(self.md, (os.stat(self.md).st_mtime + 5,) * 2)
        got = self.kept()
        self.assertEqual(got.pop(5)["sync"], "lost")
        self.assertEqual(
            {pid: (r["lo"], r["hi"], r.get("stale")) for pid, r in got.items()},
            {1: (5, 5, None), 2: (9, 9, None), 3: (11, 11, None), 4: (13, 14, None), 6: (9, 9, None)},
        )


class Recount(unittest.TestCase):
    """resync with the same file by the count of an earlier release (EarlierCount)."""

    def sync(self, text, lo, hi, head, tail, mtime=100.0, **extra):
        """What resync makes of a pin at lo..hi with that anchor, synced at 100, for a file holding text at mtime."""
        lines = split_lines(text)
        anchor = {"head": head, "tail": tail, "head_off": 0, "tail_off": 0}
        pin = parse_pin(
            {"id": 1, "file": "/ms/a.tex", "lo": lo, "hi": hi, "anchor": anchor, "synced_at": 100.0, "rev": 4, **extra}
        )
        earlier = line_diff.EarlierCount(lines)
        nlines = [norm(line) for line in lines]
        new = anchor_resync.resync(pin, pin.core.place, lines, nlines, mtime, "/ms/a.tex", earlier=earlier)
        return None if new is None else new.record

    def test_a_file_without_those_characters_is_not_counted_twice(self):
        """The earlier count is empty, and a pin whose anchor is gone from an unchanged file is left as it was."""
        self.assertEqual(line_diff.EarlierCount(["a", "", "b"]).lines, [])
        self.assertIsNone(self.sync("a\n\nb\n", 3, 3, "c", "c"))

    def test_the_earlier_count_ends_a_line_where_str_splitlines_does(self):
        """Each character it ended a line at, one at a line's end among them, against str.splitlines() itself."""
        text = "a\x0bb\x0c\nc\x1cd\x1de\x1ef\n\ng\x85h\u2028i\u2029j\n"
        self.assertEqual(line_diff.EarlierCount(split_lines(text)).lines, text.splitlines())

    def test_one_such_character_anywhere_is_enough_for_the_earlier_count(self):
        """Every character of the first planes that str.splitlines() ends a line at, alone in a file, is counted; every
        other one leaves the two counts the same."""
        for code in range(0x3000):
            end = chr(code)
            text = "one\ntwo" + end + "\nthree\n"
            if end not in "\r\n":
                earlier = text.splitlines()
                expected = earlier if len(earlier) != 3 else []
                self.assertEqual(line_diff.EarlierCount(split_lines(text)).lines, expected, hex(code))

    def test_a_pin_that_stands_by_todays_count_is_left_alone(self):
        """The same line stands at the pin's number by both counts: nothing tells the pin was numbered before."""
        self.assertIsNone(self.sync("x\x0cy\nsame\nsame\n", 3, 3, "same", "same"))

    def test_a_lost_pin_is_not_brought_back_by_the_earlier_count(self):
        """A stale pin of an unchanged file stays lost where it was."""
        self.assertIsNone(self.sync("x\x0cy\nz\n", 3, 3, "z", "z", stale=True, sync="lost"))

    def test_a_piece_of_a_line_is_found_in_a_changed_file(self):
        """The anchor is a piece of a line and the file changed since: found by the earlier count, on today's line."""
        r = self.sync("new\nnew\none two.\x0cthree four five.\n", 2, 2, "three four five.", "three four five.", 200.0)
        self.assertEqual((r["lo"], r["hi"], r["sync"], r.get("stale")), (3, 3, "moved +1", None))
