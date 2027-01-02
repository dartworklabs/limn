"""What `limn doctor` and `limn status` find wrong with the pin files of a state folder, and that they find nothing wrong
with one that Limn wrote (docs/handbook/domain.md §저장소 안전성).

Run: uv run pytest -q src/limn/pins/tests/test_folder_check.py
"""

import io
import json
import os
import shutil
import time
from contextlib import redirect_stderr
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from limn.pins.folder_check_application import pin_folder_troubles
from limn.pins.retention import TRASH_HOLD_S
from limn.platform.sync_copies import copied_file

from helpers import ps
from helpers_access import ALICE, AccessBase

DAY = 86400.0
PIN = {"id": 1, "file": "/paper/main.tex", "lo": 1, "hi": 2, "page": 1, "note": "first"}


def row(pid, **more):
    """One stored line of pin pid."""
    return json.dumps({**PIN, "id": pid, **more}) + "\n"


def told(state):
    """Everything the check says about the folder, as one text."""
    return "\n".join("%s\n%s" % (one.what, one.do) for one in pin_folder_troubles(state))


@pytest.fixture
def state(tmp_path):
    """A state folder with the pins 1 and 2, as its files stand after a write."""
    folder = tmp_path / "state"
    folder.mkdir()
    (folder / "pins.jsonl").write_text(row(1) + row(2))
    (folder / "pins.seq").write_text("2")
    (folder / "pins.md").write_text("| # | 쪽 |\n|---|---|\n| 1 | p.1 |\n| 2 | p.1 |\n")
    return folder


def test_a_folder_that_is_whole_or_not_there_yet_has_no_trouble(state, tmp_path):
    """Neither does an empty folder that a server has just made."""
    (tmp_path / "new").mkdir()
    assert [told(folder) for folder in (state, tmp_path / "new", tmp_path / "none")] == ["", "", ""]


def test_a_line_that_cannot_be_read_is_named(state):
    """A cut or changed line is named by its number, and nothing is said on stderr or written."""
    (state / "pins.jsonl").write_text(row(1) + row(2)[:20] + "\n" + row(3))
    before = {path: path.read_bytes() for path in state.iterdir()}
    said = told(state)
    assert "line 2 of %s cannot be read" % (state / "pins.jsonl") in said
    assert "from a backup" in said
    assert {path: path.read_bytes() for path in state.iterdir()} == before


@pytest.mark.parametrize("damage", ["", None])
def test_an_emptied_file_names_the_pins_and_where_their_notes_are(state, damage):
    """The work list still has the words, before a write as well as after one kept a copy of it."""
    if damage is None:
        (state / "pins.jsonl").unlink()
    else:
        (state / "pins.jsonl").write_text(damage)
    assert "no longer holds #1, #2" in told(state)
    assert str(state / "pins.md") in told(state)
    (state / "pins.md").rename(state / "pins.md.lost-20260102-030405.bak")
    assert str(state / "pins.md.lost-20260102-030405.bak") in told(state)


def test_an_emptied_file_without_any_list_is_told_by_the_numbers(state):
    """Nothing names the pins any more, but numbers were given out."""
    (state / "pins.jsonl").write_text("")
    (state / "pins.md").unlink()
    assert "holds no pin, although the numbers up to #2 were given out" in told(state)


@pytest.mark.parametrize("name", ["pins.jsonl", "pins.dropped.jsonl", "pins.seq"])
def test_a_folder_in_the_place_of_a_file_is_named(state, name):
    """So is a link to a file that is away."""
    (state / name).unlink(missing_ok=True)
    (state / name).mkdir()
    assert "%s cannot be read" % (state / name) in told(state)
    (state / name).rmdir()
    if name != "pins.seq":
        (state / name).symlink_to(state / "away" / name)
        assert "%s cannot be read" % (state / name) in told(state)


def test_a_copy_kept_of_damaged_lines_stays_named_until_it_is_moved(state):
    """After the server wrote the file again, the damaged words are in the copy alone."""
    copy = state / "pins.jsonl.corrupt-20260102-030405.bak"
    copy.write_text(row(1) + "{\n")
    assert "line 2 of %s could not be read" % copy in told(state)
    copy.unlink()
    assert told(state) == ""


def test_two_pins_with_one_number_are_named(state):
    """What a backup put back under a running server left behind before numbers were kept."""
    (state / "pins.jsonl").write_text(row(1) + row(2) + row(2, note="another"))
    assert "More than one pin has the number #2" in told(state)


