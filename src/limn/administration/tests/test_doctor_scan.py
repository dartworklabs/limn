"""Which document `limn doctor` finds in a real folder, and which files outside it that document reads."""

from pathlib import Path

import pytest

from limn.administration import doctor_scan_service
from limn.administration.doctor_scan_service import locate, sources_of
from limn.administration.doctor_values import (
    BrowserText,
    Candidate,
    FigureMap,
    Hangul,
    Kind,
    Latex,
    LockFile,
    NoDocument,
    NotADocument,
    OneDocument,
    SectionWithoutMain,
    SeveralDocuments,
    TooManyFolders,
    Typst,
    ViewOnlyPdf,
    Word,
)

MAIN = "\\documentclass{article}\n\\begin{document}\n%s\n\\end{document}\n"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """An empty repository, so that the search has an end whatever folder the tests run in."""
    root = tmp_path / "repo"
    (root / ".git").mkdir(parents=True)
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    return root


def write(root: Path, **files: str) -> None:
    """Write files named `a__b_tex` for a/b.tex, so that a test reads as a list of files."""
    for name, text in files.items():
        folder, _, last = name.replace("__", "/").rpartition("/")
        stem, _, suffix = last.rpartition("_")
        path = root / folder / f"{stem}.{suffix}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def test_the_main_at_the_top_wins_over_everything_below(repo: Path) -> None:
    """A PDF beside it is its output, and a main in a subfolder belongs to something else."""
    write(repo, main_tex=MAIN, main_pdf="%PDF", old__main_tex=MAIN, README_md="# Read me")
    assert locate(repo) == OneDocument(Candidate(repo / "main.tex", Latex()))


def test_a_main_in_a_subfolder_is_found(repo: Path) -> None:
    """The user names the repository, not the folder the paper is in."""
    write(repo, paper__tex__main_tex=MAIN, paper__tex__intro_tex="Hi", README_md="# Read me")
    assert locate(repo) == OneDocument(Candidate(repo / "paper" / "tex" / "main.tex", Latex()))


def test_copies_and_hidden_folders_are_not_searched(repo: Path) -> None:
    """A build copy or a hidden folder holds the same main again."""
    write(repo, tex__main_tex=MAIN, build__main_tex=MAIN, node_modules__x__main_tex=MAIN)
    write(repo / ".cache", main_tex=MAIN)
    assert locate(repo) == OneDocument(Candidate(repo / "tex" / "main.tex", Latex()))


def test_a_link_back_to_the_folder_does_not_hang(repo: Path) -> None:
    """A folder that links to its parent."""
    (repo / "loop").symlink_to(repo)
    assert locate(repo) == NoDocument(repo)


def test_several_papers_are_a_question(repo: Path) -> None:
    """Two papers in one repository."""
    write(repo, a__main_tex=MAIN, b__main_tex=MAIN)
    found = locate(repo)
    assert found == SeveralDocuments(
        (Candidate(repo / "a" / "main.tex", Latex()), Candidate(repo / "b" / "main.tex", Latex()))
    )


def test_a_typst_file_in_a_subfolder_counts_only_as_main(repo: Path) -> None:
    """lib/template.typ is no document."""
    write(repo, lib__template_typ="#let x = 1", doc__main_typ="= Title")
    assert locate(repo) == OneDocument(Candidate(repo / "doc" / "main.typ", Typst()))


@pytest.mark.parametrize(
    ("files", "name", "kind"),
    [
        ({"review_pdf": "%PDF", "notes_md": "# N"}, "review.pdf", ViewOnlyPdf()),
        ({"notes_md": "# N"}, "notes.md", BrowserText()),
        ({"scans__review_PDF": "%PDF"}, "scans/review.PDF", ViewOnlyPdf()),
        ({"thesis_docx": "PK"}, "thesis.docx", Word()),
        ({"thesis_docx": "PK", "thesis_pdf": "%PDF"}, "thesis.docx", Word()),
        ({"sent__report_HWP": "H", "notes_md": "# N"}, "sent/report.HWP", Hangul()),
        ({"report_hwpx": "PK"}, "report.hwpx", Hangul()),
    ],
)
def test_without_a_main_another_file_is_the_document(repo: Path, files: dict[str, str], name: str, kind: Kind) -> None:
    """A file whose pins lead to its text goes before a PDF, and the PDF beside it is its export."""
    write(repo, **files)
    assert locate(repo) == OneDocument(Candidate(repo / name, kind))


def test_a_figure_map_is_the_document_and_not_its_pdf(repo: Path) -> None:
    """The PDF is what the map describes."""
    (repo / "figures.limnmap.json").write_text("{}")
    (repo / "figures.pdf").write_text("%PDF")
    assert locate(repo) == OneDocument(Candidate(repo / "figures.limnmap.json", FigureMap()))


def test_a_link_stands_for_the_file_it_leads_to(repo: Path) -> None:
    """A server refuses a document that a link leads to outside the manuscript folder, and it tells the real path of one
    inside, which is what the search for an open document compares."""
    write(repo, src__real_md="# R")
    (repo / "README.md").symlink_to(repo / "src" / "real.md")
    assert locate(repo) == OneDocument(Candidate(repo / "src" / "real.md", BrowserText()))
    (repo / "again.md").symlink_to(repo / "src" / "real.md")
    assert locate(repo) == OneDocument(Candidate(repo / "src" / "real.md", BrowserText()))


