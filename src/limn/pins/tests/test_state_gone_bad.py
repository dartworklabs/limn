"""The pin files after something outside Limn changed them or the clock (docs/handbook/domain.md §저장소 안전성).

A clock that jumps must not empty the Trash for good, and a backup put back must not make a number be given out twice.

Run: uv run pytest -q src/limn/pins/tests/test_state_gone_bad.py
"""

import io
import shutil
import time
from contextlib import redirect_stderr
from unittest import mock

from hypothesis import given, settings, strategies as st

from limn.pins.model import TrashedPin
from limn.pins.retention import TRASH_HOLD_S, due_now, expires_ts

from helpers import ps
from helpers_access import ALICE, AccessBase

DAY = 86400.0
YEAR = 365 * DAY
NOW = 1_800_000_000.0


def trashed(pid, at):
    """A Trash entry of pin pid that was dropped at epoch `at`."""
    return TrashedPin.from_record(
        {"id": pid, "dropped_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at)), "dropped_by": {"login": "a"}}
    )


def passes(entries, clocks):
    """The numbers left in the file after an upkeep pass at each reading of the clock, and what each pass deleted."""
    noted, left, gone = None, list(entries), []
    for now in clocks:
        due = due_now(left, 30, now, noted)
        kept = {entry.pin.core.id for entry in due.keep}
        gone.append([entry for entry in left if entry.pin.core.id not in kept])
        left, noted = due.keep, due.noted
    return [entry.pin.core.id for entry in left], gone


AGES = st.lists(st.integers(0, 60 * 24), min_size=1, max_size=6)  # hours before NOW at which entries were dropped


@settings(max_examples=60)
@given(AGES, st.integers(1, 3650), st.lists(st.integers(0, int(TRASH_HOLD_S) - 1), max_size=6))
def test_a_clock_that_is_wrong_for_less_than_a_week_deletes_nothing_young(ages, ahead, inside):
    """However far the clock jumps and whatever the passes meanwhile see, an entry that is within its days by the clock
    before and after the jump is still in the file."""
    entries = [trashed(i, NOW - hours * 3600) for i, hours in enumerate(ages)]
    wrong = [NOW + ahead * DAY + s for s in sorted(inside)]
    left, _ = passes(entries, [NOW, *wrong, NOW + 60, NOW + 120])
    young = {e.pin.core.id for e in entries if (expires_ts(e, 30) or 0) >= NOW + 120}
    assert young <= set(left)


@settings(max_examples=60)
@given(AGES, st.floats(60, 2 * DAY))
def test_a_steady_clock_deletes_every_entry_within_two_weeks_of_its_day(ages, every):
    """No entry stays for ever: with a pass at least every two days, each is gone two holds and a few passes after its
    days are over, and none goes before them."""
    entries = [trashed(i, NOW - hours * 3600) for i, hours in enumerate(ages)]
    step = max(every, 6 * 3600)
    clocks = [NOW + step * i for i in range(int((30 * DAY + 2 * TRASH_HOLD_S) / step) + 4)]
    left, gone = passes(entries, clocks)
    assert left == []
    for now, entries_gone in zip(clocks, gone, strict=True):
        for entry in entries_gone:
            over = expires_ts(entry, 30) or 0
            assert over < now
            assert now <= max(over, NOW) + 2 * TRASH_HOLD_S + 3 * step


class StateGoneBad(AccessBase):
    """The same through the server's own requests and upkeep, over a real state folder."""

    def upkeep(self, ahead=0.0):
        """One upkeep pass with the clock `ahead` seconds from now -> what it said on stderr."""
        said = io.StringIO()
        now = time.time() + ahead
        with redirect_stderr(said), mock.patch("limn.pins.maintenance.time.time", return_value=now):
            ps.APP.assembly.pins.startup.maintain()
        return said.getvalue()

    def new_pin(self, note):
        """The number of a pin Alice leaves."""
        status, answer = self.call(
            "POST", "/api/pin", {"file": str(self.main), "lo": 4, "hi": 5, "page": 1, "note": note}, ALICE
        )
        self.assertEqual(status, 200)
        return answer["id"]

    def trash_ids(self):
        """The numbers GET /api/pins/dropped lists."""
        return [row["id"] for row in self.call("GET", "/api/pins/dropped", None, ALICE)[1]["dropped"]]

    def test_a_clock_a_year_ahead_empties_no_trash(self):
        """The year passes for upkeep and for a write; the pin is out of sight meanwhile, the log says why, and it is
        back with the clock."""
        pid = self.new_pin("dropped today")
        self.call("POST", "/api/pins/%d/drop" % pid, None, ALICE)
        said = self.upkeep(YEAR)
        self.assertIn("If the clock is wrong", said)
        with mock.patch.object(ps.time, "time", return_value=time.time() + YEAR):
            other = self.new_pin("while the clock is wrong")
            self.call("POST", "/api/pins/%d/drop" % other, None, ALICE)
            self.assertNotIn(pid, self.trash_ids())
        self.upkeep(YEAR + 6 * DAY)
        self.upkeep()
        self.assertIn(pid, self.trash_ids())
        self.assertFalse(ps.APP.C.state.joinpath("pins.dropped.due").exists())

    def test_a_backup_put_back_while_the_server_runs_gives_no_number_twice(self):
        """Yesterday's files take the place of today's under a running server: today's pin is gone with them, but its
        number stays given out, also for a server started later."""
        self.new_pin("yesterday")
        state = ps.APP.C.state
        backup = state.parent / "backup"
        shutil.copytree(state, backup)
        today = self.new_pin("today")
        shutil.rmtree(state)
        shutil.copytree(backup, state)
        said = self.upkeep()
        self.assertIn("pins.seq went back to #%d although #%d was given out" % (today - 1, today), said)
        self.assertEqual((state / "pins.seq").read_text(), str(today))
        self.assertEqual(self.new_pin("next"), today + 1)

    def test_a_new_pin_right_after_the_backup_is_put_back_gets_a_new_number(self):
        """No upkeep pass has to come between."""
        self.new_pin("yesterday")
        seq = ps.APP.C.state / "pins.seq"
        old = seq.read_text(), ps.APP.C.pins_jsonl.read_text()
        today = self.new_pin("today")
        seq.write_text(old[0])
        ps.APP.C.pins_jsonl.write_text(old[1])
        with redirect_stderr(io.StringIO()):
            self.assertEqual(self.new_pin("next"), today + 1)
