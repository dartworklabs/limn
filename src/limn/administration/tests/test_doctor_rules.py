"""The decisions of `limn doctor`: which document is meant, which folder it needs, and what comes next."""

import os
from dataclasses import dataclass
from pathlib import Path

import pytest

from limn.administration.doctor_rules import (
    choose,
    kept_for,
    latex_references,
    next_step,
    pins_of,
    place,
    tools_for,
    typst_references,
    whose,
)
from limn.administration.doctor_values import (
    Address,
    AlreadyOpen,
    AskForDocker,
    BrowserText,
    Candidate,
    ClaimedElsewhere,
    ClaimsUnreadable,
    ContainerToMake,
    DockerRefuses,
    DocKey,
    FigureMap,
    ForeignPin,
    Hangul,
    InstallFirst,
    InstanceName,
    KeptPin,
    KeptUnderKey,
    Kind,
    Latex,
    MainBelow,
    MainFile,
    MainInHome,
    MoveFirst,
    NameRefused,
    OneDocument,
    OnlyHere,
    OpenAtHome,
    OpenElsewhere,
    OpenIt,
    OwnPin,
    PaperOfHome,
    PinsInDoubt,
    PinsOfDocument,
    PinsOfOthers,
    ReadsTooFarUp,
    Reason,
    RepairClaims,
    RunningByHand,
    RunningInstance,
    Serving,
    SeveralDocuments,
    SharedPin,
    SingleDoc,
    SourceText,
    StoppedInstance,
    Tool,
    Tools,
    ToolsInContainer,
    ToolsMissing,
    ToolsReady,
    TurnOn,
    Typst,
    UnclearPin,
    ViewOnlyPdf,
    Word,
)

HOME = Path("/home/alice")
REPO = HOME / "work" / "paper"
POPPLER = (Tool("pdfinfo"), Tool("pdftoppm"), Tool("pdftotext"))
TEX = (Tool("latexmk"), Tool("synctex"), *POPPLER)
HWP = (Tool("rhwp"), Tool("pdfunite"), Tool("sha256sum"), *POPPLER)
DOCX = (Tool("soffice"), Tool("pdftohtml"), *POPPLER)


@dataclass(frozen=True)
class Docker:
    """A Docker as the entry point describes it."""

    answers: bool
    image_present: bool
    refuses: bool = False


NO_DOCKER = Docker(answers=False, image_present=False)
CLOSED = Docker(answers=False, image_present=False, refuses=True)


def latex(name: str) -> Candidate:
    """A LaTeX main of this name in the repository."""
    return Candidate(REPO / name, Latex())


def test_a_single_candidate_is_the_document() -> None:
    """One file that can be opened needs no question."""
    assert choose((latex("paper.tex"),)) == OneDocument(latex("paper.tex"))


def test_the_file_named_main_is_chosen_and_the_others_are_kept() -> None:
    """main.tex beside an old response letter is the manuscript; the letter is still named to the person."""
    letter, main = latex("response_old.tex"), latex("main.tex")
    assert choose((letter, main)) == OneDocument(main, others=(letter,))


def test_two_files_named_main_are_a_question() -> None:
    """paper/main.tex and response/main.tex: a guess would open the wrong one half of the time."""
    both = (latex("paper/main.tex"), latex("response/main.tex"))
    assert choose(both) == SeveralDocuments(both)


def test_several_files_without_a_main_are_a_question() -> None:
    """No name says which one is the manuscript."""
    both = (latex("a.tex"), latex("b.tex"))
    assert choose(both) == SeveralDocuments(both)


def test_latex_references_are_its_inputs_and_its_paths_above() -> None:
    """The files LaTeX reads as source, and every path that leaves the folder, whatever command names it."""
    text = SourceText(
        r"\input{sections/intro} \include{appendix.tex} \subfile{ sections/end }"
        r"\import{parts/}{methods} \input{../shared/macros}"
        r"\graphicspath{{../figs/}{img/}} \includegraphics[width=1cm]{../../plots/a.pdf}"
        r"\bibliography{refs,../common/refs} \includegraphics{sections/../local.pdf}"
    )
    found = latex_references(text)
    assert found.sources == (
        "sections/intro",
        "appendix.tex",
        "sections/end",
        "../shared/macros",
        "parts/methods",
    )
    assert found.climbing == ("../shared/macros", "../figs/", "../../plots/a.pdf", "../common/refs")


