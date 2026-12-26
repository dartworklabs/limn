"""A manuscript folder that was renamed or moved finds the pins it was left with (docs/handbook/operations.md §원고를 옮길 때).

Run: uv run pytest -q src/limn/administration/tests/test_earlier_state.py
"""

import json
from pathlib import Path

import pytest

from limn.administration.doctor_scan_service import kind_of
from limn.administration.doctor_state_service import state_for
from limn.administration.doctor_values import Candidate
from limn.administration.earlier_state_service import earlier_lines, earlier_states
from limn.runtime.startup import state_dir

from helpers_office import docx

SAID = "The pump was opened and cleaned before the winter."
MAIN = "\\documentclass{article}\n\\begin{document}\n%s\n\\end{document}\n" % SAID


@pytest.fixture
def paper(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A manuscript with one pin, served once at its first path."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    folder = tmp_path / "paper"
    folder.mkdir()
    (folder / "main.tex").write_text(MAIN)
    leave(folder)
    return folder


def usual(manuscript: Path) -> Path:
    """The state folder `limn serve` takes for a manuscript folder."""
    return state_dir(None, manuscript, manuscript.parent / "data")


def leave(manuscript: Path, head: str = SAID, name: str = "main.tex") -> Path:
    """Leave a pin on the third line of a file, as a server of the folder does."""
    state = usual(manuscript)
    state.mkdir(parents=True, exist_ok=True)
    row = {"id": 1, "file": str(manuscript / name), "file_rel": name, "lo": 3, "hi": 3}
    (state / "pins.jsonl").write_text(json.dumps({**row, "anchor": {"head": head, "tail": head}}) + "\n")
    return state


def lines(manuscript: Path) -> str:
    """What `limn serve` adds to its summary for this folder."""
    return "\n".join(earlier_lines(usual(manuscript), manuscript, manuscript.parent / "data"))


def test_a_renamed_folder_is_told_where_its_pins_are(paper: Path) -> None:
    """The old path, the number of pins, and the option that brings them back."""
    new = paper.rename(paper.with_name("final version"))
    said = lines(new)
    assert "%s before, and its pins (1)" % paper in said
    assert "--state-dir %s" % usual(paper) in said


def test_nothing_is_said_where_nothing_is_missed(paper: Path) -> None:
    """The folder at its first path, a renamed one that has pins of its own by now, and a state folder that was asked for."""
    assert lines(paper) == ""
    new = paper.rename(paper.with_name("new"))
    assert earlier_lines(paper.parent / "asked", new, paper.parent / "data") == []
    leave(new)
    assert lines(new) == ""


def test_a_second_clone_is_not_told_to_take_the_pins_of_the_first(paper: Path) -> None:
    """The first is still there, and its server keeps its pins."""
    other = paper.with_name("clone")
    other.mkdir()
    (other / "main.tex").write_text(MAIN)
    assert lines(other) == ""


@pytest.mark.parametrize("head", ["Another paper says something else in its main file.", "\\hline"])
def test_the_pins_of_another_paper_are_not_offered(paper: Path, head: str) -> None:
    """Every paper has a main.tex, and many have the same rule of a table in it."""
    leave(paper, head)
    new = paper.rename(paper.with_name("new"))
    (new / "main.tex").write_text(MAIN + "\\hline\n")
    assert lines(new) == ""


def test_damaged_and_foreign_folders_are_passed_over(paper: Path) -> None:
    """A folder without pins, a file that is no JSON, and pins that say no path below the manuscript."""
    new = paper.rename(paper.with_name("new"))
    serve = usual(paper).parent
    for name, text in {
        "a": None,
        "b": "{\n[]\n\x00",
        "c": '{"file": "/x/main.tex", "file_rel": "../main.tex"}\n',
    }.items():
        (serve / name).mkdir()
        if text is not None:
            (serve / name / "pins.jsonl").write_text(text)
    assert [state.folder for state in earlier_states(new, paper.parent / "data")] == [usual(paper)]


def test_a_word_document_and_a_folder_with_brackets_are_known_again(paper: Path) -> None:
    """The text of a .docx is in its paragraphs, and [1] in a path is no pattern."""
    for name, data in {"paper.docx": docx("A title.", "", SAID), "draft[1]/main.tex": MAIN.encode()}.items():
        state = leave(paper, name=name)
        new = paper.rename(paper.with_name("new"))
        (new / name).parent.mkdir(exist_ok=True)
        (new / name).write_bytes(data)
        (new / "main.tex").unlink(missing_ok=True)
        assert [found.folder for found in earlier_states(new, paper.parent / "data")] == [state], name
        new.rename(paper)


def test_a_file_behind_a_link_out_of_the_folder_is_not_read(paper: Path) -> None:
    """Limn reads nothing outside the manuscript folder."""
    new = paper.rename(paper.with_name("new"))
    (new / "main.tex").rename(paper.parent / "elsewhere.tex")
    (new / "main.tex").symlink_to(paper.parent / "elsewhere.tex")
    assert lines(new) == ""


def test_doctor_puts_the_old_folder_into_its_command(paper: Path) -> None:
    """The command it prints for the renamed folder brings the pins back, unless a server has them now."""
    old = usual(paper)
    new = paper.rename(paper.with_name("new"))
    kind = kind_of(new / "main.tex")
    assert kind is not None
    key, state = state_for(Candidate(new / "main.tex", kind), new, ())
    assert (key, state.folder, state.default, state.holds_pins) == ("main", old, usual(new), True)
    assert state_for(Candidate(new / "main.tex", kind), new, (old,))[1].folder == usual(new)
