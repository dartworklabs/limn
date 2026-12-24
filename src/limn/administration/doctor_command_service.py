"""The `limn doctor` command line: what it was asked about, and the text that says what to do."""

import argparse
import shlex
from collections.abc import Callable, Sequence
from pathlib import Path

from limn.administration.doctor_rules import next_step
from limn.administration.doctor_scan_service import locate
from limn.administration.doctor_service import (
    OwnListener,
    installed_programs,
    kept_pins,
    machine,
    place_of,
    serving,
    tools_here,
    unused_name,
)
from limn.administration.doctor_values import (
    AlreadyOpen,
    BrowserText,
    Candidate,
    CanForward,
    CannotPublish,
    CanPublish,
    ClaimedElsewhere,
    ContainerToMake,
    DockerTex,
    FigureMap,
    Found,
    GiveWiderFolder,
    InstallFirst,
    Kind,
    Latex,
    Machine,
    MainBelow,
    MainFile,
    NoDocument,
    NotADocument,
    OneDocument,
    OpenElsewhere,
    OpenIt,
    Place,
    Publishing,
    ReadsTooFarUp,
    RunningByHand,
    RunningInstance,
    SectionWithoutMain,
    Serving,
    SeveralDocuments,
    SingleDoc,
    StoppedInstance,
    Tool,
    Tools,
    ToolsInContainer,
    ToolsMissing,
    ToolsReady,
    TurnOn,
    Typst,
    ViewOnlyPdf,
)
from limn.administration.document_claims_service import DocumentsOf, repository_root
from limn.administration.instance_config_store import CliError, config_dir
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
        case MainFile() | SingleDoc() | ReadsTooFarUp():
            pass
    if found.others:
        lines.append("Also there: %s" % ", ".join(str(other.file) for other in found.others[:LISTED]))
        lines.append("If one of those is meant, run `limn doctor <that file>`.")
    return lines


def tools_lines(tools: Tools) -> list[str]:
    """Whether the tools are there."""
    match tools:
        case ToolsReady(()):
            return ["none needed"]
        case ToolsReady(used):
            return ["ready: %s" % ", ".join(used)]
        case ToolsInContainer():
            return ["TeX is not installed here, so Limn runs it in a Docker container. Nothing to install."]
        case ContainerToMake():
            return [
                "TeX is not installed here, so Limn runs it in a Docker container. Nothing to install.",
                "The first start makes the image: it takes minutes and about 1.3 GB of disk.",
            ]
        case ToolsMissing(missing):
            return ["missing: %s" % ", ".join(missing)]


def serving_lines(servers: Sequence[Serving]) -> list[str]:
    """Where the document is open or set up."""
    lines: list[str] = []
    for server in servers:
        match server:
            case RunningInstance(name, local, shared, expected):
                lines.append("yes, by the instance `%s`" % name)
                lines.append("  on this computer   %s" % local)
                if shared is not None:
                    lines.append("  on other devices   %s" % shared)
                elif expected is not None:
                    lines.append(
                        "  on other devices   not now: tailscale does not lead to it. `limn start %s` sets" % name
                    )
                    lines.append("                     %s again" % expected)
                else:
                    lines.append("  on other devices   no")
            case RunningByHand(local):
                lines.append("yes, by a `limn serve` started by hand, on this computer only: %s" % local)
            case StoppedInstance(name):
                lines.append("no; the instance `%s` is set up for it and does not run" % name)
            case ClaimedElsewhere(address):
                lines.append("%s serves it, as .limn/claims.json in its repository says" % address)
    return lines or ["no"]


def agent_lines(about: Machine, servers: Sequence[Serving]) -> list[str]:
    """What an agent on this machine needs to process pins."""
    if about.skills:
        lines = ["the limn skill is installed: %s" % ", ".join(map(str, about.skills))]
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
            case RunningByHand() | StoppedInstance() | ClaimedElsewhere():
                pass
    return lines


# ── what to do next ──


def arguments(place: MainFile | MainBelow | SingleDoc) -> tuple[Path, str]:
    """The manuscript folder, and the options that name the document, quoted for a shell."""
    match place:
        case MainFile(file):
            folder, option = file.parent, ["--main", file.name]
        case MainBelow(root, file):
            folder, option = root, ["--doc", "main=Manuscript:.::%s" % file.relative_to(root).as_posix()]
        case SingleDoc(file):
            title = " ".join(file.name.replace(":", " ").replace(";", " ").split())[:DOC_NAME_MAX]
            folder, option = file.parent, ["--doc", "main=%s:%s" % (title, file.name)]
    return folder, shlex.join(["--manuscript", str(folder), *option])


