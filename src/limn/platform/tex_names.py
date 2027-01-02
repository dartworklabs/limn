"""Which files a LaTeX text asks for by name, and where TeX looks for them (docs/handbook/build-sync.md §원고 변화 감지).

A recorder file lists what a build read, never what it looked for in vain. So a file that was not there - the local.cfg
of an \\IfFileExists, a figure.pdf beside the figure.png that was printed - is known only from the names in the text.
Names in, paths out: no file is asked here (limn.builds.run_reads does).
"""

import posixpath
import re
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, TypeAlias

Wants: TypeAlias = Literal["text", "style", "class", "bst", "bib", "picture", "any"]
"""What kind of file a command takes; "any" for a command that is not known, such as a manuscript's own."""

NAME_MAX = 255
MAIN_STEM_MAX = NAME_MAX - len(".synctex(busy)")  # the longest name TeX makes of the main file's is its open SyncTeX
TEXT_SUFFIXES = (".tex", ".sty", ".cls", ".ltx", ".def", ".cfg", ".clo", ".tikz", ".pgf")
"""The files whose text is searched for names."""
PICTURE_SUFFIXES = (".pdf", ".png", ".jpg", ".mps", ".jpeg", ".jbig2", ".jb2", ".PDF", ".PNG", ".JPG", ".JPEG", ".eps")
"""pdfTeX's order for a picture named without a suffix (graphics-def), then what epstopdf converts."""
SUFFIX_OF: Mapping[str, str] = {"style": ".sty", "class": ".cls", "bst": ".bst", "bib": ".bib"}
SUPPORT_SUFFIXES = frozenset(
    (".sty", ".cls", ".clo", ".def", ".cfg", ".fd", ".ldf", ".tex", ".bst", ".bbx", ".cbx", ".lbx", ".code")
)
"""Files of a TeX distribution that one of the same name beside the main file takes the place of."""
TEX_READS = SUPPORT_SUFFIXES | {".bib", ".ltx", ".tikz", ".pgf", ".ist"} | {s.lower() for s in PICTURE_SUFFIXES}
"""Suffixes of files TeX and BibTeX open themselves: one that was there and was not read is not part of the document. A
file of another suffix may have been read by a program the manuscript starts, which no recorder file shows."""

ARGUMENT_MAX = 4 * NAME_MAX
"""The longest argument that is looked at for names: a list of some packages, no paragraph."""
# A command, a sign that a backslash takes the meaning from, or a bracket.
_PIECE = re.compile(r"\\([A-Za-z@]+)|\\[^A-Za-z@]|[{}\[\]]")
# What may stand between a command and its argument: the number of \write18, then stars, blanks and a beamer overlay
# (\includegraphics<2>).
_BETWEEN = re.compile(r"(?:18)?(?:[ \t\n*]|<[^<>{}\\\n]{1,40}>)*")
_PLAIN_INPUT = re.compile(r"\\input[ \t]+([^\s{}\\%]{1,255})")
_NOT_A_NAME = frozenset('\\#$&^~<>|*?"')
_NO_FILES = """
label tag begin end part chapter section subsection subsubsection paragraph subparagraph title author date caption
text emph textbf textit texttt textsc textrm textsf footnote index gls Gls glspl Glspl newlabel hypertarget
hyperlink url href color textcolor definecolor newcommand renewcommand providecommand newenvironment newcounter
setcounter addtocounter setlength addtolength vspace hspace pagestyle thispagestyle pagenumbering mathrm mathbf
mathcal mathbb mathit operatorname item sqrt frac bibitem ProvidesPackage ProvidesClass ProvidesFile
NeedsTeXFormat DeclareOption ExecuteOptions newif bfseries
"""
"""Commands whose arguments name no file, though a file may bear the same name (\\label{intro})."""
_WITHOUT_FILES = frozenset(_NO_FILES.split())


