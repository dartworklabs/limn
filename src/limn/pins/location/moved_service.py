"""Where the texts of pins went that left their file for another one of the document
(docs/adr/0154-a-text-that-goes-to-another-file.md, docs/handbook/domain.md §다른 파일로 간 글).

The upkeep asks (look) before it takes the pin lock; the re-sync takes the answers (place) under the lock for the pins it
would lose, looks at the lines once more, and never searches itself. Only a pin whose text is not in its file any more is
looked for. The document is then read twice: as the builds whose pages are kept read it, and as it is, from its main file
through the files each file names. A file that is not reached so - a draft, a letter that quotes the paper - is not part
of it. One that is only reached by a name that may mean it (\\todo{draft}, an \\input in an \\iffalse) counts when it is
asked whether a text stands once, and no pin goes there before a build has read it. What makes an answer certain is said
in moved_rules.

A document of one file (Word, Markdown) has nothing else to read, then or now. When it is served from a file of another
name, because the first was renamed or a new version was saved beside it, its pins stand on a file that is no part of
it any more, and are looked for in the new one.

No file is written, and nothing is kept past the run.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path, PurePosixPath
from typing import TypeAlias, final

from limn.pins.location.copies_store import SyncedCopies
from limn.pins.location.moved_rules import DocumentText, MovedText, Text, moved_text, named_files, read_part, written
from limn.pins.location.synced_rules import Stood, stands_on, version_matched
from limn.platform.files import BadPath, ManuscriptFile, ManuscriptReadError, NotAFile, OutsideTree, file_in_tree

SEARCH_S = 5.0  # all documents of one pass
FILES = 1000  # files of one document; past it the document is not known
DOCUMENT_BYTES = 8 * 2**20  # of all its files


@dataclass(frozen=True)
class ReadDocument:
    """A document: its main file, the folder a pin of it never leaves, the manuscript folder and the state folder, whether
    it is that one file, and what answers how its kept builds read it, each build's files by their paths below folder."""

    main: Path
    folder: Path
    root: Path
    state: Path
    alone: bool
    built: Callable[[], Sequence[Mapping[PurePosixPath, Text]]]


@dataclass(frozen=True)
class PinnedText:
    """An open line pin: its id, its document, its file, there or not, where its text stood in it, the version of the file
    it was last matched on, and whether it is lost."""

    id: int
    document: ReadDocument
    path: Path
    stood: Stood
    synced_at: float | None
    lost: bool

    @property
    def left_behind(self) -> bool:
        """Whether its document is one file, and another one than the pin's."""
        return self.document.alone and self.path != self.document.main


@dataclass(frozen=True)
class NewPlace:
    """The file a pin's text is in now, and its lines there. left_behind: the pin goes there though its own file still has
    the text, since its document is not that file any more."""

    path: Path
    text: MovedText
    left_behind: bool


@dataclass(frozen=True)
class DocumentNow:
    """All that a document says now, and those of its files that it says it reads."""

    text: DocumentText
    reads: frozenset[PurePosixPath]


_Asked: TypeAlias = tuple[int, Path, Stood, float | None]  # a PinnedText's id, path, stood and synced_at


