"""The pin files after something outside Limn changed them or the clock (docs/handbook/domain.md §저장소 안전성).

A clock that jumps must not empty the Trash for good, a backup put back must not make a number be given out twice, and
a pins.jsonl that lost its pins must not take their notes out of pins.md without a copy and a sentence.

Run: uv run pytest -q src/limn/pins/tests/test_state_gone_bad.py
"""

import io
import json
import shutil
import time
from contextlib import redirect_stderr
from unittest import mock

import pytest
from hypothesis import given, settings, strategies as st

from limn.pins.listing.render import code_fence
from limn.pins.model import TrashedPin
from limn.pins.retention import TRASH_HOLD_S, DueNow, due_now, expires_ts
from limn.pins.work_list_parse import listed_ids

from helpers import ps, records, write_records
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


def test_a_note_from_after_now_counts_for_nothing():
    """The clock that made it has been put back since: the pass keeps every entry and begins to count from now."""
    old = trashed(1, NOW - 31 * DAY)
    assert due_now([old], 30, NOW, NOW + 1) == DueNow([old], NOW)


def test_entries_past_their_days_since_the_note_get_a_note_of_their_own():
    """The pass that deletes what the old note was about notes the others at once, so that they wait one hold, not one
    hold from the pass after."""
    old, later = trashed(1, NOW - 40 * DAY), trashed(2, NOW - 31 * DAY)
    assert due_now([old, later], 30, NOW, NOW - TRASH_HOLD_S) == DueNow([later], NOW)


def test_the_numbers_of_a_work_list_are_those_of_its_tables():
    """Rows count below a table's header alone: the text of a suggested edit may be a table of the manuscript."""
    text = "\n".join(
        [
            "| 5 | a row above every header |",
            "# 수정 요청 핀",
            "| # | 쪽 | 위치 | 범위 | 메모 |",
            "|---|---|---|---|---|",
            "| 3 | p.1 | `a.tex` L1 | 줄 | one |",
            "| 14 · 처리 중(x) | p.1 | `a.tex` L1 | 줄 | two |",
            "",
            "```",
            "| 7 | a row of the manuscript |",
            "```",
            "| 8 | a row behind the edit's text |",
            "| # | 위치 | 확인할 사람 | 닫을 때 남긴 답 |",
            "|---|---|---|---|",
            "| 21 | `a.tex` | A | done |",
            "a line that is no row",
            "| 9 | a row behind it |",
        ]
    )
    assert listed_ids(text) == {3, 14, 21}
    assert listed_ids("| # | 쪽 |\n|---|---|\n| — | — | 열린 핀 없음 | | |") == set()