def test_typst_references_are_its_imports_and_its_paths_above() -> None:
    """Typst names files in strings; a package import is not a file."""
    text = SourceText(
        '#import "@preview/cetz:0.3.0"\n#import "lib/x.typ": f\n#include "../b.typ"\n#image("../f/a.png")'
    )
    found = typst_references(text)
    assert found.sources == ("lib/x.typ", "../b.typ")
    assert found.climbing == ("../b.typ", "../f/a.png")


def test_a_main_that_stays_in_its_folder_is_served_from_it() -> None:
    """The narrowest folder that builds the document."""
    main = latex("tex/main.tex")
    assert place(main, (), REPO, HOME) == MainFile(REPO / "tex" / "main.tex")


def test_a_main_that_reads_above_is_served_from_the_folder_that_holds_both() -> None:
    """tex/main.tex with ../figs needs the repository folder, or its build has no figures."""
    main = latex("tex/main.tex")
    assert place(main, (REPO / "figs" / "a.pdf",), REPO, HOME) == MainBelow(REPO, REPO / "tex" / "main.tex")


@pytest.mark.parametrize(
    ("repository", "read"),
    [(REPO, HOME / "work" / "other" / "a.pdf"), (None, HOME / "a.pdf"), (None, Path("/data/a.pdf"))],
)
def test_no_folder_wider_than_the_repository_or_as_wide_as_home_is_taken_in(
    repository: Path | None, read: Path
) -> None:
    """Limn copies the folder for each build and pins may point at any file in it, so a home folder never is one."""
    main = latex("main.tex")
    assert place(main, (read,), repository, HOME) == ReadsTooFarUp(main.file, _above(main.file, read))


def test_a_home_that_is_a_repository_is_not_taken_in_either() -> None:
    """Many people keep their settings in a repository at the home folder; its private files are not the manuscript's."""
    main = latex("main.tex")
    assert place(main, (HOME / "a.pdf",), HOME, HOME) == ReadsTooFarUp(main.file, HOME)


@pytest.mark.parametrize("repository", [None, HOME])
def test_a_main_in_the_home_folder_itself_has_to_move(repository: Path | None) -> None:
    """Its folder would be copied for each build, and that is the whole home."""
    main = Candidate(HOME / "main.tex", Latex())
    assert place(main, (), repository, HOME) == MainInHome(main.file)
    assert place(Candidate(HOME / "a.pdf", ViewOnlyPdf()), (), repository, HOME) == SingleDoc(HOME / "a.pdf")


@pytest.mark.parametrize(
    ("document", "reads"),
    [
        (Candidate(REPO / "-draft.tex", Latex()), ()),
        (Candidate(REPO / "-draft.typ", Typst()), ()),
        (Candidate(REPO / "a::b.md", BrowserText()), ()),
        (Candidate(REPO / ".notes.md", BrowserText()), ()),
        (Candidate(REPO / " a.pdf", ViewOnlyPdf()), ()),
        (Candidate(REPO / "a\nb.pdf", ViewOnlyPdf()), ()),
        (Candidate(REPO / "a\u2028b" / "notes.md", BrowserText()), ()),
        (Candidate(REPO / os.fsdecode(b"r\xe9sum\xe9.md"), BrowserText()), ()),
        (Candidate(REPO / "a`b.tex", Latex()), ()),
        (Candidate(REPO / ("a" * 242 + ".tex"), Latex()), ()),
        (Candidate(REPO / ".old" / "main.tex", Latex()), (REPO / "a.pdf",)),
    ],
)
def test_a_name_that_no_server_takes_is_said_so(document: Candidate, reads: tuple[Path, ...]) -> None:
    """A command that fails as printed is worse than the reason."""
    match place(document, reads, REPO, HOME):
        case NameRefused(file):
            assert file == document.file
        case other:
            pytest.fail(repr(other))