def main_name_fault(name: str) -> str | None:
    """What about a main file's name keeps every LaTeX build of it from ending, whatever the file holds, where the build's
    log does not name the cause; None for nothing. latexmk cannot take a backtick, and TeX writes files beside the main
    file whose names no file system takes when its own is too long. Any other name TeX does not take, one with a percent
    or a dollar sign, is told by its log. Pure."""
    if "`" in name:
        return "holds a backtick, which latexmk cannot build"
    size = len(posixpath.splitext(name)[0].encode("utf-8", "surrogateescape"))
    if size > MAIN_STEM_MAX:
        return "is %d bytes long without its suffix, and TeX takes one of %d at most" % (size, MAIN_STEM_MAX)
    return None


@dataclass(frozen=True)
class Asked:
    """One name a text gives to a command that may take a file."""

    wants: Wants
    name: str


@dataclass(frozen=True)
class Names:
    """What one text asks for, the folders it names (\\graphicspath, the first argument of \\import), in order, and each
    list of picture suffixes it puts in the place of PICTURE_SUFFIXES (\\DeclareGraphicsExtensions)."""

    asked: frozenset[Asked]
    folders: tuple[str, ...]
    suffixes: tuple[tuple[str, ...], ...] = ()


def _wants(command: str) -> Wants | None:
    """The kind of file a command's argument names, or None for a command that takes no file."""
    low = command.lower()
    if command in _WITHOUT_FILES or "cite" in low or low.endswith("ref"):
        return None
    if low.startswith(("usepackage", "requirepackage")):
        return "style"
    if low.startswith(("documentclass", "loadclass")):
        return "class"
    if low == "bibliographystyle":
        return "bst"
    if low in ("bibliography", "addbibresource"):
        return "bib"
    if "graphic" in low or "pdf" in low or "svg" in low:
        return "picture"
    if "input" in low or low in ("include", "iffileexists", "subfile", "import", "subimport"):
        return "text"
    return "any"


@dataclass
class _Group:
    """An open {...} or [...], or the whole text, while it is read."""

    brace: bool
    start: int
    argument_of: str
    """The command it is an argument of, or ""."""
    command: str
    """The command whose next argument may begin at `last`, or ""."""
    last: int
    plain: bool = True
    """Whether it holds neither a command nor a group so far."""


def _closed(bracket: _Group, around: _Group) -> _Group:
    """The group around a bracket that ended: it holds what the bracket held."""
    around.plain = around.plain and bracket.plain
    return around


def _arguments(body: str) -> Iterator[tuple[str, str]]:
    """Each command of the text with each of its arguments in braces that holds no command and no group, in order.

    An option in between is passed over whatever is in it (\\includegraphics[width=0.5\\textwidth]{fig}), and so is an
    argument that holds a command. A group that begins an argument is an argument too (\\graphicspath{{a/}{b/}}). A
    bracket nothing closes - an interval [0, 1) - ends with the group around it. One pass, whatever the text."""
    around: list[_Group] = []
    here = _Group(brace=True, start=0, argument_of="", command="", last=0)
    for piece in _PIECE.finditer(body):
        sign = piece.group()
        if sign in ("{", "["):
            here.plain = here.plain and sign == "["  # a name may hold brackets
            between = _BETWEEN.match(body, here.last) if here.command else None
            if between is None or between.end() < piece.start():
                here.command = ""
            around.append(here)
            command = here.command if sign == "{" else ""
            here = _Group(sign == "{", piece.end(), argument_of=command, command=command, last=piece.end())
        elif sign == "]":
            if not here.brace:
                here = _closed(here, around.pop())
                here.last = piece.end()
        elif sign == "}":
            while around and not here.brace:
                here = _closed(here, around.pop())
            if not around:
                continue  # it closes nothing
            if here.argument_of and here.plain and piece.start() - here.start <= ARGUMENT_MAX:
                yield here.argument_of, body[here.start : piece.start()]
            here = around.pop()
            here.last = piece.end()
        else:
            here.plain = False
            here.command, here.last = piece.group(1) or "", piece.end()


def _uncommented(text: str) -> str:
    """The text without its comments; `\\%` is a printed sign and stays."""
    kept: list[str] = []
    for line in text.split("\n"):
        at = line.find("%")
        while at > 0 and line[at - 1] == "\\":
            at = line.find("%", at + 1)
        kept.append(line if at < 0 else line[:at])
    return "\n".join(kept)


