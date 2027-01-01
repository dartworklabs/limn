"""Before an older Limn is installed, what it cannot do with the documents and pins here is told."""

import json

import pytest

from limn.administration.older_version_parse import open_paragraph_pins, release
from limn.administration.older_version_service import first_served, in_the_way, main

WORD_TOO = "ms=본문:main.tex;wd=보고서:docs/Report.DOCX"


@pytest.fixture
def pins(tmp_path):
    """A function that stores these records in the state folder tmp_path, and a line that was cut off."""

    def store(*rows):
        text = "".join(json.dumps(row) + "\n" for row in rows) + '{"id": 9, "fi'
        (tmp_path / "pins.jsonl").write_text(text, encoding="utf-8")

    store()
    return store


@pytest.mark.parametrize(
    ("path", "first"),
    [
        ("main.tex", (0, 1, 0)),
        ("reply.pdf", (0, 1, 0)),
        ("", (0, 1, 0)),
        ("figs/figures.limnmap.json", (0, 3, 8)),
        ("notes.md", (0, 4, 48)),
        ("data.json", (0, 4, 51)),
        ("Notes.TXT", (0, 4, 51)),
        ("plan::ch/main.typ", (0, 4, 78)),
        ("report.hwpx", (0, 6, 0)),
        ("Report.DOCX", (0, 6, 0)),
    ],
)
def test_a_document_needs_the_release_that_first_served_its_kind(path, first):
    """The kind is the suffix in any case, and an element map is a figure though it ends in .json."""
    assert first_served(path) == first


def test_only_a_tag_of_a_release_names_one():
    """A branch, a commit or a candidate says nothing about what it can do."""
    assert (release("v0.5.3"), release("0.10.0")) == ((0, 5, 3), (0, 10, 0))
    assert [release(ref) for ref in ("main", "v0.6.0-rc1", "0.5", "abc1234")] == [None] * 4


def test_only_open_pins_on_hwp_and_word_files_stop_the_writes():
    """A closed pin and one waiting for review are not placed again, and a damaged line is no pin."""
    word = {"file": "/paper/word.docx"}
    rows = [
        {"id": 1, "file": "/paper/main.tex"},
        {"id": 2, **word},
        {"id": 3, **word, "done": True},
        {"id": 4, **word, "review": True},
        {"id": 5, "file": "/paper/REPORT.HWP"},
        {"id": 6, "file": None},
    ]
    text = "\n".join(["", "[]", "{broken", *map(json.dumps, rows)])
    assert open_paragraph_pins(text) == [2, 5]


@pytest.mark.parametrize(("target", "told"), [((0, 4, 49), 0), ((0, 4, 50), 1), ((0, 5, 3), 1), ((0, 6, 0), 0)])
def test_pins_are_told_of_only_for_the_releases_whose_writes_they_stop(pins, tmp_path, target, told):
    """Before 0.4.50 such a file was read as it is, and from 0.6.0 on by its paragraphs."""
    pins({"id": 7, "file": "/paper/word.docx"})
    assert len(in_the_way(target, "paper", tmp_path, [("main", "main.tex")])) == told


def test_going_back_names_each_document_and_pin_and_what_to_do_first(pins, tmp_path, capsys):
    """v0.5.3 did not start with the Word document and, without it, answered every pin write with a server error."""
    pins({"id": 1, "file": "/paper/main.tex"}, {"id": 2, "file": "/paper/docs/Report.DOCX"})
    other = ["notes", str(tmp_path / "none"), "", "plan.typ", ""]
    assert main(["v0.5.3", "0.8.0", "paper", str(tmp_path), WORD_TOO, "", "", *other]) == 1
    assert capsys.readouterr().err.splitlines() == [
        "limn: 0.5.3 cannot go on with everything that is here:",
        "  paper: it saves no pin at all while pins on HWP or Word files are open (#2) - close or delete them",
        "  paper: it does not start with the document wd (Report.DOCX needs 0.6.0) - limn doc remove paper wd",
    ]


def test_pins_that_the_old_version_loses_are_named(pins, tmp_path, capsys):
    """0.5.0 and before write U+2028 raw into pins.jsonl and end the line there when they read it. The pin may stand in the
    Trash, and the character in a reply."""
    pins(
        {"id": 3, "thread": [{"text": "above\u2028below"}], "done": True, "file": "/paper/main.tex"},
        {"id": 4, "note": "two\nlines", "file": "/paper/main.tex"},
    )
    trash = json.dumps({"id": 5, "note": "a\x85b"}, ensure_ascii=False)
    (tmp_path / "pins.dropped.jsonl").write_text(trash + "\n", encoding="utf-8")
    here = ["0.8.0", "paper", str(tmp_path), "", "main.tex", ""]
    assert main(["v0.5.0", *here]) == 1
    assert "U+2028, U+2029 or U+0085 (#3, #5) - keep a copy of their text" in capsys.readouterr().err
    assert main(["v0.5.1", *here]) == 0


@pytest.mark.parametrize("ref", ["v0.6.0", "v0.8.0", "v0.9.0", "main"])
def test_nothing_is_said_of_a_version_that_can_go_on(pins, tmp_path, capsys, ref):
    """An update, the same version, a release that serves it all, and a branch."""
    pins({"id": 2, "file": "/paper/docs/Report.DOCX"})
    assert main([ref, "0.8.0", "paper", str(tmp_path), WORD_TOO, "", ""]) == 0
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(("ref", "status"), [("v0.8.6", 1), ("v0.9.0", 0), ("main", 0)])
def test_a_version_before_homes_cannot_serve_one(tmp_path, capsys, ref, status):
    """It finds no manuscript in such a config."""
    assert main([ref, "0.9.0", "lab", str(tmp_path), "", "", "home"]) == status
    assert ("lab" in capsys.readouterr().err) is bool(status)
