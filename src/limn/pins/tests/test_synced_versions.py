"""The version of a file a pin was last matched on, as the running application has it when the file is edited next
(docs/handbook/domain.md §줄 번호 재동기화).

With that version a pin follows an edit of its own lines by the line diff; without it only the first and last line of
its text can be looked for, and rewording one of them loses the pin.

Run: uv run pytest -q src/limn/pins/tests/test_synced_versions.py
"""

from __future__ import annotations

import os
import unittest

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


if __name__ == "__main__":
    unittest.main()