@pytest.mark.parametrize("before", ["", "```\nshorter fence\n```\n", "~~~\n"])
def test_a_table_in_a_suggested_edit_names_no_pin(before):
    """The text may be a table of the manuscript with a header like ours, and may hold fences of its own, which are
    shorter than the one around it."""
    text = before + "| # | case |\n|---|---|\n| 10 | dry air |"
    fence = code_fence(text)
    listed = (
        "| # | 쪽 |\n|---|---|\n| 3 | p.1 |\n\n## 제안 문안\n\n%s\n%s\n%s\n\n| # | 위치 |\n|---|---|\n| 21 | `a.tex` |"
    )
    assert listed_ids(listed % (fence, text, fence)) == {3, 21}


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

    def lost_lists(self):
        """The copies of pins.md kept because it named pins that are gone."""
        return sorted(ps.APP.C.state.glob("pins.md.lost-*.bak"))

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
        self.assertIn("the next pin is #%d." % (today + 1), said)
        self.assertEqual((state / "pins.seq").read_text(), str(today))
        self.assertEqual(self.new_pin("next"), today + 1)

    def test_a_number_file_that_goes_missing_while_the_server_runs_is_written_again(self):
        """The warning says that it holds nothing now, and which number comes next."""
        last = self.new_pin("the last one")
        seq = ps.APP.C.state / "pins.seq"
        seq.unlink()
        self.assertIn("pins.seq went back to nothing although #%d was given out" % last, self.upkeep())
        self.assertEqual(seq.read_text(), str(last))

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

    def test_an_emptied_pins_file_leaves_its_notes_in_a_copy(self):
        """Whether upkeep, a new pin or a start comes first, the notes that only pins.md still has are kept and the log
        names the pins; the next pass has nothing more to say."""

        def write():
            """A new pin."""
            self.new_pin("after")
            return ""

        def start():
            """What a start does with pins.md before its first upkeep pass."""
            ps.APP.assembly.pins.startup.render_markdown()
            return ""

        for after in (self.upkeep, write, start):
            for damage in ("", None):
                with self.subTest(after=after.__name__, damage=damage):
                    for copy in self.lost_lists():
                        copy.unlink()
                    pid = self.new_pin("words nobody has elsewhere")
                    if damage is None:
                        ps.APP.C.pins_jsonl.unlink()
                    else:
                        ps.APP.C.pins_jsonl.write_text(damage)
                    said = io.StringIO()
                    with redirect_stderr(said):
                        told = after()
                    self.assertIn("pins.jsonl no longer holds", told + said.getvalue())
                    self.assertIn("#%d" % pid, told + said.getvalue())
                    (copy,) = self.lost_lists()
                    self.assertIn("words nobody has elsewhere", copy.read_text(encoding="utf-8"))
                    self.assertNotIn("no longer holds", self.upkeep())
                    self.assertEqual(len(self.lost_lists()), 1)

    def test_what_people_delete_themselves_is_not_called_lost(self):
        """A drop, a purge, a restore, a closed pin and a clear change the list without a copy or a sentence."""
        self.set_people([{"login": "alice@example.com", "name": "Alice", "role": "owner"}])
        said = io.StringIO()
        with redirect_stderr(said):
            a, b, c = (self.new_pin(note) for note in ("a", "b", "c"))
            for path, body in (
                ("/api/pins/%d/drop" % a, None),
                ("/api/pins/%d/purge" % a, None),
                ("/api/pins/%d/drop" % b, None),
                ("/api/pins/%d/restore" % b, None),
                ("/api/pins/%d/close" % c, {"reply": "done"}),
                ("/api/clear", {"confirm": "clear all pins"}),
            ):
                self.assertEqual(self.call("POST", path, body, ALICE)[0], 200, path)
        self.assertNotIn("no longer holds", said.getvalue() + self.upkeep())
        self.assertEqual(self.lost_lists(), [])

    def test_a_list_drawn_before_a_drop_was_finished_is_not_called_lost(self):
        """A process that dies between pins.jsonl and pins.md leaves a list that still names the dropped pin; its Trash
        copy accounts for it at the next start."""
        pid = self.new_pin("dropped")
        before = ps.APP.C.pins_md.read_bytes()
        self.call("POST", "/api/pins/%d/drop" % pid, None, ALICE)
        ps.APP.C.pins_md.write_bytes(before)
        self.assertNotIn("no longer holds", self.upkeep())
        self.assertEqual(self.lost_lists(), [])
        self.assertEqual(json.loads(ps.APP.C.dropped.read_text())["id"], pid)

    def test_two_pins_of_one_number_are_listed_each_at_its_own_place(self):
        """A pins.jsonl put together from two (a merge, a line pasted back) may hold a number twice. Each row of pins.md
        names its own pin's place, a pin on a PDF may share the number of one on lines that overlap others, and a save
        about another pin keeps every line."""
        line = {"file": str(self.main), "page": 1, "doc": "main", "rev": 0}
        region = {"pdf": "/ms/review.pdf", "page": 2, "frac": [0.1, 0.2, 0.5, 0.1], "kind": "region", "doc": "main"}
        stored = [
            {"id": 1, **line, "lo": 4, "hi": 5, "note": "the first"},
            {"id": 2, **line, "lo": 4, "hi": 4, "note": "inside it"},
            {"id": 1, **line, "lo": 8, "hi": 8, "note": "the second"},
            {"id": 1, **region, "note": "on a page"},
        ]
        write_records(stored)
        code, d = self.call("POST", "/api/pins/2/reply", {"text": "ok"}, headers=ALICE)
        self.assertEqual(code, 200, d)
        text = ps.APP.C.pins_md.read_text(encoding="utf-8")
        for place, note in (
            ("main.tex L4-L5", "the first"),
            ("main.tex L8-L8", "the second"),
            ("쪽 2, 영역", "on a page"),
        ):
            row = next(line for line in text.splitlines() if line.endswith("%s |" % note))
            self.assertIn(place, row)
        self.assertEqual([r["note"] for r in records(ps.APP.read_pins()[0])], [r["note"] for r in stored])