@pytest.mark.parametrize(
    ("name", "origin"),
    [
        ("pins.sync-conflict-20260102-030405-ABCDEFG.jsonl", "pins.jsonl"),
        ("pins (alice's conflicted copy 2026-01-02).jsonl", "pins.jsonl"),
        ("pins 2.jsonl", "pins.jsonl"),
        ("pins-laptop.jsonl", "pins.jsonl"),
        ("pins.jsonl", None),
        ("pins.dropped.jsonl", None),
        ("pins_20260102.jsonl.bak", None),
        ("pins.jsonl.corrupt-20260102-030405.bak", None),
    ],
)
def test_the_copy_of_a_sync_program_is_told_from_limns_own_files(name, origin):
    """By the names that Syncthing, Dropbox, iCloud and OneDrive give."""
    assert copied_file(name, ("pins.jsonl",)) == origin


def test_a_synced_folder_names_the_pins_that_only_the_copy_has(state):
    """The other machine's pin is in the copy, and this machine's list does not show it."""
    copy = state / "pins.sync-conflict-20260102-030405-ABCDEFG.jsonl"
    copy.write_text(row(1) + row(7))
    assert "#7 is only in the copy" in told(state)
    copy.unlink()
    trash = state / "pins.dropped.sync-conflict-20260102-030405-ABCDEFG.jsonl"
    trash.write_text(row(8, dropped_at="2026-01-02 03:04:05", dropped_by={"login": "a", "name": "A"}))
    assert "#8 is only in the copy" in told(state)


def test_a_file_from_tomorrow_points_to_the_clock(state):
    """A minute ahead is a clock like any other; a year ahead is a wrong one."""
    os.utime(state / "pins.jsonl", (time.time() + 60,) * 2)
    assert told(state) == ""
    os.utime(state / "pins.jsonl", (time.time() + 365 * DAY,) * 2)
    assert "the clock is wrong now or was then" in told(state)


def test_the_trash_that_waits_because_of_the_clock_is_told_only_when_the_clock_is_suspect(state):
    """An entry that upkeep found on the day it expired is an ordinary one; one that was a year over is told with the day
    it goes."""
    now = time.time()
    for over, expected in ((60.0, False), (335 * DAY, True)):
        at = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 30 * DAY - over))
        (state / "pins.dropped.jsonl").write_text(row(3, dropped_at=at, dropped_by={"login": "a"}))
        (state / "pins.dropped.due").write_text(str(int(now)))
        assert ("If the clock is wrong" in told(state)) is expected
    until = time.strftime("%Y-%m-%d", time.localtime(now + TRASH_HOLD_S))
    assert until in told(state)


@settings(max_examples=150, deadline=None)
@given(
    st.sampled_from(["pins.jsonl", "pins.dropped.jsonl", "pins.seq", "pins.md", "pins.dropped.due"]),
    st.binary(max_size=60),
)
def test_no_content_stops_the_check(tmp_path_factory, name, content):
    """Whatever bytes a file holds, the check ends with an answer."""
    folder = tmp_path_factory.mktemp("any")
    (folder / "pins.jsonl").write_text(row(1))
    (folder / name).write_bytes(content)
    pin_folder_troubles(folder)
    shutil.rmtree(folder)


class WrittenByLimn(AccessBase):
    """The check on the folder of a server in use."""

    def test_what_people_do_leaves_no_trouble(self):
        """Pins made, dropped, restored, closed, purged and cleared, after each step."""
        self.set_people([{"login": "alice@example.com", "name": "Alice", "role": "owner"}])
        state = Path(ps.APP.C.state)
        ids = []
        with redirect_stderr(io.StringIO()):
            for note in ("a", "b", "c", "d"):
                body = {"file": str(self.main), "lo": 4, "hi": 5, "page": 1, "note": note}
                ids.append(self.call("POST", "/api/pin", body, ALICE)[1]["id"])
                self.assertEqual(told(state), "")
            for path, body in (
                ("/api/pins/%d/drop" % ids[0], None),
                ("/api/pins/%d/purge" % ids[0], None),
                ("/api/pins/%d/drop" % ids[1], None),
                ("/api/pins/%d/restore" % ids[1], None),
                ("/api/pins/%d/close" % ids[2], {"reply": "done"}),
                ("/api/clear", {"confirm": "clear all pins"}),
            ):
                self.assertEqual(self.call("POST", path, body, ALICE)[0], 200, path)
                self.assertEqual(told(state), "", path)