def test_a_folder_with_more_folders_than_are_searched_is_not_called_empty(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Half a search does not show that nothing is there."""
    monkeypatch.setattr(doctor_scan_service, "FOLDERS_MAX", 2)
    write(repo, a__x_c="", b__x_c="")
    assert locate(repo) == NoDocument(repo)
    write(repo, c__main_tex=MAIN)
    assert locate(repo) == TooManyFolders(repo)


def test_a_pdf_that_is_no_export_is_named_too(repo: Path) -> None:
    """A cover letter beside the PDF of the paper: the person may mean either."""
    write(repo, letter_docx="PK", letter_pdf="%PDF", paper_pdf="%PDF")
    letter, paper = Candidate(repo / "letter.docx", Word()), Candidate(repo / "paper.pdf", ViewOnlyPdf())
    assert locate(repo) == OneDocument(letter, (paper,))
    write(repo, thesis_hwp="H")
    assert locate(repo) == SeveralDocuments((letter, Candidate(repo / "thesis.hwp", Hangul()), paper))


def test_the_file_word_keeps_beside_an_open_document_is_none(repo: Path) -> None:
    """While a document is open, Word leaves a small ~$ file of the same type there."""
    write(repo, thesis_docx="PK")
    (repo / "~$thesis.docx").write_text("alice")
    assert locate(repo) == OneDocument(Candidate(repo / "thesis.docx", Word()))


@pytest.mark.parametrize(
    ("lock", "documents"),
    [
        ("~$port.docx", ["export.docx", "port.docx", "report.docx"]),
        (".~lock.report.docx#", ["report.docx"]),
        ("~$notes.txt", []),
    ],
)
def test_a_lock_file_leads_to_the_documents_it_may_stand_beside(repo: Path, lock: str, documents: list[str]) -> None:
    """Word puts ~$ before a short name and in place of the first letters of a long one, so the name leaves several."""
    write(repo, port_docx="PK", report_docx="PK", export_docx="PK", support_docx="PK", notes_md="n")
    (repo / lock).write_text("alice")
    (repo / "~$report.docx").write_text("alice")
    assert locate(repo / lock) == LockFile(repo / lock, tuple(repo / name for name in documents))


def test_an_old_word_file_is_named_so_that_the_person_can_save_it_anew(repo: Path) -> None:
    """An empty answer would send them looking for the mistake elsewhere."""
    write(repo, thesis_doc="D")
    assert locate(repo) == NoDocument(repo, (repo / "thesis.doc",))
    assert locate(repo / "thesis.doc") == NotADocument(repo / "thesis.doc")


def test_a_section_file_leads_to_the_main_that_reads_it(repo: Path) -> None:
    """Editors have the section open, not the main; an old letter in the same folder does not read it."""
    write(repo, main_tex=MAIN % "\\input{sections/intro}", letter_tex=MAIN % "", sections__intro_tex="Hi")
    section = repo / "sections" / "intro.tex"
    assert locate(section) == OneDocument(Candidate(repo / "main.tex", Latex()), part=section)


def test_a_section_file_that_nothing_reads_is_said_to_have_no_main(repo: Path) -> None:
    """A commented-out \\input does not read the file."""
    write(repo, main_tex=MAIN % "% \\input{draft}", draft_tex="Hi")
    assert locate(repo / "draft.tex") == SectionWithoutMain(repo / "draft.tex")


def test_the_paths_outside_the_folder_are_found_through_the_inputs(repo: Path) -> None:
    """The section, not the main, includes the figure; LaTeX counts its path from the main's folder. A path to a
    folder that is not there is left out."""
    write(
        repo,
        tex__main_tex=MAIN % "\\input{sec/a} \\verb|{../../gone/x}|",
        tex__sec__a_tex="\\includegraphics{../figs/a.pdf}",
        figs__a_pdf="%PDF",
    )
    sources = sources_of(Candidate(repo / "tex" / "main.tex", Latex()))
    assert sources.files == {repo / "tex" / "main.tex", repo / "tex" / "sec" / "a.tex"}
    assert sources.outside == (repo / "figs" / "a.pdf",)


def test_typst_counts_paths_from_the_file_that_names_them(repo: Path) -> None:
    """`../b.typ` in sub/a.typ stays inside the main's folder."""
    write(repo, doc__main_typ='#include "sub/a.typ"', doc__sub__a_typ='#include "../b.typ"', doc__b_typ="B")
    sources = sources_of(Candidate(repo / "doc" / "main.typ", Typst()))
    assert sources.files == {repo / "doc" / name for name in ("main.typ", "sub/a.typ", "b.typ")}
    assert sources.outside == ()


def test_files_that_input_each_other_end(repo: Path) -> None:
    """A loop is an error of the manuscript, not of the search."""
    write(repo, main_tex=MAIN % "\\input{a}", a_tex="\\input{b}", b_tex="\\input{a}")
    assert len(sources_of(Candidate(repo / "main.tex", Latex())).files) == 3
