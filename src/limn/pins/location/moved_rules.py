"""Whether the text of a pin stands in another file of its document now: the decision, over texts already read
(docs/adr/0154-a-text-that-goes-to-another-file.md, docs/handbook/domain.md §다른 파일로 간 글).

A chapter cut in two, ten chapters put into one file, a paragraph taken to another section: the text is all there, and
the file the pin names no longer has it. The pin goes along only when the document itself says where. Its passage - the
pin's lines, with a few of the lines around them when they alone are not enough - stood once in the whole document as a
build read it, in the pin's file, and stands once in the whole document as it reads now. Then nothing else the document
said or says could be meant. A passage that stands twice on either side, or was changed on the way, tells nothing.

Pure: texts in, a place out.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TypeAlias, final

from limn.platform.tex_code import code_of, quoting
from limn.platform.tex_names import Wants, names_in
from limn.platform.text import FreeText, SourceLine

Text: TypeAlias = Sequence[FreeText]  # a file's lines

CONTEXT = 3  # lines above, and as many below, that a passage may take in to be known by
WORDS = 4  # different words a passage must say: \hline and \end{tabular} may stand once here and once there by chance
COMPARED = 250_000  # lines compared to find one passage; past it the passage counts as unknown

_ENDS_RE = re.compile(r"\s*\\end\{document\}")
_TYPST_READS_RE = re.compile(r"\b(?:import|include)\s+\"([^\"@][^\"]*)\"")
# What begins a comment in Typst, or hides the signs of one: an address, an escaped sign, a string, raw text.
_TYPST_STEP_RE = re.compile(
    r"https?://\S*|\\.|\"(?:\\.|[^\"\\\n])*\"|(?P<raw>`{3,}|``?)|(?P<line>//[^\n]*)|(?P<block>/\*)", re.DOTALL
)
_TYPST_BLOCK_RE = re.compile(r"/\*|\*/")
_COMMAND_RE = re.compile(r"\\(?:[A-Za-z@]+|.)")
_BUILT_RE = re.compile(r"\\(?:begin|end)\s*\{[^{}]*\}")
_HAN = "\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff"
_WORD_RE = re.compile(rf"[{_HAN}]|[^\W\d_{_HAN}]{{2,}}")


@dataclass(frozen=True)
class MovedText:
    """Where a pin's text is now: the file, by its path below the document's folder, its first and last line there, and
    the lines themselves without blank ones, each run of white space one space."""

    file: PurePosixPath
    lo: SourceLine
    hi: SourceLine
    text: tuple[FreeText, ...]


@dataclass(frozen=True)
class _Rows:
    """The lines of one file that are not blank, white space evened out, and the number of each."""

    texts: tuple[FreeText, ...]
    numbers: tuple[SourceLine, ...]


@dataclass(frozen=True)
class Standing:
    """Where a passage stands: a file, and the line each of its rows is on there."""

    file: PurePosixPath
    numbers: tuple[SourceLine, ...]


def read_part(file: PurePosixPath, lines: Text) -> Text:
    """The lines of a file that its document reads: of a LaTeX file those up to \\end{document}."""
    ends = () if file.suffix.lower() == ".typ" else (n for n, line in enumerate(lines) if _ENDS_RE.match(line))
    return lines[: next(iter(ends), len(lines))]


@dataclass(frozen=True)
class NamedFiles:
    """The files a file of a document names, by their paths below the document's folder, whether they are there or not:
    those it may read, and those of them that it says it reads."""

    may: frozenset[PurePosixPath]
    does: frozenset[PurePosixPath]


def named_files(file: PurePosixPath, lines: Text, main: PurePosixPath) -> NamedFiles:
    """What a file of the document whose main file is main names: every path that a name in its lines could mean, for the
    caller to see which are there. A comment names nothing, and a name a macro puts together is not known.

    A name given to a command that is not known, as in \\chapterfile{intro} and in \\todo{draft}, and one in a part TeX
    passes over (\\iffalse, a comment environment) may be a file of the document, and only a build can tell."""
    if file.suffix.lower() == ".typ":
        names = [match.group(1) for match in _TYPST_READS_RE.finditer(_typst_code("\n".join(lines)))]
        read = frozenset(_below(file.parent, name) for name in names)
        return NamedFiles(read, read)
    how = quoting([lines])
    code = code_of(lines, how)
    said = "\n".join(line for line, literal in zip(code.lines, code.literal, strict=True) if not literal)
    does = _named(file, how.without_held(said), main, ("text",))
    return NamedFiles(does | _named(file, "\n".join(lines), main, ("text", "any")), does)


def _named(
    file: PurePosixPath, said: FreeText, main: PurePosixPath, wants: Collection[Wants]
) -> frozenset[PurePosixPath]:
    """The paths that the names said gives to commands of these kinds could mean."""
    found = names_in(said)
    names = [one.name for one in found.asked if one.wants in wants]
    folders = {main.parent, file.parent}  # TeX counts from the one, a \subfile and a \subimport from the other
    folders |= {folder / named for folder in tuple(folders) for named in found.folders}
    return frozenset(_below(folder, name + end) for folder in folders for name in names for end in ("", ".tex"))


def _typst_code(text: FreeText) -> FreeText:
    """Typst text without its comments and its raw text. A block comment holds others whole, and what nothing closes
    takes the rest. Two straight quotation marks on a line of prose are taken for a string: a comment that begins between
    them is not seen."""
    kept: list[FreeText] = []
    done = at = 0
    while (step := _TYPST_STEP_RE.search(text, at)) is not None:
        at = step.end()
        if step["line"] is None and step["block"] is None and step["raw"] is None:
            continue
        kept.append(text[done : step.start()])
        if step["block"] is not None:
            at = _typst_block_end(text, at)
        elif step["raw"] is not None and step["raw"] != "``":
            closes = text.find(step["raw"], at)
            at = len(text) if closes < 0 else closes + len(step["raw"])
        done = at
    return " ".join((*kept, text[done:]))


def _typst_block_end(text: FreeText, start: int) -> int:
    """Where the block comment of text ends whose first sign ends at start."""
    depth = 1
    for sign in _TYPST_BLOCK_RE.finditer(text, start):
        depth += 1 if sign[0] == "/*" else -1
        if not depth:
            return sign.end()
    return len(text)


def _below(folder: PurePosixPath, name: FreeText) -> PurePosixPath:
    """The file name counted from folder; from the document's folder when it begins with a slash."""
    parts: list[FreeText] = []
    for part in PurePosixPath(name.lstrip("/") if name.startswith("/") else folder / name).parts:
        if part == ".." and parts and parts[-1] != "..":
            parts.pop()
        else:
            parts.append(part)
    return PurePosixPath(*parts)