def test_a_name_with_a_leading_dash_is_fine_where_nothing_is_built() -> None:
    """--doc carries the name behind a key."""
    assert place(Candidate(REPO / "-a.md", BrowserText()), (), REPO, HOME) == SingleDoc(REPO / "-a.md")


LETTER = REPO / "letter.tex"
MACROS = REPO / "macros.tex"


@pytest.mark.parametrize(
    ("document", "file", "kind", "expected"),
    [
        (Candidate(REPO / "a.md", BrowserText()), "a.md", BrowserText(), OwnPin()),
        (Candidate(REPO / "a.md", BrowserText()), "b.md", BrowserText(), ForeignPin((REPO / "b.md",))),
        (Candidate(REPO / "a.pdf", ViewOnlyPdf()), "gone.typ", Typst(), ForeignPin((REPO / "gone.typ",))),
        (latex("main.tex"), "main.tex", Latex(), OwnPin()),
        (latex("main.tex"), "macros.tex", Latex(), SharedPin((LETTER,))),
        (latex("main.tex"), "letter.tex", Latex(), ForeignPin((LETTER,))),
        (latex("main.tex"), "gone.tex", Latex(), UnclearPin()),
        (latex("main.tex"), "refs.bib", None, UnclearPin()),
        (latex("main.tex"), "notes.md", BrowserText(), ForeignPin((REPO / "notes.md",))),
        (latex("main.tex"), "scan.pdf", ViewOnlyPdf(), ForeignPin((REPO / "scan.pdf",))),
        (latex("main.tex"), "reply.docx", Word(), ForeignPin((REPO / "reply.docx",))),
        (Candidate(REPO / "a.hwp", Hangul()), "a.hwp", Hangul(), OwnPin()),
        (Candidate(REPO / "a.hwp", Hangul()), "gone.hwp", Hangul(), ForeignPin((REPO / "gone.hwp",))),
        (Candidate(REPO / "a.docx", Word()), "refs.bib", None, ForeignPin((REPO / "refs.bib",))),
        (Candidate(REPO / "f.limnmap.json", FigureMap()), "plot.py", BrowserText(), UnclearPin()),
        (Candidate(REPO / "f.limnmap.json", FigureMap()), "a.docx", Word(), ForeignPin((REPO / "a.docx",))),
        (Candidate(REPO / "f.limnmap.json", FigureMap()), "letter.tex", Latex(), ForeignPin((LETTER,))),
    ],
)
def test_whose_a_kept_pin_is(document: Candidate, file: str, kind: Kind | None, expected: KeptPin) -> None:
    """The file with the pin decides: who reads it, and what it is itself."""
    reads = {document.file, MACROS} if document.kind == Latex() else {document.file}
    assert whose(document, reads, {LETTER: {LETTER, MACROS}}, REPO / file, kind) == expected


OWN, SHARED, FOREIGN, UNCLEAR = OwnPin(), SharedPin((LETTER,)), ForeignPin((REPO / "notes.md",)), UnclearPin()


@pytest.mark.parametrize(
    ("key", "pins", "expected"),
    [
        ("main", (OWN, SHARED, UNCLEAR), PinsOfDocument(())),
        ("main", (FOREIGN, OWN), PinsOfDocument((REPO / "notes.md",))),
        ("ms", (OWN,), PinsOfDocument(())),
        ("main", (SHARED,), PinsInDoubt((LETTER,))),
        ("main", (SHARED, FOREIGN), PinsInDoubt((LETTER, REPO / "notes.md"))),
        ("main", (UNCLEAR,), PinsInDoubt(())),
        ("ms", (UNCLEAR,), PinsOfOthers()),
        ("main", (UNCLEAR, FOREIGN), PinsOfOthers()),
        ("main", (FOREIGN,), PinsOfOthers()),
    ],
)
def test_no_pin_on_text_of_the_document_is_left_out(
    key: str, pins: tuple[KeptPin, ...], expected: PinsOfDocument | PinsInDoubt | PinsOfOthers
) -> None:
    """A person whose pins are not shown thinks they are lost; pins of another document beside them can be named."""
    assert pins_of(DocKey(key), pins) == expected


