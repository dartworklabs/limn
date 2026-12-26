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
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TypeAlias, final

from limn.platform.tex_names import names_in
from limn.platform.text import FreeText, SourceLine

Text: TypeAlias = Sequence[FreeText]  # a file's lines

CONTEXT = 3  # lines above, and as many below, that a passage may take in to be known by
WORDS = 4  # different words a passage must say: \hline and \end{tabular} may stand once here and once there by chance
COMPARED = 250_000  # lines compared to find one passage; past it the passage counts as unknown

_ENDS_RE = re.compile(r"\s*\\end\{document\}")
_TYPST_READS_RE = re.compile(r"\b(?:import|include)\s+\"([^\"@][^\"]*)\"")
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


def named_files(file: PurePosixPath, lines: Text, main: PurePosixPath) -> frozenset[PurePosixPath]:
    """The files a file of the document whose main file is main may read, all by their paths below its folder: every
    path that a name in its lines could mean, for the caller to see which are there. A comment names nothing, and a name
    a macro puts together is not known."""
    if file.suffix.lower() == ".typ":
        said = "\n".join(line for line in lines if not line.lstrip().startswith("//"))
        names = [match.group(1) for match in _TYPST_READS_RE.finditer(said)]
        return frozenset(_below(file.parent, name) for name in names)
    found = names_in("\n".join(lines))
    names = [one.name for one in found.asked if one.wants in ("text", "any")]
    folders = {main.parent, file.parent}  # TeX counts from the one, a \subfile and a \subimport from the other
    folders |= {folder / named for folder in tuple(folders) for named in found.folders}
    return frozenset(_below(folder, name + end) for folder in folders for name in names for end in ("", ".tex"))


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
