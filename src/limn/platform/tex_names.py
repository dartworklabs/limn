"""Which files a LaTeX text asks for by name, and where TeX looks for them (docs/handbook/build-sync.md §원고 변화 감지).

A recorder file lists what a build read, never what it looked for in vain. So a file that was not there - the local.cfg
of an \\IfFileExists, a figure.pdf beside the figure.png that was printed - is known only from the names in the text.
Names in, paths out: no file is asked here (limn.builds.engine does).
"""

import posixpath
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, TypeAlias

Wants: TypeAlias = Literal["text", "style", "class", "bst", "bib", "picture", "any"]
"""What kind of file a command takes; "any" for a command that is not known, such as a manuscript's own."""

NAME_MAX = 255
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

# A command, or an argument without braces, line breaks or commands in it.
_PIECE = re.compile(r"\\([A-Za-z@]+)|\{([^{}\\\n]{1,%d})\}" % (4 * NAME_MAX))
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


@dataclass(frozen=True)
class Asked:
    """One name a text gives to a command that may take a file."""

    wants: Wants
    name: str


@dataclass(frozen=True)
class Names:
    """What one text asks for, and the folders it names (\\graphicspath, the first argument of \\import), in order."""

    asked: frozenset[Asked]
    folders: tuple[str, ...]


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


def _is_argument(between: str) -> bool:
    """Is `between`, from a command or its last argument to the next one, nothing but a star, an option and blanks?"""
    rest = between.strip(" \t\n*{")
    return not rest or (rest[0] == "[" and rest[-1] == "]")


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
    command, last = "", 0
    for piece in _PIECE.finditer(body):
        if piece.group(1) is not None:
            command, last = piece.group(1), piece.end()
            continue
        wants = _wants(command) if command and _is_argument(body[last : piece.start()]) else None
        if wants is None:
            continue
        last = piece.end()
        for word in piece.group(2).split(","):
            name = word.strip()
            if not name or len(name) > NAME_MAX or name.startswith("/") or not _NOT_A_NAME.isdisjoint(name):
                continue
            if name.endswith("/"):
                folders[name] = None
            else:
                asked.add(Asked(wants, name))
                if wants == "any" and " " in name:  # \write18{python table.py}
                    asked |= {Asked("any", part) for part in name.split() if "." in part}
    return Names(frozenset(asked), tuple(folders))


def _searched(one: Asked, folders: Sequence[str]) -> list[list[str]]:
    """The paths TeX tries for one name, first to last, from the folder it runs in: one list, or two when it is not
    known whether the command takes a text or a picture."""
    name, suffix = one.name, posixpath.splitext(one.name)[1]
    text = [folder + tried for folder in folders for tried in (name + ".tex", name)]
    pictured = [suffix] if suffix.lower() in {s.lower() for s in PICTURE_SUFFIXES} else []
    picture = [folder + (name if pictured else name + s) for s in pictured or PICTURE_SUFFIXES for folder in folders]
    match one.wants:
        case "text":
            return [text]
        case "picture":
            return [picture]
        case "any":
            return [[folder + name for folder in folders]] if suffix else [text, picture]
        case "style" | "class" | "bst" | "bib" as kind:
            own = SUFFIX_OF[kind]
            return [[folder + (name if suffix == own else name + own) for folder in folders]]


def sought(
    texts: Iterable[Names], run_folder: str, read: Collection[str], read_elsewhere: Iterable[str]
) -> dict[str, frozenset[str]]:
    """The files that would be read if they were there: by folder below the build root ('' for the root itself), the
    names TeX tries before the file it read, or all it tries when it read none.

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
    asked = {one for names in named for one in names.asked}
    for one in asked:
        ways = [
            [posixpath.normpath(posixpath.join(run_folder, path)) for path in way] for way in _searched(one, folders)
        ]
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
