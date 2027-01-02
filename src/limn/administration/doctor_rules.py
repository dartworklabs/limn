"""The decisions of `limn doctor` (docs/handbook/instances.md §열기 전 확인): which file is the document, which folder it
needs, which tools, and the one thing to do next."""

import re
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path, PurePath

from limn.administration.doctor_values import (
    AlreadyOpen,
    AskForDocker,
    BrowserText,
    Candidate,
    ClaimedElsewhere,
    ClaimsUnreadable,
    ContainerToMake,
    DockerImage,
    DockerRefuses,
    DocKey,
    FigureMap,
    ForeignPin,
    Hangul,
    InstallFirst,
    KeptPin,
    KeptUnderKey,
    Kind,
    Latex,
    MainBelow,
    MainFile,
    MainInHome,
    MoveFirst,
    NameRefused,
    NextStep,
    OneDocument,
    OpenAtHome,
    OpenElsewhere,
    OpenIt,
    OwnPin,
    PaperOfHome,
    PathText,
    PinsInDoubt,
    PinsOfDocument,
    PinsOfOthers,
    Place,
    ReadsTooFarUp,
    Reason,
    References,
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
from limn.platform.tex_names import main_name_fault
from limn.platform.text import name_fault

MAIN_KEY = DocKey("main")  # the document of a run that serves one
LATEXMK = Tool("latexmk")
POPPLER = (Tool("pdfinfo"), Tool("pdftoppm"), Tool("pdftotext"))
DIGESTS = (Tool("sha256sum"), Tool("shasum"))  # macOS has the second
WRITERS = (Tool("soffice"), Tool("libreoffice"))

LATEX_INPUT_RE = re.compile(r"\\(?:input|include|subfile|includestandalone\s*(?:\[[^\]]*\])?)\s*\{(?P<path>[^{}]+)\}")
LATEX_IMPORT_RE = re.compile(r"\\(?:sub)?import\*?\s*\{(?P<folder>[^{}]*)\}\s*\{(?P<path>[^{}]+)\}")
# A path is an argument, or one of several between commas.
LATEX_CLIMB_RE = re.compile(r"[{,]\s*\"?(?P<path>(?:\./)*\.\./[^{},\"]*)")
TYPST_INPUT_RE = re.compile(r"\b(?:import|include)\s+\"(?P<path>[^\"@][^\"]*)\"")
TYPST_CLIMB_RE = re.compile(r"\"(?P<path>(?:\./)*\.\./[^\"]*)\"")


def choose(candidates: Sequence[Candidate], beside: Sequence[Candidate] = ()) -> OneDocument | SeveralDocuments:
    """The document among one or more candidates: the only one, or the only one named `main`. Any other name would be a
    guess, and a person asked about the wrong document finds out late. `beside` could be meant too, and are named
    without being chosen."""
    named = [candidate for candidate in candidates if candidate.file.stem.lower() == "main"]
    chosen = candidates if len(candidates) == 1 else named
    if len(chosen) != 1:
        return SeveralDocuments((*candidates, *beside))
    return OneDocument(chosen[0], tuple(other for other in (*candidates, *beside) if other != chosen[0]))


def _found(pattern: re.Pattern[str], text: SourceText) -> tuple[PathText, ...]:
    """The paths a pattern finds, in order."""
    return tuple(PathText(match["path"].strip()) for match in pattern.finditer(text))


def latex_references(text: SourceText) -> References:
    """The paths a LaTeX source without its comments names. All of them count from the main file's folder."""
    imports = tuple(
        PathText("%s/%s" % (match["folder"].strip().rstrip("/"), match["path"].strip()))
        for match in LATEX_IMPORT_RE.finditer(text)
    )
    return References((*_found(LATEX_INPUT_RE, text), *imports), _found(LATEX_CLIMB_RE, text))


def typst_references(text: SourceText) -> References:
    """The paths a Typst source names. Each counts from the folder of the file that names it."""
    return References(_found(TYPST_INPUT_RE, text), _found(TYPST_CLIMB_RE, text))


def place(document: Candidate, reads: Sequence[Path], repository: Path | None, home: Path) -> Place:
    """How the command line names `document`, which reads the files `reads` outside its folder.

    The manuscript folder is what Limn copies for a build and what pins may point into, so it is the narrowest that
    holds everything, never wider than the repository, and never the home folder or one above it, a home that is itself
    a repository included. Of any other document at most the file itself is copied, so it may lie anywhere."""
    file = document.file
    found: MainFile | MainBelow | SingleDoc
    match document.kind:
        case Hangul() | Word() | ViewOnlyPdf() | FigureMap() | BrowserText():
            root, found = file.parent, SingleDoc(file)
        case Latex() | Typst():
            root = next(folder for folder in file.parents if all(read.is_relative_to(folder) for read in reads))
            if home.is_relative_to(root):
                return MainInHome(file) if root == file.parent else ReadsTooFarUp(file, root)
            if repository is not None and not root.is_relative_to(repository):
                return ReadsTooFarUp(file, root)
            if file.name.startswith("-"):
                return NameRefused(file, Reason("its name starts with `-`, which TeX and Typst take for an option"))
            if document.kind == Latex() and (fault := main_name_fault(file.name)) is not None:
                return NameRefused(file, Reason("its name " + fault))
            found = MainFile(file) if root == file.parent else MainBelow(root, file)
    fault = name_fault(str(file))
    refused = refused_path(file.relative_to(root)) if fault is None else Reason("its path " + fault)
    return NameRefused(file, refused) if refused is not None else found


def refused_path(path: PurePath) -> Reason | None:
    """What about a document's path below its manuscript folder no server takes, as `limn serve --doc` reads it."""
    if any(part.startswith(".") for part in path.parts):
        return Reason("a name in its path starts with a dot, and Limn leaves such files out")
    if "::" in path.as_posix():
        return Reason("its path holds `::`, which separates two folders in --doc")
    if any(part != part.strip() for part in path.parts):
        return Reason("a name in its path starts or ends with a space")
    return None


def whose(
    document: Candidate, reads: Collection[Path], rivals: Mapping[Path, Collection[Path]], file: Path, kind: Kind | None
) -> KeptPin:
    """Whose a kept pin on `file` is. `reads` are the source files of `document`, `rivals` the other mains of the
    manuscript folder with theirs, `kind` what the file is when served by itself, None for one that only goes with a
    main. The files decide, because a state folder does not record which document was served."""
    readers = tuple(main for main, files in rivals.items() if file in files)
    if file in reads:
        return SharedPin(readers) if readers else OwnPin()
    if readers:
        return ForeignPin(readers)
    match document.kind, kind:
        case ((Hangul() | Word() | ViewOnlyPdf() | BrowserText()), _):
            return ForeignPin((file,))
        case _, (Hangul() | Word() | ViewOnlyPdf() | FigureMap()):
            return ForeignPin((file,))
        case ((Latex() | Typst()), BrowserText()):
            return ForeignPin((file,))
        case ((Latex() | Typst() | FigureMap()), _):
            return UnclearPin()


def pins_of(key: DocKey, pins: Sequence[KeptPin]) -> PinsOfDocument | PinsInDoubt | PinsOfOthers:
    """Whose the pins under one key are. A pin on text that this document contains is shown with it, whoever left it:
    two versions of a paper read the same sections, and hiding their pins would look like losing them. Pins on files
    nobody reads any more count only under the key a server gives its one document."""
    own = unclear = False
    sharing: dict[Path, None] = {}
    foreign: dict[Path, None] = {}
    for pin in pins:
        match pin:
            case OwnPin():
                own = True
            case SharedPin(readers):
                sharing.update(dict.fromkeys(readers))
            case ForeignPin(documents):
                foreign.update(dict.fromkeys(documents))
            case UnclearPin():
                unclear = True
    if own:
        return PinsOfDocument(tuple(foreign))
    if sharing or (unclear and not foreign and key == MAIN_KEY):
        return PinsInDoubt(tuple(sharing | foreign))
    return PinsOfOthers()


def kept_for(found: Sequence[KeptUnderKey]) -> KeptUnderKey | None:
    """The first pins that are certainly the document's, else the first that may be."""
    doubtful: KeptUnderKey | None = None
    for one in found:
        match one.pins:
            case PinsOfDocument():
                return one
            case PinsInDoubt():
                doubtful = doubtful or one
    return doubtful


def one_of(names: Sequence[Tool], installed: Collection[Tool]) -> Tool:
    """The first of several programs that do the same work and is installed, else the first."""
    return next((name for name in names if name in installed), names[0])


def tools_for(kind: Kind, installed: Collection[Tool], docker: DockerImage) -> Tools:
    """Whether this machine has what the kind of document needs. `docker` is about the image for that kind. A container
    stands in as it does when the server starts: for TeX only where latexmk is not installed (limn.builds.tex_rules),
    for the tools of HWP and Word documents where any of them is missing, and for Poppler where a document needs that and
    no TeX (limn.builds.office_container_service)."""
    match kind:
        case Latex():
            needed = (LATEXMK, Tool("synctex"), *POPPLER)
        case Typst():
            needed = (Tool("limn-typst"), *POPPLER)
        case Hangul():
            needed = (Tool("rhwp"), Tool("pdfunite"), one_of(DIGESTS, installed), *POPPLER)
        case Word():
            needed = (one_of(WRITERS, installed), Tool("pdftohtml"), *POPPLER)
        case ViewOnlyPdf() | FigureMap():
            needed = POPPLER
        case BrowserText():
            needed = ()
    missing = tuple(tool for tool in needed if tool not in installed)
    if not missing:
        return ToolsReady(needed)
    # What a container does not stand in for here, so that a person installs it.
    match kind:
        case Hangul() | Word():
            installs: tuple[Tool, ...] = ()
        case Latex():
            installs = () if LATEXMK in missing else missing
        case Typst() | ViewOnlyPdf() | FigureMap() | BrowserText():
            installs = tuple(tool for tool in missing if tool not in POPPLER)
    if docker.refuses and installs != missing:
        return DockerRefuses(missing, installs)
    if installs:
        return ToolsMissing(installs if docker.answers else missing)
    if docker.answers:
        return ToolsInContainer() if docker.image_present else ContainerToMake()
    return ToolsMissing(missing)


def next_step(serving: Sequence[Serving], tools: Tools, where: Place) -> NextStep:
    """The one thing to do: go to the home that has the document, give an address that runs, go where another serves the document (`limn start` would refuse
    it here), turn on what is set up, and only then start a server, for which the folder and the tools have to be
    there. While nobody can read who serves the document, neither of the last two."""
    running: list[RunningInstance | RunningByHand] = []
    stopped: list[StoppedInstance] = []
    claims: list[ClaimedElsewhere] = []
    unreadable: list[ClaimsUnreadable] = []
    for one in serving:
        match one:
            case PaperOfHome():
                return OpenAtHome(one)
            case RunningInstance() | RunningByHand():
                running.append(one)
            case StoppedInstance():
                stopped.append(one)
            case ClaimedElsewhere():
                claims.append(one)
            case ClaimsUnreadable():
                unreadable.append(one)
    if running:
        return AlreadyOpen(tuple(running))
    if claims:
        return OpenElsewhere(claims[0])
    if unreadable:
        return RepairClaims(unreadable[0])
    if stopped:
        return TurnOn(stopped[0])
    match where, tools:
        case ((ReadsTooFarUp() | MainInHome() | NameRefused()), _):
            return MoveFirst(where)
        case ((MainFile() | MainBelow() | SingleDoc()), ToolsMissing(missing)):
            return InstallFirst(missing)
        case ((MainFile() | MainBelow() | SingleDoc()), DockerRefuses(installs=installs)):
            return AskForDocker(installs)
        case ((MainFile() | MainBelow() | SingleDoc()), (ToolsReady() | ToolsInContainer() | ContainerToMake())):
            return OpenIt(where)
