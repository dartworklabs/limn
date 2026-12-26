"""Which folder and which key a new server of a document gets, when earlier servers left pins."""

import json
from pathlib import Path

import pytest

from limn.administration.doctor_scan_service import kind_of
from limn.administration.doctor_state_service import access_kept, state_for
from limn.administration.doctor_values import AccessUnusable, Candidate, KeptAccess, StateFolder
from limn.runtime.startup import state_dir

MAIN = "\\documentclass{article}\n%s\n"


@pytest.fixture
def paper(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty manuscript folder, beside a data folder of its own."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    folder = tmp_path / "paper"
    folder.mkdir()
    return folder


def files(paper: Path, **texts: str) -> None:
    """Write files named `a__b_tex` for a/b.tex."""
    for name, text in texts.items():
        stem, _, suffix = name.replace("__", "/").rpartition("_")
        path = paper / f"{stem}.{suffix}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def usual(paper: Path, number: int = 1) -> Path:
    """The state folder `limn serve` takes for the manuscript folder, or the one numbered after it."""
    folder = state_dir(None, paper, paper.parent / "data")
    return folder if number == 1 else folder.with_name("%s-%d" % (folder.name, number))


def left(paper: Path, *pins: str, number: int = 1) -> Path:
    """Leave pins, each `<key>:<file>`, in a state folder."""
    folder = usual(paper, number)
    folder.mkdir(parents=True, exist_ok=True)
    rows = [{"doc": key, "file": str(paper / file)} for key, file in (pin.split(":") for pin in pins)]
    (folder / "pins.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    return folder


def asked(paper: Path, name: str, in_use: tuple[Path, ...] = ()) -> tuple[str, StateFolder]:
    """What a new server of one document gets."""
    kind = kind_of(paper / name)
    assert kind is not None
    return state_for(Candidate(paper / name, kind), paper, in_use)


def test_a_pin_in_a_section_belongs_to_the_main_that_reads_it(paper: Path) -> None:
    """The section has no document class of its own, so the file alone looks like anybody's."""
    files(paper, main_tex=MAIN % "\\input{sections/intro}", supplement_tex=MAIN % "", sections__intro_tex="Hi")
    kept = left(paper, "main:sections/intro.tex")
    assert asked(paper, "main.tex") == ("main", StateFolder(kept, kept, holds_pins=True))
    assert asked(paper, "supplement.tex") == ("main", StateFolder(usual(paper, 2), kept, holds_pins=False))


def test_pins_on_the_references_of_a_paper_are_its_own(paper: Path) -> None:
    """A .bib file can be served as text by itself, and is a part of the paper all the same."""
    files(paper, main_tex=MAIN % "\\bibliography{refs}", refs_bib="@book{a}")
    kept = left(paper, "main:refs.bib")
    assert asked(paper, "main.tex")[1].folder == kept


def test_two_typst_files_of_one_folder_keep_their_pins_apart(paper: Path) -> None:
    """Nothing in a Typst file marks it as a main."""
    files(paper, a_typ='#import "template.typ": *', b_typ="= B", template_typ="#let x = 1")
    kept = left(paper, "main:a.typ", "main:template.typ")
    assert asked(paper, "a.typ")[1].folder == kept
    assert asked(paper, "b.typ") == ("main", StateFolder(usual(paper, 2), kept, holds_pins=False))


@pytest.mark.parametrize(
    ("input_line", "section"),
    [
        ("\\subfile{sections/intro}", "\\documentclass[../main]{subfiles}"),
        ("\\includestandalone[mode=buildnew]{sections/intro}", "\\documentclass{standalone}"),
    ],
)
def test_a_part_with_a_document_class_is_still_a_part(paper: Path, input_line: str, section: str) -> None:
    """subfiles and standalone files can be built alone, and are read by the main all the same."""
    files(paper, main_tex=MAIN % input_line, sections__intro_tex=section)
    kept = left(paper, "main:sections/intro.tex")
    assert asked(paper, "main.tex") == ("main", StateFolder(kept, kept, holds_pins=True))


def test_pins_on_a_file_that_two_papers_read_are_shown_and_named_as_doubtful(paper: Path) -> None:
    """The folder does not say which paper was served. Hidden pins would look lost, so the other paper is named, with a
    folder that has none."""
    files(paper, p1__main_tex=MAIN % "\\input{../shared/method}", p2__main_tex=MAIN % "\\input{../shared/method}")
    files(paper, shared__method_tex="Hi")
    kept = left(paper, "main:shared/method.tex")
    others, empty = (paper / "p1" / "main.tex",), usual(paper, 2)
    assert asked(paper, "p2/main.tex") == ("main", StateFolder(kept, kept, True, others=others, empty=empty))


def test_a_paper_whose_pins_lie_elsewhere_is_not_given_those_on_the_shared_file(paper: Path) -> None:
    """Certain pins in a later folder go before doubtful ones in the first."""
    files(paper, p1__main_tex=MAIN % "\\input{../method}", p2__main_tex=MAIN % "\\input{../method}", method_tex="Hi")
    left(paper, "main:method.tex", "main:p1/main.tex")
    kept = left(paper, "main:p2/main.tex", number=2)
    assert asked(paper, "p2/main.tex") == ("main", StateFolder(kept, usual(paper), holds_pins=True))


def test_pins_of_two_documents_under_one_key_are_shown_with_a_word_about_the_other(paper: Path) -> None:
    """`limn serve` without `limn doctor` puts the pins of both into one folder."""
    files(paper, a_md="# A", b_md="# B")
    kept = left(paper, "main:a.md", "main:b.md")
    assert asked(paper, "a.md") == ("main", StateFolder(kept, kept, True, others=(paper / "b.md",)))


def test_pins_are_found_under_the_key_they_were_left_under(paper: Path) -> None:
    """A server shows a document no pins but those under its key."""
    files(paper, notes_md="# Notes", answer_md="# Answer")
    kept = left(paper, "answer:answer.md", "ms:notes.md")
    assert asked(paper, "notes.md") == ("ms", StateFolder(kept, kept, True, closed=("answer",)))


def test_a_pin_under_a_key_that_no_server_takes_is_not_brought_back(paper: Path) -> None:
    """The key goes into a command line."""
    files(paper, notes_md="# Notes")
    left(paper, "no key; at all:notes.md")
    assert asked(paper, "notes.md")[0] == "main"


def test_pins_in_a_second_folder_are_found_without_the_first(paper: Path) -> None:
    """Its own server never ran again, and somebody removed that folder."""
    files(paper, notes_md="# Notes")
    kept = left(paper, "main:notes.md", number=2)
    assert asked(paper, "notes.md") == ("main", StateFolder(kept, usual(paper), holds_pins=True))


def test_pins_on_files_that_are_gone_come_back_without_a_doubt(paper: Path) -> None:
    """A section was renamed. No other document is there to have left them."""
    files(paper, main_tex=MAIN % "")
    kept = left(paper, "main:old.tex")
    assert asked(paper, "main.tex") == ("main", StateFolder(kept, kept, holds_pins=True))


def test_a_folder_that_does_not_exist_yet_may_be_taken_already(paper: Path) -> None:
    """An instance made with --no-start has a state folder in its config and none on the disk."""
    files(paper, notes_md="# Notes", other_md="# Other")
    kept = left(paper, "main:other.md")
    third = usual(paper, 3)
    assert asked(paper, "notes.md", (usual(paper, 2),)) == ("main", StateFolder(third, kept, holds_pins=False))
    assert asked(paper, "notes.md", (kept, usual(paper, 2)))[1].folder == third


def test_a_folder_that_no_server_made_yet_lets_in_nobody_and_refuses_nobody(paper: Path) -> None:
    """The first look at a manuscript. A running server takes a folder that is gone for a drive that is not mounted and
    closes the document; here the folder is only still to be made."""
    folder = usual(paper)
    assert access_kept(folder) == KeptAccess((), listed_only=False)
    folder.mkdir(parents=True)
    assert access_kept(folder) == KeptAccess((), listed_only=False)
    (folder / "access.json").symlink_to(paper / "away" / "access.json")
    assert access_kept(folder) == AccessUnusable(folder / "access.json")
    link = paper / "pins"
    link.symlink_to(paper / "away")
    assert access_kept(link) == AccessUnusable(link / "access.json")