def written(lines: Text) -> tuple[FreeText, ...]:
    """The lines that are not blank, white space evened out: what two versions of a passage are compared by."""
    return _rows(lines).texts


def _rows(lines: Text) -> _Rows:
    """The rows of a file's lines."""
    kept = [(text, SourceLine(number)) for number, line in enumerate(lines, 1) if (text := " ".join(line.split()))]
    return _Rows(tuple(text for text, _ in kept), tuple(number for _, number in kept))


@final
class DocumentText:
    """All that a document says at one moment: the files it reads, each by its path below the document's folder."""

    def __init__(self, files: Mapping[PurePosixPath, Text]) -> None:
        """Index every line of files."""
        self._files: dict[PurePosixPath, _Rows] = {file: _rows(lines) for file, lines in files.items()}
        self._at: dict[FreeText, list[tuple[PurePosixPath, int]]] = {}  # the file and the row of each line like it
        for file, rows in self._files.items():
            for row, text in enumerate(rows.texts):
                self._at.setdefault(text, []).append((file, row))

    def places(self, passage: Sequence[FreeText]) -> list[Standing] | None:
        """Every place where passage, at least one row, stands whole. None when telling takes too long."""
        rarest = min(range(len(passage)), key=lambda n: len(self._at.get(passage[n], ())))
        starts = self._at.get(passage[rarest], [])
        if len(starts) * len(passage) > COMPARED:
            return None
        found: list[Standing] = []
        for file, row in starts:
            rows, first = self._files[file], row - rarest
            if first >= 0 and rows.texts[first : first + len(passage)] == tuple(passage):
                found.append(Standing(file, rows.numbers[first : first + len(passage)]))
        return found


def moved_text(
    was: DocumentText, now: DocumentText, file: PurePosixPath, version: Text, lo: SourceLine, hi: SourceLine
) -> MovedText | None:
    """Where the lines lo..hi of version, the text file had when the pin stood on it, are in another file of the document
    now. was is the document as a build read it before, now as it reads today. None when they are not told for certain."""
    rows = _rows(version)
    own = [row for row, number in enumerate(rows.numbers) if lo <= number <= hi]
    if not own:
        return None
    first, last = own[0], own[-1]
    if not now.places(rows.texts[first : last + 1]):
        return None  # the pin's own lines stand nowhere, and with lines around them neither
    around = sorted(((up, down) for up in range(CONTEXT + 1) for down in range(CONTEXT + 1)), key=sum)
    for up, down in around:
        if first < up or last + down >= len(rows.texts):
            continue
        passage = rows.texts[first - up : last + down + 1]
        if not _says_enough(passage):
            continue
        before, after = was.places(passage), now.places(passage)
        if before is None or after is None or len(before) != 1 or len(after) != 1:
            continue
        if before[0].file == file and after[0].file != file:
            numbers = after[0].numbers[up : up + last - first + 1]
            return MovedText(after[0].file, numbers[0], numbers[-1], rows.texts[first : last + 1])
    return None


def _says_enough(passage: Sequence[FreeText]) -> bool:
    """Whether a passage says WORDS different words, commands, the names of environments and lone letters aside."""
    said = " ".join(_COMMAND_RE.sub(" ", _BUILT_RE.sub(" ", line)) for line in passage)
    return len(set(_WORD_RE.findall(said))) >= WORDS
