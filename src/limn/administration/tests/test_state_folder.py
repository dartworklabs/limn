"""What `limn doctor` and `limn status` find wrong with the access files of a state folder and with the folder, and how
they print it (docs/handbook/operations.md §백업과 되살리기).

Run: uv run pytest -q src/limn/administration/tests/test_state_folder.py
"""

import json
import os
from pathlib import Path

import pytest
from hypothesis import given, strategies as st

from limn import cli
from limn.administration.audit_parse import RecordedAccess, recorded_access
from limn.administration.state_folder_application import state_troubles
from limn.administration.state_folder_service import trouble_lines
from limn.runtime.trouble import Trouble

PEOPLE = {"version": 1, "people": [{"login": "alice@example.com", "name": "Alice", "role": "owner"}]}


def no_pins(_state):
    """The pins check of these tests, which finds nothing."""
    return ()


def told(state):
    """Everything the check says about the folder, as one text."""
    return "\n".join("%s\n%s" % (one.what, one.do) for one in state_troubles(state, no_pins))


def pressed(managed):
    """The audit line that one press of the access switch leaves."""
    return json.dumps({"action": "access_managed", "details": {"managed": managed, "by": "alice@example.com"}}) + "\n"


def changed(action, login, role=None):
    """The audit line of one change of a member."""
    details = {"login": login} if role is None else {"login": login, "role": role}
    return json.dumps({"action": action, "details": details}) + "\n"


@pytest.fixture
def state(tmp_path):
    """The folder of an instance that is limited to its member list."""
    folder = tmp_path / "state"
    folder.mkdir()
    (folder / "people.json").write_text(json.dumps(PEOPLE))
    (folder / "access.json").write_text(json.dumps({"version": 1, "managed": True}))
    (folder / "tokens.json").write_text(json.dumps({"tokens": []}))
    (folder / "audit.jsonl").write_text(pressed(False) + pressed(True))
    return folder


def test_a_folder_that_is_whole_or_not_there_yet_has_no_trouble(state, tmp_path):
    """The folder of a server that has not run is no trouble."""
    assert told(state) == told(tmp_path / "none") == ""


@pytest.mark.parametrize(
    ("name", "meaning"),
    [
        ("people.json", "nobody from another device is more than a viewer"),
        ("access.json", "Everybody from another device is refused"),
        ("tokens.json", "No agent token is accepted"),
    ],
)
@pytest.mark.parametrize("damage", ["", '{"version": 1, "peo', "[]"])
def test_a_damaged_access_file_is_told_with_what_it_means(state, name, meaning, damage):
    """Each of the three closes something, and the sentence says what."""
    (state / name).write_text(damage)
    assert str(state / name) in told(state)
    assert meaning in told(state)
    assert "from a backup" in told(state)


def test_a_member_list_that_no_longer_decides_is_told(state):
    """access.json is gone although the last press of the switch turned it on: more people come in than the owner said. It
    is no trouble when the last press turned it off, or when nobody ever pressed it."""
    (state / "access.json").unlink()
    assert "the list no longer decides who comes in" in told(state)
    (state / "audit.jsonl").write_text(pressed(True) + "{ cut\n" + pressed(False))
    assert told(state) == ""
    (state / "audit.jsonl").unlink()
    assert told(state) == ""


@pytest.mark.parametrize("managed", [True, False])
@pytest.mark.parametrize(
    ("log", "row", "told_when_managed", "told_otherwise"),
    [
        ([("member_added", "editor"), ("member_role", "viewer")], "editor", True, True),
        ([("member_added", "editor"), ("member_role", "viewer")], "viewer", False, False),
        ([("member_added", "viewer"), ("member_role", "editor")], "viewer", False, False),
        ([("member_added", "viewer")], None, False, True),  # without a row: refused, or an editor as anybody is
        ([("member_added", "editor")], None, False, False),
        ([("member_added", "viewer"), ("member_removed", None)], "viewer", True, False),
        ([("member_added", "viewer"), ("member_removed", None)], None, False, False),
        ([], "editor", False, False),
    ],
)
def test_an_older_member_list_is_told_when_it_gives_more(state, managed, log, row, told_when_managed, told_otherwise):
    """Yesterday's people.json put back gives a login more than the last recorded change did. Less, or as much, is not
    said: nobody gains by it."""
    bob = "bob@example.com"
    (state / "access.json").write_text(json.dumps({"version": 1, "managed": managed}))
    (state / "audit.jsonl").write_text("".join(changed(action, bob, role) for action, role in log))
    rows = [*PEOPLE["people"], *([] if row is None else [{"login": bob, "name": "Bob", "role": row}])]
    (state / "people.json").write_text(json.dumps({"version": 1, "people": rows}))
    said = told(state)
    assert ("makes %s" % bob in said) is (told_when_managed if managed else told_otherwise)
    assert "alice@example.com" not in said