def test_certain_pins_go_before_doubtful_ones() -> None:
    """The first folder may hold pins of a document that shares a file with this one."""
    doubtful, certain = (
        KeptUnderKey(HOME / name, DocKey("main"), pins)
        for name, pins in (("a", PinsInDoubt((LETTER,))), ("b", PinsOfDocument(())))
    )
    assert kept_for([doubtful, certain]) == certain
    assert kept_for([doubtful]) == doubtful
    assert kept_for([]) is None


def _above(file: Path, read: Path) -> Path:
    """The folder that holds both."""
    return next(folder for folder in file.parents if read.is_relative_to(folder))


@pytest.mark.parametrize("kind", [Hangul(), Word(), ViewOnlyPdf(), FigureMap(), BrowserText()])
def test_a_document_without_a_main_is_named_as_a_document(kind: Kind) -> None:
    """--main takes LaTeX and Typst only, so every other document goes to --doc."""
    assert place(Candidate(REPO / "a.x", kind), (), REPO, HOME) == SingleDoc(REPO / "a.x")


@pytest.mark.parametrize(
    ("kind", "installed", "docker", "expected"),
    [
        (Latex(), TEX, NO_DOCKER, ToolsReady(TEX)),
        (Latex(), POPPLER, NO_DOCKER, ToolsMissing((Tool("latexmk"), Tool("synctex")))),
        (Latex(), (), Docker(answers=True, image_present=False), ContainerToMake()),
        (Latex(), POPPLER, Docker(answers=True, image_present=True), ToolsInContainer()),
        # latexmk is here, so Limn does not turn to the container: what is missing has to be installed.
        (Latex(), (Tool("latexmk"), *POPPLER), Docker(True, True), ToolsMissing((Tool("synctex"),))),
        (Typst(), POPPLER, Docker(True, True), ToolsMissing((Tool("limn-typst"),))),
        (Typst(), (), Docker(True, True), ToolsMissing((Tool("limn-typst"),))),
        (Typst(), (Tool("limn-typst"),), Docker(True, True), ToolsInContainer()),
        (Typst(), (Tool("limn-typst"), *POPPLER), NO_DOCKER, ToolsReady((Tool("limn-typst"), *POPPLER))),
        (ViewOnlyPdf(), (), NO_DOCKER, ToolsMissing(POPPLER)),
        (ViewOnlyPdf(), (), Docker(True, True), ToolsInContainer()),
        (FigureMap(), (Tool("pdfinfo"),), Docker(answers=True, image_present=False), ContainerToMake()),
        (FigureMap(), POPPLER, NO_DOCKER, ToolsReady(POPPLER)),
        (BrowserText(), (), NO_DOCKER, ToolsReady(())),
        (Hangul(), HWP, NO_DOCKER, ToolsReady(HWP)),
        (Hangul(), (), NO_DOCKER, ToolsMissing(HWP)),
        (Hangul(), POPPLER, Docker(answers=True, image_present=False), ContainerToMake()),
        (Word(), DOCX, NO_DOCKER, ToolsReady(DOCX)),
        (Word(), (), NO_DOCKER, ToolsMissing(DOCX)),
        (Latex(), (), CLOSED, DockerRefuses(TEX)),
        (Latex(), (Tool("latexmk"), *POPPLER), CLOSED, ToolsMissing((Tool("synctex"),))),
        (Typst(), (), CLOSED, DockerRefuses((Tool("limn-typst"), *POPPLER), (Tool("limn-typst"),))),
        (Typst(), POPPLER, CLOSED, ToolsMissing((Tool("limn-typst"),))),
        (Typst(), (Tool("limn-typst"),), CLOSED, DockerRefuses(POPPLER)),
        (ViewOnlyPdf(), (), CLOSED, DockerRefuses(POPPLER)),
        (Hangul(), (), CLOSED, DockerRefuses(HWP)),
        # Unlike TeX, the image also stands in where only a part is missing.
        (Word(), (Tool("soffice"), *POPPLER), Docker(True, True), ToolsInContainer()),
    ],
)
def test_the_tools_are_those_of_the_kind(
    kind: Kind, installed: tuple[Tool, ...], docker: Docker, expected: Tools
) -> None:
    """Nobody is told to install TeX to read a PDF, and Docker stands in for TeX only where the server does so."""
    assert tools_for(kind, frozenset(installed), docker) == expected


