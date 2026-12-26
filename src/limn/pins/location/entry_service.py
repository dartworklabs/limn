"""Find the .bib entry a drag on a bibliography is on, and where an entry prints after a rebuild
(docs/handbook/domain.md §참고문헌 항목): take the page's words, read the build's .bbl and the manuscript's .bib, and
let entry_rules decide. Every doubt answers None, and the caller answers what it did before entries were found."""

import os
import threading
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypeAlias

from limn.pins.location.entry_parse import entry_key, entry_lines, printed_lines, read_bibliography
from limn.pins.location.entry_rules import keyed_entry, picked_entry, printed_places
from limn.pins.location.entry_values import Bibliography, Edges, Entry, EntryKey, KeyMatching, PrintedLine
from limn.pins.needs import PrintedReferences
from limn.platform.files import BadPath, ManuscriptFile, NotAFile, OutsideTree, file_in_tree
from limn.platform.text import SourceLine

BIB_MAX_BYTES = 4 * 1024 * 1024  # a larger .bib is not looked into
LINES_MAX = 1000  # a page with more lines of print is no page of text
PLACES_MAX = 2  # an entry breaks over one column or page end at most; more places are not one entry's

PrintedWord: TypeAlias = tuple[Edges, str]  # a word of a page: its box as the page is displayed, and its text
Piece: TypeAlias = tuple[int, tuple[float, float, float, float]]  # a box on a page, as mark_boxes.MarkPiece


@dataclass(frozen=True)
class EntryPlace:
    """Where an entry stands in the manuscript: its .bib, that file's lines and mtime as read, and its first and last
    line there."""

    file: ManuscriptFile
    lines: Sequence[str]
    mtime: float
    lo: SourceLine
    hi: SourceLine


def entry_at(
    words: Iterable[PrintedWord], box: Edges, references: PrintedReferences, root: Path, state: Path
) -> EntryPlace | None:
    """The .bib entry that box, a drag on a page printing words, is on; None unless one entry of the build's
    bibliography is certain and its key stands once in the .bib files that build read."""
    bibliography = read_bibliography(references.text)
    if bibliography is None:
        return None
    entry = picked_entry(printed_lines(words), box, bibliography)
    return None if entry is None else _place(entry.key, bibliography.keys, references.files, root, state)


def entry_read(
    lines: Iterable[SourceLine], references: PrintedReferences, root: Path, state: Path
) -> EntryPlace | None:
    """The .bib entry that TeX was reading on those lines of the build's .bbl; None when it is not one entry's, or its key
    does not stand once in the .bib files that build read."""
    bibliography = read_bibliography(references.text)
    if bibliography is None:
        return None
    read = [
        next((entry for entry in bibliography.entries.values() if entry.lines[0] <= line <= entry.lines[1]), None)
        for line in lines
    ]
    first = read[0] if read else None
    if first is None or any(entry is not first for entry in read):
        return None
    return _place(first.key, bibliography.keys, references.files, root, state)


def _place(key: EntryKey, matching: KeyMatching, files: Sequence[Path], root: Path, state: Path) -> EntryPlace | None:
    """Where files hold the entry of that key: None when none does or two do, and when a file cannot be looked into,
    since it may hold the key as well."""
    places: list[EntryPlace] = []
    for name in files:
        found = file_in_tree(str(name), root, state)
        match found:
            case NotAFile():
                continue  # deleted since the build: it holds no entry now
            case BadPath() | OutsideTree():
                return None
            case ManuscriptFile():
                pass
        metadata = found.metadata()
        if metadata is None or metadata.st_size > BIB_MAX_BYTES:
            return None
        lines, mtime = found.snapshot()
        if not lines and metadata.st_size:
            return None
        places += [EntryPlace(found, lines, mtime, lo, hi) for lo, hi in entry_lines("\n".join(lines), key, matching)]
    if len(places) != 1:
        return None
    place = places[0]
    # An entry that starts on another's line has no lines of its own to answer.
    return place if entry_key(place.lines, place.lo) is not None else None


def named_bbl(name: str, references: PrintedReferences) -> bool:
    """Whether SyncTeX's file name is the build's own .bbl, and not one a chapter or a unit of it reads."""
    return os.path.realpath(name) == os.path.realpath(references.bbl)


# ---------------------------------------------------------------- Where an entry prints

# (a .bib's lines, the line an entry starts on) -> its key and the computation of its pieces (builds.contracts.EntryMarks).
EntryMarks: TypeAlias = Callable[[Sequence[str], int], tuple[str, Callable[[], tuple[Piece, ...]]] | None]


def entry_marks(
    references: PrintedReferences,
    words: Callable[[], Iterable[Iterable[PrintedWord]]],
    pages: Sequence[tuple[float, float]],
) -> EntryMarks:
    """The asker for where the entries of a .bib print on one build (resolve.entry_marks). The bibliography is read on
    the first entry asked for and words, every page's in order, on the first one computed, both once. One thread asks;
    several may compute at the same time (builds.mark_store.MarkBacklog), and each then waits for that one reading."""
    read: list[Bibliography | None] = []
    printed: list[list[list[PrintedLine]]] = []
    reading = threading.Lock()

    def lines_of() -> list[list[PrintedLine]]:
        """Every page's lines of print as the page is displayed."""
        with reading:
            if not printed:
                printed.append([printed_lines(page) for page in words()])
            return printed[0]

    def pieces(entry: Entry, bibliography: Bibliography) -> tuple[Piece, ...]:
        """The entry's boxes as fractions of their pages, none when it is not found or found in too many places."""
        found: list[Piece] = []
        for number, lines in enumerate(lines_of(), 1):
            if len(lines) > LINES_MAX:
                return ()
            width, height = pages[number - 1]
            for x0, y0, x1, y1 in printed_places(lines, entry, bibliography):
                found.append((number, (x0 / width, y0 / height, (x1 - x0) / width, (y1 - y0) / height)))
        apart = bool(found) and found[-1][0] - found[0][0] > 1
        return () if apart or len(found) > PLACES_MAX else tuple(found)

    def ask(lines: Sequence[str], line: int) -> tuple[str, Callable[[], tuple[Piece, ...]]] | None:
        """The entry that starts on that line of a .bib, when the build printed it."""
        key = entry_key(lines, line)
        if key is None:
            return None
        if not read:
            read.append(read_bibliography(references.text))
        bibliography = read[0]
        entry = None if bibliography is None else keyed_entry(bibliography, key)
        if bibliography is None or entry is None:
            return None
        return entry.key, lambda: pieces(entry, bibliography)

    return ask
