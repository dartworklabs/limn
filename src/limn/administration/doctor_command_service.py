"""The `limn doctor` command line: what it was asked about, and the text that says what to do."""

import argparse
import shlex
from collections.abc import Collection, Sequence
from pathlib import Path

from limn.administration.doctor_rules import MAIN_KEY, next_step
from limn.administration.doctor_scan_service import DEPTH, FOLDERS_MAX, locate
from limn.administration.doctor_service import (
    AskDocker,
    OwnListener,
    Surroundings,
    installed_programs,
    place_of,
    publishing,
    serving,
    skill_folders,
    surroundings,
    tools_here,
)
from limn.administration.doctor_state_service import (
    access_kept,
    add_refuses,
    manuscript_name,
    state_for,
    unused_name,
)
from limn.administration.doctor_values import (
    AccessUnusable,
    AlreadyOpen,
    AskForDocker,
    BehindProxy,
    BrowserText,
    Candidate,
    CanForward,
    CannotPublish,
    CanPublish,
    ClaimedElsewhere,
    ClaimsUnreadable,
    CommandLine,
    ContainerToMake,
    DockerRefuses,
    FigureMap,
    Found,
    Hangul,
    InstallFirst,
    InstanceName,
    KeptAccess,
    Kind,
    Latex,
    LockFile,
    Login,
    MainBelow,
    MainFile,
    MainInHome,
    MoveFirst,
    NameRefused,
    NoDocument,
    NotADocument,
    OffTailnet,
    OneDocument,
    OnlyHere,
    OnTailnet,
    Openable,
    OpenAtHome,
    OpenElsewhere,
    OpenIt,
    Option,
    PaperOfHome,
    Place,
    Publishing,
    Reach,
    ReadsTooFarUp,
    RepairClaims,
    RunningByHand,
    RunningInstance,
    SectionWithoutMain,
    Serving,
    SeveralDocuments,
    SingleDoc,
    StateFolder,
    StoppedInstance,
    ToMove,
    Tool,
    Tools,
    ToolsInContainer,
    ToolsMissing,
    ToolsReady,
    TooManyFolders,
    TurnOn,
    Typst,
    ViewOnlyPdf,
    Word,
)
from limn.administration.document_claims_service import DocumentsOf
from limn.administration.instance_config_store import CliError, config_dir
from limn.administration.state_folder_service import CheckState, trouble_lines
from limn.platform.lock_files import not_the_document
from limn.platform.text import on_one_line
from limn.runtime.documents import DOC_NAME_MAX

LISTED = 12  # documents named when there are several
WIDTH = 11  # of the column with the headings

DESCRIPTION = """\
Look at a folder or a file and say how to open it in Limn: which document it holds, whether it is open already, what
is missing on this machine, and the command to run next. Without an argument it looks at the current folder.

It only reads. It starts nothing, installs nothing and sends no token."""

EXITS = """\
exit status:
  0    the document is open, or the command under `Next` opens it
  1    something is missing, or a person has to choose
  2    wrong usage"""


class DoctorOptions(argparse.Namespace):
    """The options of `limn doctor` as argparse fills them in."""

    path: str = "."