def test_a_member_list_that_is_gone_is_told_once_roles_were_given(state):
    """What its loss means depends on the switch. Without a recorded role there is nothing to miss."""
    (state / "people.json").unlink()
    assert told(state) == ""
    (state / "audit.jsonl").write_text(pressed(True) + changed("member_added", "bob@example.com", "viewer"))
    assert "the member list lets nobody in" in told(state)
    (state / "access.json").write_text(json.dumps({"version": 1, "managed": False}))
    assert "whoever comes in is an editor, the viewers too" in told(state)


@given(
    st.lists(
        st.one_of(
            st.binary(max_size=30),
            st.sampled_from(
                [
                    b'{"action": "member_added", "details": {"login": 5, "role": []}}',
                    b'{"action": ["x"], "details": {}}',
                    b'{"action": "access_managed", "details": {"managed": "yes"}}',
                ]
            ),
        ),
        max_size=5,
    )
)
def test_no_line_of_the_log_stops_the_check(lines):
    """Whatever the log holds, it is read to its end; nothing but a true switch and text roles count."""
    assert recorded_access(lines) == RecordedAccess(False, {})


def test_the_copy_of_a_sync_program_is_told(state):
    """Two machines changed the roles, and one of the changes is not in force."""
    copy = state / "people.sync-conflict-20260102-030405-ABCDEFG.json"
    copy.write_text(json.dumps(PEOPLE))
    assert str(copy) in told(state)
    assert "one change is not in force" in told(state)


@pytest.mark.skipif(os.geteuid() == 0, reason="root may write everywhere")
def test_a_folder_that_may_not_be_written_or_read_is_told(state):
    """Read-only and closed folders alike, without an exception."""
    try:
        for mode, may_not in ((0o500, "write"), (0o000, "open")):
            state.chmod(mode)
            assert "may not %s %s" % (may_not, state) in told(state)
    finally:
        state.chmod(0o700)


def test_a_folder_whose_drive_is_away_is_told(tmp_path):
    """A link that leads nowhere is not the folder of a server that has not run yet."""
    (tmp_path / "state").symlink_to(tmp_path / "away")
    assert "Connect the drive" in told(tmp_path / "state")


def test_a_check_that_fails_leaves_the_others(state):
    """What cannot be listed for the pins is told, and the access files are looked at all the same."""
    (state / "people.json").write_text("")

    def broken(folder: Path):
        """A pins check that meets an unreadable folder."""
        raise PermissionError(13, "Permission denied", str(folder))

    said = [one.what for one in state_troubles(state, broken)]
    assert "Permission denied" in said[0]
    assert "people.json" in said[1]


def test_the_lines_put_what_to_do_below_what_is_wrong():
    """A long sentence goes on under its first word, and a path is never cut."""
    path = "/srv/" + "x" * 150
    lines = trouble_lines([Trouble("One is wrong. " * 12, "Correct %s." % path)])
    assert lines[0].startswith("! One is wrong.")
    assert lines[1].startswith("  ") and not lines[1].startswith("  →")
    assert any(path in line for line in lines)
    assert next(line for line in lines if "→" in line).startswith("  → Correct")


def test_the_command_line_looks_at_pins_and_access_files_alike(state):
    """`limn status` gets both from one call."""
    (state / "pins.seq").write_text("4")
    (state / "tokens.json").write_text("")
    said = " ".join(line.strip() for line in cli.state_check(state))
    assert "holds no pin, although the numbers up to #4 were given out" in said
    assert "No agent token is accepted" in said