def add_lines(place: MainFile | MainBelow | SingleDoc, login: str | None, state: Path | None) -> list[str]:
    """The command that keeps the document open for this person's other devices, and what it does."""
    folder, options = arguments(place)
    name = unused_name((repository_root(folder) or folder).name)
    limits = "--no-build --members-only" + (" --allow %s" % login if login else "")
    kept = " --state-dir %s" % shlex.quote(str(state)) if state is not None else ""
    lines = ["  limn add %s %s --extra %s%s" % (name, options, shlex.quote(limits), kept)]
    if login:
        lines.append("  The command is complete: %s is the login this computer has on its tailnet, and" % login)
        lines.append("  only a device signed in to Tailscale with it opens the address.")
        lines.append("  To let another person in: limn member add %s <login>" % name)
    else:
        lines.append("  Nobody can open it before you let them in: limn member add %s <login> --role owner" % name)
    lines.append("  It prints the address, keeps running and starts again by itself. Stop it with: limn stop %s" % name)
    match place:
        case MainFile() | MainBelow():
            lines.append(
                "  Limn makes the PDF at the first start, and the viewer's rebuild button makes a new one after an edit."
            )
        case SingleDoc():
            pass
    if state is not None:
        lines.append("  The pins left so far stay with it.")
    return lines


def elsewhere_lines(place: MainFile | MainBelow | SingleDoc, reach: Publishing, state: Path | None) -> list[str]:
    """How to open the document on a phone or another computer."""
    match reach:
        case CannotPublish(why):
            return ["On a phone or another computer: not yet, because %s." % why]
        case CanPublish(_, login):
            return ["On your phone and your other computers too:", *add_lines(place, login, state)]
        case CanForward(host, login):
            allow = " --allow %s" % login if login else ""
            return [
                "On your phone and your other computers too, for as long as both run:",
                "  limn serve %s --port 18300%s" % (arguments(place)[1], allow),
                "  tailscale serve --bg --https=18200 http://127.0.0.1:18300",
                "  The address is https://%s:18200/. End it with: tailscale serve --https=18200 off" % host,
            ]


def open_lines(place: MainFile | MainBelow | SingleDoc, tools: Tools, reach: Publishing) -> list[str]:
    """The commands that open the document."""
    folder, options = arguments(place)
    lines = [
        "On this computer only:",
        "  limn serve %s --auth local" % options,
        "  Open the address of the line it prints as `address`. It runs until Ctrl+C or the end of its process, and the",
        "  same command brings its pins back.",
    ]
    match reach, tools:
        case CanPublish(), ContainerToMake():
            lines.append("Run that once first in any case: it makes the TeX image, which the next command does not.")
        case _, (ToolsReady() | ToolsInContainer() | ContainerToMake() | ToolsMissing()):
            pass
    return [*lines, *elsewhere_lines(place, reach, kept_pins(folder))]


def running_lines(servers: Sequence[RunningInstance | RunningByHand], place: Place, reach: Publishing) -> list[str]:
    """What to do with a document that is open."""
    lines = ["Open the address above. Do not start another server for this document: its pins are in this one."]
    match servers[0], place:
        case RunningByHand(_, state), (MainFile() | MainBelow() | SingleDoc()):
            lines.append("To open it on other devices, stop that server first. Then:")
            lines.extend(elsewhere_lines(place, reach, state))
        case (RunningInstance(), _) | (RunningByHand(), ReadsTooFarUp()):
            pass
    return lines


def install_lines(missing: Sequence[Tool]) -> list[str]:
    """How a person installs what is missing. The commands need an administrator, so nobody else runs them."""
    lines = ["Install what is missing, then run this command again:"]
    if "latexmk" in missing or "synctex" in missing:
        lines += [
            "  TeX             start Docker, and Limn runs TeX in a container; or install TeX:",
            "    Debian, Ubuntu  sudo apt install latexmk texlive-latex-extra poppler-utils",
            "    macOS           brew install --cask mactex-no-gui && brew install poppler",
        ]
    elif any(tool.startswith("pdf") for tool in missing):
        lines += [
            "  Poppler",
            "    Debian, Ubuntu  sudo apt install poppler-utils",
            "    macOS           brew install poppler",
        ]
    if "limn-typst" in missing:
        lines.append("  limn-typst      https://github.com/dartworklabs/limn#review-a-typst-manuscript")
    return lines