def parse_doctor(argv: Sequence[str]) -> DoctorOptions:
    """The options of `limn doctor`; wrong usage and --help exit through argparse."""
    parser = argparse.ArgumentParser(
        prog="limn doctor",
        description=DESCRIPTION,
        epilog=EXITS,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("path", nargs="?", default=".", metavar="folder|file", help="default: the current folder")
    return parser.parse_args(argv, DoctorOptions())


def section(heading: str, lines: Sequence[str]) -> list[str]:
    """Lines beside a heading in the first column."""
    return ["%-*s%s" % (WIDTH, heading if number == 0 else "", line) for number, line in enumerate(lines)]


def words(kind: Kind) -> str:
    """A kind of document as the output names it."""
    match kind:
        case Latex():
            return "LaTeX"
        case Typst():
            return "Typst"
        case Hangul():
            return "a Hangul document: a pin holds paragraph numbers"
        case Word():
            return "a Word document: a pin holds paragraph numbers"
        case ViewOnlyPdf():
            return "a PDF without its sources: a pin holds a page and a region, not source lines"
        case FigureMap():
            return "a figure drawn by code"
        case BrowserText():
            return "text, shown without a build"


# ── the parts of the answer ──


def document_lines(found: OneDocument, where: Place) -> list[str]:
    """Which document was found, and what about it a reader would not expect."""
    chosen = found.chosen
    lines = ["%s (%s)" % (chosen.file, words(chosen.kind))]
    if found.part is not None:
        lines.append("It reads %s, the file you named." % found.part.name)
    match where:
        case MainBelow(root):
            lines.append("It reads files above its folder, so the manuscript folder is %s." % root)
            lines.append("Limn copies that folder for each build.")
        case MainFile() | SingleDoc() | ReadsTooFarUp() | MainInHome() | NameRefused():
            pass
    if found.others:
        lines.append("Also there: %s" % ", ".join(str(other.file) for other in found.others[:LISTED]))
        lines.append("If one of those is meant, run `limn doctor <that file>`.")
    return lines


def container_lines(kind: Kind) -> tuple[str, str]:
    """That a container stands in for the tools this kind of document needs, and what making its image takes."""
    match kind:
        case Hangul() | Word():
            absent, size = "The tools that draw this document are not all installed here, so Limn runs them", "0.7 GB"
        case Typst() | ViewOnlyPdf() | FigureMap():
            absent, size = "Poppler, which draws the pages, is not installed here, so Limn runs it", "0.7 GB"
        case Latex() | BrowserText():
            absent, size = "TeX is not installed here, so Limn runs it", "1.4 GB"
    return (
        "%s in a Docker container. Nothing to install." % absent,
        "The first start makes the image: it takes minutes and about %s of disk." % size,
    )


def tools_lines(tools: Tools, kind: Kind) -> list[str]:
    """Whether the tools for this kind of document are there."""
    match tools:
        case ToolsReady(()):
            return ["none needed"]
        case ToolsReady(used):
            return ["ready: %s" % ", ".join(used)]
        case ToolsInContainer():
            return [container_lines(kind)[0]]
        case ContainerToMake():
            return list(container_lines(kind))
        case ToolsMissing(missing):
            return ["missing: %s" % ", ".join(missing)]
        case DockerRefuses(missing):
            return ["missing: %s" % ", ".join(missing), "Docker runs here, but this account may not use it."]


def reach_line(reach: Reach) -> str:
    """Whether other devices get to a running server, and with which address."""
    match reach:
        case OnTailnet(address) | BehindProxy(str(address)):
            return address
        case OffTailnet(address):
            return "not now: tailscale does not lead to %s" % address
        case BehindProxy():
            return "through the proxy in front of it, whose address this account does not know"
        case OnlyHere():
            return "no"


def serving_lines(servers: Sequence[Serving]) -> list[str]:
    """Where the document is open or set up."""
    lines: list[str] = []
    for server in servers:
        match server:
            case RunningInstance(name, local, reach):
                lines.append("yes, by the instance `%s`" % name)
                lines.append("  on this computer   %s" % local)
                lines.append("  on other devices   %s" % reach_line(reach))
            case RunningByHand(local, reach):
                lines.append("yes, by a `limn serve` started by hand")
                lines.append("  on this computer   %s" % local)
                lines.append("  on other devices   %s" % reach_line(reach))
            case StoppedInstance(name):
                lines.append("no; the instance `%s` is set up for it and does not run" % name)
            case PaperOfHome(home, address):
                lines.append("it is a paper of the home `%s`" % home)
                lines.append("  its address        %s" % (address or "not known: limn url %s" % home))
            case ClaimedElsewhere(address):
                lines.append("%s serves it, as .limn/claims.json in its repository says" % address)
            case ClaimsUnreadable(file):
                lines.append("not on this machine; whether elsewhere is unknown, as %s cannot be used" % file)
    return lines or ["no"]


def agent_lines(servers: Sequence[Serving]) -> list[str]:
    """What an agent on this machine needs to process pins."""
    if skills := skill_folders():
        lines = ["the limn skill is installed: %s" % ", ".join(map(str, skills))]
    else:
        lines = [
            "the limn skill is not installed for this account:",
            "  Claude Code   limn skill --install ~/.claude/skills/limn",
            "  Codex         limn skill --install ~/.codex/skills/limn",
        ]
    for server in servers:
        match server:
            case RunningInstance(name) as running:
                file = config_dir() / ("%s.token" % name)
                has = "the token file of `%s` is %s" % (name, file)
                lines.append(
                    has
                    if running.token_saved
                    else "to process its pins, agents here need its token file: limn token create %s --save" % name
                )
            case PaperOfHome():
                lines.append("`Connect agent` on the page of the home gives the command that connects one")
            case RunningByHand() | StoppedInstance() | ClaimedElsewhere() | ClaimsUnreadable():
                pass
    return lines


# ── what to do next ──


def is_built(kind: Kind) -> bool:
    """Whether Limn makes the PDF of such a document itself."""
    match kind:
        case Latex() | Typst() | Hangul() | Word():
            return True
        case ViewOnlyPdf() | FigureMap() | BrowserText():
            return False


def command_line(document: Candidate, place: Openable, in_use: Collection[Path]) -> CommandLine:
    """How a new server is told of the document, under the key its pins were left under."""
    match place:
        case MainBelow(root):
            folder = root
        case MainFile(file) | SingleDoc(file):
            folder = file.parent
    key, state = state_for(document, folder, in_use)
    match place:
        case MainFile(file) if key == MAIN_KEY:
            options = ("--main", file.name)
        case MainFile(file) | MainBelow(_, file):
            options = ("--doc", "%s=Manuscript:.::%s" % (key, file.relative_to(folder).as_posix()))
        case SingleDoc(file):
            title = " ".join(file.name.replace(":", " ").replace(";", " ").split())[:DOC_NAME_MAX]
            options = ("--doc", "%s=%s:%s" % (key, title, file.name))
    return CommandLine(folder, tuple(Option(word) for word in options), state)


def serve_words(line: CommandLine, *more: str) -> str:
    """A `limn serve` command. It names the folder for the pins only where the server would take another."""
    state = ("--state-dir", str(line.state.folder)) if line.state.folder != line.state.default else ()
    pairs = [word for pair in line.pairs for word in ("--pair", "%s=%s" % (pair.source, pair.translation))]
    return shlex.join(["limn", "serve", "--manuscript", str(line.manuscript), *line.options, *pairs, *state, *more])


def state_lines(state: StateFolder) -> list[str]:
    """What about the folder with the pins a reader would not expect: that it is another than usual, or that not all
    pins in it are this document's."""
    if not state.holds_pins:
        if state.folder == state.default:
            return []
        return [
            "  Its pins go to a folder of their own: the usual one, %s, belongs to another document." % state.default
        ]
    lines: list[str] = []
    if state.others:
        names = ", ".join(str(file) for file in state.others[:LISTED])
        lines.append("  The pins it brings back may include some that were left on %s." % names)
    if state.empty is not None:
        lines.append("  To begin without any, give it --state-dir %s." % shlex.quote(str(state.empty)))
    if state.closed:
        keys = ", ".join("`%s`" % key for key in state.closed)
        lines.append("  Its folder keeps pins of other documents too, under %s. They stay there, unseen." % keys)
    return lines


def who_lines(kept: KeptAccess, login: Login | None, name: InstanceName) -> list[str]:
    """Whom an instance made with `limn add` lets in, and how to let in others. `kept` is what its folder says."""
    let_in = "limn member add %s" % name
    if kept.listed_only:
        lines = [
            "  The member list in the folder of its pins decides who opens it: %s."
            % (", ".join(kept.members) or "nobody")
        ]
        if login and login not in kept.members:
            lines.append("  %s is not on it. After the command: %s %s --role owner" % (login, let_in, login))
        return [*lines, "  To let another person in: %s <login>" % let_in]
    if not login:
        lines = ["  Nobody can open it before you let them in: %s <login> --role owner" % let_in]
    else:
        lines = [
            "  The command is complete: %s is the login this computer has on its tailnet, and" % login,
            "  a device signed in to Tailscale with it opens the address. If the person who will read signs in",
            "  with another login, put that one in its place.",
            "  To let another person in: %s <login>" % let_in,
        ]
    if others := [member for member in kept.members if member != login]:
        lines.append("  People recorded in the folder of its pins can open it too: %s" % ", ".join(others))
        lines.append("  To keep one of them out: limn member remove %s <login>" % name)
    return lines


def add_takes(state: StateFolder) -> bool:
    """Whether `limn add` is told of the folder. Without that it makes one of its own, named after the instance."""
    return state.holds_pins or state.folder != state.default


def add_words(line: CommandLine) -> list[str]:
    """The options of `limn add` that name the document and the folder with its pins."""
    state = ["--state-dir", str(line.state.folder)] if add_takes(line.state) else []
    return ["--manuscript", str(line.manuscript), *line.options, *state]


def let_in_by(line: CommandLine, reach: Publishing) -> KeptAccess | AccessUnusable:
    """Whom the folder lets in that the command for other devices uses, a new one nobody."""
    match reach:
        case CanPublish() if not add_takes(line.state):
            return KeptAccess((), listed_only=False)
        case CanPublish() | CanForward() | CannotPublish():
            return access_kept(line.state.folder)


def add_lines(line: CommandLine, kept: KeptAccess, login: Login | None, built: bool) -> list[str]:
    """The command that keeps the document open for this person's other devices, and what it does. `kept` is whom the
    folder with its pins lets in. built: the document is made into a PDF first."""
    words, known = add_words(line), login if login and add_refuses([login]) is None else None
    name = unused_name(manuscript_name(line.manuscript))
    limits = "--no-build --members-only" + (" --allow %s" % known if known else "")
    lines = [
        "On your phone and your other computers too:",
        "  %s" % shlex.join(["limn", "add", name, *words, "--extra", limits]),
        *who_lines(kept, known, name),
        "  It prints the address, keeps running and starts again by itself. Stop it with: limn stop %s" % name,
    ]
    if line.pairs:
        lines.append("  After it, to pair the original with its translation again:")
        lines += ["  limn doc pair %s %s %s --restart" % (name, pair.source, pair.translation) for pair in line.pairs]
    if built:
        lines.append(
            "  Limn makes the PDF at the first start, and the viewer's rebuild button makes a new one after an edit."
        )
    if line.state.holds_pins:
        lines.append("  The pins left so far stay with it.")
    return lines


def forward_lines(line: CommandLine, kept: KeptAccess, reach: CanForward) -> list[str]:
    """The two commands that show the document to this person's other devices where no service keeps a server. `kept` is
    whom the folder with its pins lets in."""
    lines = [
        "On your phone and your other computers too, for as long as both run:",
        "  %s" % serve_words(line, "--port", str(reach.local), "--allow", reach.login),
        "  tailscale serve --bg --https=%d http://127.0.0.1:%d" % (reach.outside, reach.local),
        "  Run the second one only after the first has printed its `address`.",
        "  The address is https://%s:%d/. End it with: tailscale serve --https=%d off"
        % (reach.host, reach.outside, reach.outside),
    ]
    if kept.listed_only:
        lines.append(
            "  The member list in the folder of its pins decides who opens it: %s."
            % (", ".join(kept.members) or "nobody")
        )
    else:
        lines.append("  A device signed in to Tailscale as %s opens it, and no other." % reach.login)
    return lines


def not_yet_lines(line: CommandLine, reach: Publishing) -> list[str]:
    """Why no command can open the document on another device yet; nothing when one can."""
    match reach, add_refuses(add_words(line)), let_in_by(line, reach):
        case CannotPublish(why), _, _:
            return ["On a phone or another computer: not yet, because %s." % why]
        case CanPublish(), str(why), _:
            return ["On a phone or another computer: not yet, because %s. Rename it, then ask again." % why]
        case _, _, AccessUnusable(file):
            return [
                "On a phone or another computer: not yet. A server lets nobody in while it cannot read",
                "%s, which says who may open it. The person who owns the pins corrects it." % file,
            ]
        case ((CanPublish() | CanForward()), _, KeptAccess()):
            return []


def elsewhere_lines(line: CommandLine, reach: Publishing, built: bool) -> list[str]:
    """How to open the document on a phone or another computer."""
    if why := not_yet_lines(line, reach):
        return why
    match reach, let_in_by(line, reach):
        case CanPublish(_, login), KeptAccess() as kept:
            return add_lines(line, kept, login, built)
        case CanForward(), KeptAccess() as kept:
            return forward_lines(line, kept, reach)
        case (CannotPublish(), _) | (_, AccessUnusable()):
            return []


def image_lines(kind: Kind) -> list[str]:
    """How the image is made where `limn add` starts the server: a service makes none, because nobody would see why its
    start takes minutes."""
    match kind:
        case Hangul() | Word() | Typst() | ViewOnlyPdf() | FigureMap():
            return ["Before the next command, make the image, which that command does not:", "  limn para setup"]
        case Latex() | BrowserText():
            return ["Run that once first in any case: it makes the TeX image, which the next command does not."]


def open_lines(line: CommandLine, tools: Tools, reach: Publishing, kind: Kind) -> list[str]:
    """The commands that open the document, which is of this kind."""
    lines = [
        "On this computer only:",
        "  %s" % serve_words(line, "--auth", "local"),
        "  Open the address of the line it prints as `address`. It runs until Ctrl+C or the end of its process",
        "  (`limn stop` is for instances and does not end it), and the same command brings its pins back.",
        *state_lines(line.state),
    ]
    match reach, tools:
        case CanPublish(), ContainerToMake():
            lines += image_lines(kind)
        case _, (ToolsReady() | ToolsInContainer() | ContainerToMake() | ToolsMissing() | DockerRefuses()):
            pass
    return [*lines, *elsewhere_lines(line, reach, is_built(kind))]


def running_lines(servers: Sequence[RunningInstance | RunningByHand], reach: Publishing, built: bool) -> list[str]:
    """What to do with a document that is open."""
    lines = ["Open the address above. Do not start another server for this document: its pins are in this one."]
    match servers[0]:
        case RunningInstance(name, _, OffTailnet(address)):
            lines.append("To open it on other devices: `limn start %s` leads %s to it again." % (name, address))
        case RunningByHand(_, OnlyHere(), CommandLine() as again):
            if not not_yet_lines(again, reach):
                lines.append("To open it on other devices, stop that server first. Then:")
            lines.extend(elsewhere_lines(again, reach, built))
        case RunningByHand(_, OnlyHere(), None):
            lines.append("To open it on other devices, stop that server, and give the options it was started with to")
            lines.append("`limn add`, with its state folder after --state-dir (`limn add --help`).")
        case RunningInstance() | RunningByHand():
            pass
    return lines


def install_lines(missing: Sequence[Tool], kind: Kind) -> list[str]:
    """How a person installs what is missing for this kind of document. The commands need an administrator, so nobody
    else runs them."""
    lines = ["Install what is missing, then run this command again:"]
    if "latexmk" in missing or "synctex" in missing:
        # The container stands in only for a TeX that is not there at all (doctor_rules.tools_for).
        docker = "start Docker, and Limn runs TeX in a container; or " if "latexmk" in missing else ""
        lines += [
            "  TeX             %sinstall TeX:" % docker,
            "    Debian, Ubuntu  sudo apt install latexmk texlive-latex-extra poppler-utils",
            "    macOS           brew install --cask mactex-no-gui && brew install poppler",
        ]
    elif "rhwp" in missing:
        lines.append("  Docker          start it, or install it first: Limn draws Hangul documents in a container")
    elif "soffice" in missing:
        lines += [
            "  LibreOffice     start Docker, and Limn runs it in a container; or install it:",
            "    Debian, Ubuntu  sudo apt install libreoffice-writer poppler-utils",
            "    macOS           brew install --cask libreoffice && brew install poppler",
        ]
    elif any(tool.startswith("pdf") for tool in missing):
        # For LaTeX a container stands in for TeX and Poppler together, so not where TeX is here.
        docker = "" if kind == Latex() else "         start Docker, and Limn runs it in a container; or install it:"
        lines += [
            "  Poppler%s" % docker,
            "    Debian, Ubuntu  sudo apt install poppler-utils",
            "    macOS           brew install poppler",
        ]
    if "limn-typst" in missing:
        lines.append("  limn-typst      https://github.com/dartworklabs/limn#review-a-typst-manuscript")
    return lines


def move_lines(place: ToMove) -> list[str]:
    """What a person moves or renames before Limn takes the document."""
    match place:
        case ReadsTooFarUp(file, root):
            return [
                "%s reads files of %s." % (file.name, root),
                "Limn does not take in a folder that wide. Move those files into the manuscript's folder or repository.",
            ]
        case MainInHome(file):
            return [
                "%s lies in the home folder itself, and Limn copies the manuscript's folder for each build."
                % file.name,
                "Move it and the files it uses into a folder of their own, then run this command on that folder.",
            ]
        case NameRefused(file, why):
            return ["Limn does not open %s: %s." % (file, why), "Rename it, then run this command again."]


def next_lines(
    document: Candidate,
    servers: Sequence[Serving],
    tools: Tools,
    place: Place,
    reach: Publishing,
    in_use: Collection[Path],
) -> tuple[int, list[str]]:
    """The exit status, and the one thing to do."""
    match next_step(servers, tools, place):
        case AlreadyOpen(at):
            return 0, running_lines(at, reach, is_built(document.kind))
        case TurnOn(StoppedInstance(name)):
            return 0, ["Turn it on; its pins are kept:", "  limn start %s" % name, "  limn url %s" % name]
        case OpenAtHome(PaperOfHome(home, address)):
            return 0, [
                "Open %s" % (address or "it on the page of the home: limn url %s" % home),
                "Do not start another server for this document. If the address does not answer: limn status %s" % home,
            ]
        case OpenElsewhere(ClaimedElsewhere(address)):
            return 0, [
                "Open %s" % address,
                "Do not start another server for this document. If the address does not answer, ask its owner.",
            ]
        case RepairClaims(ClaimsUnreadable(file, why)):
            return 1, [
                "%s cannot be used: %s." % (file, why),
                "It says which address keeps the pins of this document. Correct it first, then run this command again.",
            ]
        case MoveFirst(where):
            return 1, move_lines(where)
        case InstallFirst(missing):
            return 1, install_lines(missing, document.kind)
        case AskForDocker(installs):
            by_hand = ["Install what no container stands in for:", *install_lines(installs, document.kind)[1:]]
            return 1, [
                *(by_hand if installs else ()),
                "Let this account use Docker, and Limn runs the tools in a container. An administrator does it:",
                "  https://docs.docker.com/engine/install/linux-postinstall/",
                "Then sign out and in, and run this command again.",
            ]
        case OpenIt(where):
            return 0, open_lines(command_line(document, where, in_use), tools, reach, document.kind)


def choice_lines(candidates: Sequence[Candidate]) -> list[str]:
    """The documents a person chooses from, each as the command to run next."""
    lines = ["Several documents are here. Ask which one is meant, then run:"]
    lines += ["  limn doctor %s" % shlex.quote(str(candidate.file)) for candidate in candidates[:LISTED]]
    if len(candidates) > LISTED:
        lines.append("  … and %d more" % (len(candidates) - LISTED))
    return lines


def nothing_lines(found: NoDocument | NotADocument | LockFile | SectionWithoutMain | TooManyFolders) -> list[str]:
    """Why there is nothing to open, and what a person can do."""
    save = [
        "Save it as .docx, or as PDF, and run `limn doctor` on that file. In a .docx a pin holds paragraph numbers;",
        "in a PDF only a page and a region.",
    ]
    match found:
        case NoDocument(folder, ()):
            return [
                "%s holds no LaTeX, Typst, Hangul, Word, PDF or Markdown document, nor do the folders up to %d levels below."
                % (folder, DEPTH),
                "Name the folder or file of the manuscript. `limn list` shows the manuscripts that are set up already.",
            ]
        case NoDocument(folder, exportable):
            names = ", ".join(file.name for file in exportable[:LISTED])
            return ["%s holds only files that Limn does not open: %s" % (folder, names), *save]
        case TooManyFolders(folder):
            return [
                "%s holds too many folders: no document is in the first %d of them." % (folder, FOLDERS_MAX),
                "Name the folder or file of the manuscript.",
            ]
        case NotADocument(file):
            return ["Limn does not open %s." % file.name, *save]
        case LockFile(file, ()):
            return ["%s." % not_the_document(file), "Run `limn doctor` on the document."]
        case LockFile(file, documents):
            return [
                "%s." % not_the_document(file),
                "Name the document itself:",
                *("  limn doctor %s" % shlex.quote(str(document)) for document in documents[:LISTED]),
            ]
        case SectionWithoutMain(file):
            return [
                "%s has no \\documentclass, and no main file near it reads it." % file,
                "Run `limn doctor` on the main file, the one with \\documentclass.",
            ]


def kept_in(document: Candidate, place: Place, around: Surroundings) -> list[Path]:
    """The state folders with the pins of the document: those of the instances and servers that hold it, else the one a
    new server would take."""
    file = document.file.resolve()
    holders = [one for one in (*around.instances, *around.servers.values()) if file in one.documents]
    if states := list(dict.fromkeys(one.state for one in holders if one.state is not None)):
        return states
    if holders:
        return []
    match place:
        case MainInHome() | NameRefused() | ReadsTooFarUp():
            return []
        case MainFile() | MainBelow() | SingleDoc():
            return [command_line(document, place, around.states()).state.folder]


def report(
    found: Found, own_listener: OwnListener, ask_docker: AskDocker, documents_of: DocumentsOf, check_state: CheckState
) -> tuple[int, list[str]]:
    """The exit status and the whole answer."""
    match found:
        case SeveralDocuments(candidates):
            return 1, section("Next", choice_lines(candidates))
        case NoDocument() | NotADocument() | LockFile() | SectionWithoutMain() | TooManyFolders():
            return 1, section("Next", nothing_lines(found))
        case OneDocument(chosen):
            installed = installed_programs()
            place, tools = place_of(chosen), tools_here(chosen, installed, ask_docker)
            around = surroundings(installed, own_listener, documents_of)
            reach = publishing(installed, around)
            servers = serving(chosen.file, reach, around, documents_of)
            status, steps = next_lines(chosen, servers, tools, place, reach, around.states())
            troubles = [one for state in kept_in(chosen, place, around) for one in check_state(state)]
            return status, [
                *section("Document", document_lines(found, place)),
                *section("Tools", tools_lines(tools, chosen.kind)),
                *section("Open now", serving_lines(servers)),
                *section("Agents", agent_lines(servers)),
                *(section("Pins", trouble_lines(troubles)) if troubles else ()),
                "",
                *section("Next", steps),
            ]


def cmd_doctor(
    argv: Sequence[str],
    own_listener: OwnListener,
    ask_docker: AskDocker,
    documents_of: DocumentsOf,
    check_state: CheckState,
) -> int:
    """`limn doctor` -> exit status (EXITS); what is wrong with the pins is said and does not change it. CliError for a path that is not there."""
    given = Path(parse_doctor(argv).path)
    if not given.exists() and given.parts[:1] == ("~",):  # a shell leaves a quoted `~` as it is
        given = given.expanduser()
    if not given.exists():
        raise CliError("no such folder or file: %s" % given)
    status, lines = report(locate(given.resolve()), own_listener, ask_docker, documents_of, check_state)
    print("\n".join(map(on_one_line, lines)))  # a name may hold a line end, or bytes that are not UTF-8
    return status
