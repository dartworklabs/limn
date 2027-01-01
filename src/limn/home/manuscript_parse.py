"""What a manuscript's text says of itself: whether it is a main file, its title, and the files it reads beside its own
folder. Plain reading of the source, without running TeX: what it cannot tell, a person is asked.

Whoever pushes to a repository writes these texts, and Python holds every thread while a pattern runs. So no pattern
here looks at one stretch again and again: blanks are taken by one \\s* between two other characters, and what stands in
brackets has a length."""

import posixpath
import re
from collections.abc import Sequence
from pathlib import PurePosixPath

from limn.home.values import BuildRoot, MainFile, Title

MAIN_NAMES = ("main", "paper", "manuscript", "ms")
COMMENT = re.compile(r"(\\\\|\\%)|%[^\n]*")
TITLE_MAX = 300
TITLE = re.compile(r"\\(?:title|Title)\b\s*(?:\[[^\]]{0,400}\]\s*)?\{")
# Commands that are no part of the title's words, with what they hold.
ASIDE = re.compile(
    r"\\(?:thanks|footnote|tnoteref|tnotetext|label|vspace|hspace|fontsize|thanksref)\*?\s*(?:\[[^\]]*\])?\{[^{}]*\}"
)
COMMAND = re.compile(r"\\[A-Za-z@]+\*?\s*(?:\[[^\]]*\])?")
TYPST_MAIN = re.compile(r"#set\s+document\s*\(|#show\s*:\s*[\w.-]+\.with\s*\(|#show\s*:\s*(?:doc|it|body)\s*=>")
TYPST_TITLE = re.compile(r'\btitle\s*:\s*(?:"((?:[^"\\]|\\.)*)"|\[([^\[\]]*)\])')
# What a LaTeX source reads by a path of its own.
READS = re.compile(
    r"\\(?:input|include|subfile|includegraphics|includepdf|bibliography|addbibresource|lstinputlisting|graphicspath"
    r"|InputIfFileExists|import|subimport|bibliographystyle|usepackage|documentclass|verbatiminput)\*?\s*"
    r"(?:\[[^\]]{0,400}\]\s*)?\{(\{?[^{}]*(?:\}\s*\{[^{}]*)*)\}?\}"
)
TYPST_READS = re.compile(
    r'(?:#?(?:include|import|image|read|bibliography|csv|json|yaml|toml)\s*(?:\(\s*)?)"([^"\n]{1,1000})"'
)


def is_typst(name: str) -> bool:
    """Whether a file of this name is Typst's."""
    return name.lower().endswith(".typ")


def without_comments(text: str) -> str:
    """A LaTeX source without its comments."""
    return COMMENT.sub(r"\1", text)


def is_main(name: str, text: str) -> bool:
    """Whether the file a build starts from: a LaTeX source with a document class, or a Typst file that sets the document
    up or is named as a main file is."""
    if is_typst(name):
        return PurePosixPath(name).stem.lower() in MAIN_NAMES or TYPST_MAIN.search(text) is not None
    return r"\documentclass" in without_comments(text)


def _held(text: str, start: int) -> str:
    """The text from start to the brace that closes the one before it."""
    depth, at = 1, start
    while at < len(text) and at - start < 4000:
        if text[at] == "\\":
            at += 2
            continue
        depth += {"{": 1, "}": -1}.get(text[at], 0)
        if depth == 0:
            return text[start:at]
        at += 1
    return ""


def title_in(name: str, text: str) -> Title | None:
    """The manuscript's title as its source has it, without the commands in it; None when it has none."""
    if is_typst(name):
        found = TYPST_TITLE.search(text)
        plain = "" if found is None else found[1] or found[2] or ""
    else:
        text = without_comments(text)
        begun = TITLE.search(text)
        plain = "" if begun is None else _held(text, begun.end())
        plain = COMMAND.sub(" ", ASIDE.sub(" ", plain.replace("\\\\", " ").replace("~", " ")))
        plain = re.sub(r"\\([&%$#_{}])", r"\1", plain.replace("{", "").replace("}", ""))
    words = " ".join(plain.split())
    return Title(words[:TITLE_MAX]) if words else None


def reads(name: str, text: str) -> tuple[str, ...]:
    """The paths a source names of the files it reads."""
    if is_typst(name):
        return tuple(found[1] for found in TYPST_READS.finditer(text))
    held = [found[1] for found in READS.finditer(without_comments(text))]
    return tuple(part.strip() for names in held for part in re.split(r"[{},]", names) if part.strip())


def build_root_of(main: MainFile, read: Sequence[tuple[str, str]]) -> BuildRoot:
    """The folder a build copies: the main file's own, or the nearest one above that also holds every file it reads by a
    path with a step up. read is each such path with the folder it is counted from, below the repository's root. A path
    that leaves the repository counts for nothing: the build could not read it anyway."""
    root = posixpath.dirname(main) or "."
    for folder, path in read:
        if ".." not in path.split("/") or path.startswith("/"):
            continue
        place = posixpath.normpath(posixpath.join(folder or ".", path))
        if place == ".." or place.startswith("../"):
            continue
        root = posixpath.commonpath([root, posixpath.dirname(place) or "."]) if root != "." else "."
        root = root or "."
    return BuildRoot(root)