def names_in(text: str) -> Names:
    """The names of files `text` may ask for. A name put together by a macro is not found; a word that is no file's
    name does no harm, since only files that exist are looked at."""
    body = _uncommented(text)
    asked: set[Asked] = {Asked("text", m.group(1)) for m in _PLAIN_INPUT.finditer(body)}
    folders: dict[str, None] = {}
    suffixes: dict[tuple[str, ...], None] = {}
    for command, argument in _arguments(body):
        if command == "DeclareGraphicsExtensions":
            suffixes[tuple(word.strip() for word in argument.split(",") if word.strip())] = None
            continue
        wants = _wants(command)
        if wants is None or "\n" in argument:
            continue
        for word in argument.split(","):
            name = word.strip()
            if not name or len(name) > NAME_MAX or name.startswith("/") or not _NOT_A_NAME.isdisjoint(name):
                continue
            if name.endswith("/"):
                folders[name] = None
            else:
                asked.add(Asked(wants, name))
                if wants == "any" and " " in name:  # \write18{python table.py}
                    asked |= {Asked("any", part) for part in name.split() if "." in part}
    return Names(frozenset(asked), tuple(folders), tuple(suffixes))


def _searched(one: Asked, folders: Sequence[str], orders: Iterable[Sequence[str]]) -> list[list[str]]:
    """The paths TeX tries for one name, first to last, from the folder it runs in: one list, or more when it is not
    known whether the command takes a text or a picture, or which of several orders of picture suffixes is in force."""
    name, suffix = one.name, posixpath.splitext(one.name)[1]
    text = [folder + tried for folder in folders for tried in (name + ".tex", name)]
    if suffix.lower() in {s.lower() for s in PICTURE_SUFFIXES}:
        pictures = [[folder + name for folder in folders]]
    else:
        pictures = [[folder + name + s for s in order for folder in folders] for order in orders]
    match one.wants:
        case "text":
            return [text]
        case "picture":
            return pictures
        case "any":
            return [[folder + name for folder in folders]] if suffix else [text, *pictures]
        case "style" | "class" | "bst" | "bib" as kind:
            own = SUFFIX_OF[kind]
            return [[folder + (name if suffix == own else name + own) for folder in folders]]


SOUGHT_MAX = 500_000
"""The most paths that are looked for: more than any manuscript seen asks for, and a second of work."""


def sought(
    texts: Iterable[Names], run_folder: str, read: Collection[str], read_elsewhere: Iterable[str]
) -> dict[str, frozenset[str]] | None:
    """The files that would be read if they were there: by folder below the build root ('' for the root itself), the
    names TeX tries before the file it read, or all it tries when it read none. None when they are more than SOUGHT_MAX,
    as many folders times many names are.

    texts are those the build read, run_folder is where TeX ran, read the files it read below the root, and
    read_elsewhere the paths of the others: a file of the same name beside the main file is found before those."""
    found: dict[str, set[str]] = {}

    def add(path: str) -> None:
        """Note one path below the root."""
        folder, name = posixpath.split(path)
        if name and path != ".." and not path.startswith("../"):
            found.setdefault(folder, set()).add(name)

    named = list(texts)
    folders = ("", *dict.fromkeys(folder for names in named for folder in names.folders))
    orders = tuple(dict.fromkeys(order for names in named for order in names.suffixes)) or (PICTURE_SUFFIXES,)
    asked = {one for names in named for one in names.asked}
    tried = 0
    for one in asked:
        searched = _searched(one, folders, orders)
        tried += sum(len(way) for way in searched)
        if tried > SOUGHT_MAX:
            return None
        ways = [[posixpath.normpath(posixpath.join(run_folder, path)) for path in way] for way in searched]
        hits = [way for way in ways if any(path in read for path in way)]
        for way in hits or ways:
            for path in way:
                if path in read:
                    break
                add(path)
    for path in read_elsewhere:
        name = posixpath.basename(path)
        if posixpath.splitext(name)[1].lower() in SUPPORT_SUFFIXES:
            add(posixpath.join(run_folder, name))
    return {folder: frozenset(names) for folder, names in found.items()}