@final
class MovedTexts:
    """What one run knows of the texts that went to another file. look() runs on the upkeep thread alone; place() may be
    asked from any thread, and sees the answers of one whole look."""

    def __init__(self, copies: Callable[[], SyncedCopies], clock: Callable[[], float] = time.monotonic) -> None:
        """Nothing looked for yet. copies are the texts the re-sync keeps, clock what a look is timed by."""
        self._copies = copies
        self._clock = clock
        self._answers: Mapping[_Asked, NewPlace] = {}

    def place(self, pin_id: int, path: Path, stood: Stood, synced_at: float | None) -> NewPlace | None:
        """Where the last look found the text of the pin pin_id, which stood so in path and was matched on its version of
        synced_at; None when it did not, or when the pin was another then: a person may have put it on another text of the
        same lines since."""
        return self._answers.get((pin_id, path, stood, synced_at))

    def look(self, pins: Iterable[PinnedText]) -> None:
        """Look for the text of each of pins that is not in its file any more. Past SEARCH_S no more are looked
        for: they are lost, and looked for again by the next look."""
        documents: dict[Path, list[PinnedText]] = {}
        for pin in pins:
            documents.setdefault(pin.document.main, []).append(pin)
        until = self._clock() + SEARCH_S
        answers: dict[_Asked, NewPlace] = {}
        for asked in documents.values():
            if self._clock() < until:
                answers.update(self._found(asked[0].document, asked, until))
        self._answers = answers

    def _found(self, document: ReadDocument, pins: Sequence[PinnedText], until: float) -> dict[_Asked, NewPlace]:
        """The answers for the pins of one document, those found until then."""

        @cache
        def lines(path: Path) -> Text | None:
            """The lines of a file of the document, read once."""
            return _lines(document, path)

        @cache
        def today(path: Path) -> DocumentText | None:
            """What the file says now, None when it cannot be read."""
            text = lines(path)
            return None if text is None else DocumentText({PurePosixPath(path.name): text})

        builds: Sequence[Mapping[PurePosixPath, Text]] | None = None
        strays: list[tuple[PinnedText, PurePosixPath, Text]] = []
        for pin in pins:
            file = _name(document, pin.path)
            as_matched = _mtime(pin.path) == pin.synced_at and not pin.lost
            if file is None or (document.alone or as_matched) and not pin.left_behind:
                continue
            version = lines(pin.path) if as_matched else self._kept(pin)
            if version is None and (pin.lost or not pin.path.exists()):
                builds = document.built() if builds is None else builds
                texts = [build[file] for build in builds if file in build]
                version = version_matched(texts, [pin.stood])
            if version is None or not stands_on([pin.stood], version):
                continue
            own = written(version[pin.stood.lo - 1 : pin.stood.hi])
            if own and (pin.left_behind or (now := today(pin.path)) is None or not now.places(own)):
                strays.append((pin, file, version))
        if not strays:
            return {}
        if not document.alone and builds is None:
            builds = document.built()
        whole = document_now(document) if document.alone or builds else None
        if whole is None:
            return {}
        read = [] if document.alone else [DocumentText(build) for build in builds or ()]
        reads = whole.reads.union(*(builds or ())[:1])  # and what the build on screen read
        alone: dict[int, DocumentText] = {}  # the versions of a document of one file, each indexed once
        answers: dict[_Asked, NewPlace] = {}
        for pin, file, version in strays:
            if self._clock() >= until:
                break
            at = pin.stood
            if document.alone and id(version) not in alone:
                alone[id(version)] = DocumentText({file: version})
            before = [alone[id(version)]] if document.alone else read
            found = (moved_text(was, whole.text, file, version, at.lo, at.hi) for was in before)
            to = next((place for place in found if place is not None), None)
            if to is not None and to.file in reads:
                there = NewPlace(document.folder / to.file, to, pin.left_behind)
                answers[pin.id, pin.path, at, pin.synced_at] = there
        return answers

    def _kept(self, pin: PinnedText) -> Text | None:
        """The version pin was last matched on, when this run kept it."""
        copies = self._copies()
        left = copies.left(str(pin.path), pin.id) if pin.lost else None
        version = copies.get(str(pin.path), pin.synced_at) if left is None else left.lines
        return version


def document_now(document: ReadDocument) -> DocumentNow | None:
    """All that document says now: its main file and every file reached from it by name. A file outside its folder, by its
    name or through a link, is not looked at: no pin of the document can stand there. None when a file cannot be read, or
    when they are more than FILES or DOCUMENT_BYTES: a part of a document does not tell what stands in it once."""
    main = _name(document, document.main)
    if main is None:
        return None
    texts: dict[PurePosixPath, Text] = {}
    says: dict[PurePosixPath, frozenset[PurePosixPath]] = {}
    waiting = [main]
    seen = {main}
    size = 0
    while waiting:
        file = waiting.pop()
        found = _in_folder(document, document.folder / file)
        if found is None:
            continue  # a name that means no file of the document
        try:
            size += 0 if document.alone else found.path.stat().st_size
            if size > DOCUMENT_BYTES or len(texts) >= FILES:
                return None
            lines = found.snapshot_checked()[0]
        except (ManuscriptReadError, OSError):
            return None
        texts[file] = lines if document.alone else read_part(file, lines)
        if document.alone:
            break
        named = named_files(file, texts[file], main)
        says[file] = named.does
        waiting += [name for name in named.may - seen if name.suffix.lower() in _SOURCES]
        seen |= named.may
    reads, waiting = {main}, [main]
    while waiting:
        more = says.get(waiting.pop(), frozenset()) & texts.keys() - reads
        reads |= more
        waiting += more
    return DocumentNow(DocumentText(texts), frozenset(reads)) if texts else None


_SOURCES = (".tex", ".typ", ".ltx")  # the files whose lines a pin of such a document stands on


def _name(document: ReadDocument, path: Path) -> PurePosixPath | None:
    """The path of a file below the document's folder, None when it is not below it."""
    try:
        return PurePosixPath(path.relative_to(document.folder).as_posix())
    except ValueError:
        return None


def _in_folder(document: ReadDocument, path: Path) -> ManuscriptFile | None:
    """The file of the document at path, None when none is there or a pin of the document could not be on it."""
    match file_in_tree(str(path), document.root, document.state):
        case ManuscriptFile() as found:
            return found if found.path.is_relative_to(document.folder) else None
        case BadPath() | OutsideTree() | NotAFile():
            return None


def _lines(document: ReadDocument, path: Path) -> Text | None:
    """The lines of a file of the document, None when a pin of it could not be there or the file cannot be read."""
    found = _in_folder(document, path)
    try:
        return None if found is None else found.snapshot_checked()[0]
    except (ManuscriptReadError, OSError):
        return None


def _mtime(path: Path) -> float | None:
    """When path was last written, None when it is not there."""
    try:
        return path.stat().st_mtime
    except OSError:
        return None