def next_lines(servers: Sequence[Serving], tools: Tools, place: Place, about: Machine) -> tuple[int, list[str]]:
    """The exit status, and the one thing to do."""
    match next_step(servers, tools, place):
        case AlreadyOpen(at):
            return 0, running_lines(at, place, about.publishing)
        case TurnOn(StoppedInstance(name)):
            return 0, ["Turn it on; its pins are kept:", "  limn start %s" % name, "  limn url %s" % name]
        case OpenElsewhere(ClaimedElsewhere(address)):
            return 0, [
                "Open %s" % address,
                "Do not start another server for this document. If the address does not answer, ask its owner.",
            ]
        case GiveWiderFolder(ReadsTooFarUp(file, root)):
            return 1, [
                "%s reads files of %s." % (file.name, root),
                "Limn does not take in a folder that wide. Move those files into the manuscript's folder or repository.",
            ]
        case InstallFirst(missing):
            return 1, install_lines(missing)
        case OpenIt(where):
            return 0, open_lines(where, tools, about.publishing)


def choice_lines(candidates: Sequence[Candidate]) -> list[str]:
    """The documents a person chooses from, each as the command to run next."""
    lines = ["Several documents are here. Ask which one is meant, then run:"]
    lines += ["  limn doctor %s" % shlex.quote(str(candidate.file)) for candidate in candidates[:LISTED]]
    if len(candidates) > LISTED:
        lines.append("  … and %d more" % (len(candidates) - LISTED))
    return lines


def nothing_lines(found: NoDocument | NotADocument | SectionWithoutMain) -> list[str]:
    """Why there is nothing to open, and what a person can do."""
    pdf = "Save it as PDF and run `limn doctor` on the PDF: a pin then holds a page and a region, not source lines."
    match found:
        case NoDocument(folder, ()):
            return [
                "%s holds no LaTeX, Typst, PDF or Markdown document." % folder,
                "Name the folder or file of the manuscript. `limn list` shows the manuscripts that are set up already.",
            ]
        case NoDocument(folder, exportable):
            names = ", ".join(file.name for file in exportable[:LISTED])
            return ["%s holds only files that Limn does not open: %s" % (folder, names), pdf]
        case NotADocument(file):
            return ["Limn does not open %s." % file.name, pdf]
        case SectionWithoutMain(file):
            return [
                "%s has no \\documentclass, and no main file near it reads it." % file,
                "Run `limn doctor` on the main file, the one with \\documentclass.",
            ]


def report(
    found: Found, own_listener: OwnListener, ask_docker: Callable[[], DockerTex], documents_of: DocumentsOf
) -> tuple[int, list[str]]:
    """The exit status and the whole answer."""
    match found:
        case SeveralDocuments(candidates):
            return 1, section("Next", choice_lines(candidates))
        case NoDocument() | NotADocument() | SectionWithoutMain():
            return 1, section("Next", nothing_lines(found))
        case OneDocument(chosen):
            installed = installed_programs()
            about, place, tools = machine(installed), place_of(chosen), tools_here(chosen, installed, ask_docker)
            servers = serving(chosen.file, about.publishing, own_listener, documents_of)
            status, steps = next_lines(servers, tools, place, about)
            return status, [
                *section("Document", document_lines(found, place)),
                *section("Tools", tools_lines(tools)),
                *section("Open now", serving_lines(servers)),
                *section("Agents", agent_lines(about, servers)),
                "",
                *section("Next", steps),
            ]


def cmd_doctor(
    argv: Sequence[str], own_listener: OwnListener, ask_docker: Callable[[], DockerTex], documents_of: DocumentsOf
) -> int:
    """`limn doctor` -> exit status (EXITS). CliError for a path that is not there."""
    given = Path(parse_doctor(argv).path).expanduser()
    if not given.exists():
        raise CliError("no such folder or file: %s" % given)
    status, lines = report(locate(given.resolve()), own_listener, ask_docker, documents_of)
    print("\n".join(lines))
    return status