@pytest.mark.parametrize(
    ("kind", "usual", "other"), [(Word(), "soffice", "libreoffice"), (Hangul(), "sha256sum", "shasum")]
)
def test_a_tool_with_another_name_counts(kind: Kind, usual: str, other: str) -> None:
    """Distributions name LibreOffice differently, and macOS has another program for the digests."""
    renamed = tuple(Tool(other) if tool == usual else tool for tool in (*HWP, *DOCX))
    assert tools_for(kind, frozenset(renamed), NO_DOCKER) == ToolsReady(
        tuple(Tool(other) if tool == usual else tool for tool in (HWP if kind == Hangul() else DOCX))
    )


RUNNING = RunningInstance(InstanceName("paper"), Address("http://127.0.0.1:18310/"), OnlyHere(), token_saved=False)
STOPPED = StoppedInstance(InstanceName("old"))
BY_HAND = RunningByHand(Address("http://127.0.0.1:18300/"), OnlyHere(), None)
CLAIM = ClaimedElsewhere(Address("https://lab.example.ts.net:18210"))
AT_HOME = PaperOfHome(InstanceName("lab"), Address("https://lab.example.ts.net:18000/p/paper/"))
BROKEN = ClaimsUnreadable(REPO / ".limn" / "claims.json", Reason("it is not JSON"))
HERE = MainFile(REPO / "main.tex")
READY = ToolsReady(TEX)


@pytest.mark.parametrize(
    ("serving", "tools", "where", "expected"),
    [
        ((), READY, HERE, OpenIt(HERE)),
        ((), ContainerToMake(), HERE, OpenIt(HERE)),
        ((), ToolsMissing(TEX), HERE, InstallFirst(TEX)),
        ((), DockerRefuses(TEX), HERE, AskForDocker()),
        ((), DockerRefuses(TEX, TEX[:1]), HERE, AskForDocker(TEX[:1])),
        ((), ToolsMissing(TEX), ReadsTooFarUp(REPO, HOME), MoveFirst(ReadsTooFarUp(REPO, HOME))),
        ((), READY, MainInHome(HOME / "main.tex"), MoveFirst(MainInHome(HOME / "main.tex"))),
        ((AT_HOME,), ToolsMissing(TEX), HERE, OpenAtHome(AT_HOME)),  # the home has what it needs, or says so itself
        ((CLAIM,), READY, HERE, OpenElsewhere(CLAIM)),
        ((CLAIM, STOPPED), READY, HERE, OpenElsewhere(CLAIM)),  # `limn start` refuses a claimed document
        ((STOPPED,), ToolsMissing(TEX), HERE, TurnOn(STOPPED)),
        ((BROKEN,), READY, HERE, RepairClaims(BROKEN)),
        ((BROKEN, STOPPED), READY, HERE, RepairClaims(BROKEN)),  # `limn start` refuses until it can read the claims
        ((BROKEN, BY_HAND), READY, HERE, AlreadyOpen((BY_HAND,))),
        ((STOPPED, RUNNING, BY_HAND), READY, HERE, AlreadyOpen((RUNNING, BY_HAND))),
        # What runs, runs: a tool that is gone since is no reason to send the person away.
        ((RUNNING,), ToolsMissing(TEX), HERE, AlreadyOpen((RUNNING,))),
    ],
)
def test_the_next_step_never_starts_a_second_server(
    serving: tuple[Serving, ...], tools: Tools, where: MainFile | MainInHome | ReadsTooFarUp, expected: object
) -> None:
    """What is open is given first, then another's address, then what is set up; only then is a new server started."""
    assert next_step(serving, tools, where) == expected
