"""The source a build was made from, kept with its pages.

What traces a drag back to code numbers the lines of the files its build read: SyncTeX for a LaTeX build, the element
map for a figure. Once a file is edited, those numbers name other text in it as it is now, and a pick against that
build - a pin queued offline, a drag on a PDF older than the manuscript - would land on it. So a build publishes, next
to its PDF, the lines of the source files it read (SOURCE_NAME); a pick carries a range from those lines over to
today's (limn.pins.location.synctex_lines.carry_range).

    {"format": 1, "files": {"<path below the build root, POSIX>": ["<line>", ...]}}

Two kinds of file are kept (collect). Of the manuscript's source list, the text sources a pick answers lines in
(LINE_SUFFIXES). And, whatever their suffix, the files the build's own line numbers name: a LaTeX build's SyncTeX
inputs (synctex_inputs - a .tikz, .pgf, .txt or .ltx its TeX read as input, a listing printed from its file) and the
scripts a figure's map names. A LaTeX build reads them from the build copy after latexmk ran, a figure import from the
figure's folder when it imports; each through descriptors that follow no link below the root. The record is written
into the page folder before the folder gets its name, so it is published with the pages, kept when a held folder is
slimmed and removed with the folder. A folder without one (a build of an older Limn, a view-only document) has no
record, and a pick against it uses the numbers as they are. See docs/handbook/build-sync.md §빌드가 읽은 원고 줄.
"""

import json
import os
import stat
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from limn.builds import warm
from limn.builds.contracts import References
from limn.builds.source_parse import SOURCE_FORMAT, InputNames, PublishedInputs, is_object, is_utf8
from limn.platform.files import dot_named, read_below
from limn.platform.paragraph_parts import FILE_LIMIT, Unreadable, holds_paragraphs
from limn.platform.paragraphs import paragraph_lines
from limn.platform.text import BibliographyText, SyncTeXInputName, manuscript_text, split_lines
from limn.runtime.documents import Doc

SOURCE_NAME = "source.json"  # the record, in the page folder of a LaTeX build or a figure import
_load_json: Callable[[bytes], object] = json.loads
# The suffixes of the manuscript's source list (source_list_queries.SRC_TEX_EXTS) a pick answers lines in: an entry of a
# .bib is found by its key and a .bst is never TeX input.
LINE_SUFFIXES = (".tex", ".sty", ".cls")
# Never kept, even when a build's own line numbers name the file: a pick on a bibliography finds its entry by key in the
# .bib as it is now, or is refused (limn.pins.location.entry_service), so its lines are never carried.
REFUSED_SUFFIXES = (".bib", ".bbl")
FILE_MAX_BYTES = 4 * 1024 * 1024  # a source file larger than this is left out of the record
TOTAL_MAX_BYTES = 16 * 1024 * 1024  # the bytes of source one record holds; files past it are left out
# A record larger than this is not read. JSON doubles a backslash, so a full record of LaTeX can near twice its bytes.
RECORD_MAX_BYTES = 2 * TOTAL_MAX_BYTES + 1024 * 1024


def text_lines(raw: bytes) -> list[str] | None:
    """The lines of a file's bytes as a pick reads the file itself (limn.platform.files.ManuscriptFile.snapshot:
    limn.platform.text.manuscript_text and split_lines), so the two lists compare line for line; None when the bytes are
    no text."""
    text = manuscript_text(raw)
    return None if text is None else split_lines(text)


def lines_below(root: Path, rel: str) -> list[str] | None:
    """The lines of the file at rel below root as it is now, or None when it cannot be read as text. A HWP or Word
    document answers its paragraphs, as it does where a pin reads it (limn.platform.files.ManuscriptFile)."""
    if not holds_paragraphs(rel):
        raw = read_below(root, rel, FILE_MAX_BYTES)
        return None if raw is None else text_lines(raw)
    raw = read_below(root, rel, FILE_LIMIT)
    try:
        return None if raw is None else paragraph_lines(rel, raw)
    except Unreadable:
        return None


def collect(root: Path, sources: Iterable[str], named: Iterable[str] = ()) -> dict[str, list[str]]:
    """The lines of the files ('a/b.tex' below root) that a record keeps.

    sources are files of the manuscript's source list: kept when they carry a suffix of LINE_SUFFIXES (any case).
    named are files the build's own line numbers name - SyncTeX's inputs, the scripts of a figure's map: kept whatever
    their suffix, except REFUSED_SUFFIXES. Either way a file is kept only when read_below reads it within
    FILE_MAX_BYTES and it is text, while the bytes kept stay within TOTAL_MAX_BYTES. The sources are read first, in
    name order, then the named files in name order, so a bulky named file (a drawing written as .pgf) cannot crowd the
    manuscript's own text out of the record. A name that is not UTF-8 (a file named in another encoding, which the
    file system hands over with surrogates) is left out: the record is written as UTF-8 and could not hold it. A file
    that does not qualify is left out; a pick on it then uses the build's numbers as they are."""
    first = sorted({rel for rel in sources if _suffix(rel) in LINE_SUFFIXES and is_utf8(rel)})
    then = sorted({rel for rel in named if _suffix(rel) not in REFUSED_SUFFIXES and is_utf8(rel)} - set(first))
    return lines_of(root, (*first, *then))


def lines_of(root: Path, rels: Iterable[str]) -> dict[str, list[str]]:
    """The lines of the text files at rels ('a/b.tex') below root, in their order: of those read_below reads within
    FILE_MAX_BYTES, while the bytes read stay within TOTAL_MAX_BYTES. A file that does not qualify is left out."""
    kept: dict[str, list[str]] = {}
    total = 0
    for rel in rels:
        raw = read_below(root, rel, min(FILE_MAX_BYTES, TOTAL_MAX_BYTES - total))
        lines = None if raw is None else text_lines(raw)
        if raw is None or lines is None:
            continue
        kept[rel] = lines
        total += len(raw)
    return kept


def _suffix(rel: str) -> str:
    """The suffix of the file name rel, lower-cased ('' without one)."""
    return os.path.splitext(rel)[1].lower()


def identity(path: Path) -> tuple[int, int] | None:
    """Device and inode of a build-copy file as TeX read it."""
    try:
        st = path.stat()
    except (OSError, ValueError):
        return None
    return (st.st_dev, st.st_ino) if stat.S_ISREG(st.st_mode) else None


def encode(files: Mapping[str, list[str]], inputs: Mapping[str, InputNames] | None = None) -> str:
    """Serialize the source lines first. Add published input names within the remaining record byte budget."""
    body = json.dumps({"format": SOURCE_FORMAT, "files": files}, ensure_ascii=False)
    if not inputs:
        return body
    prefix = ', "inputs": {'
    remaining = RECORD_MAX_BYTES - len(body.encode("utf-8")) - len(prefix) - 1
    entries: list[str] = []
    for key, entry in inputs.items():
        if key not in files or not (entry.names or entry.overflow):
            continue
        encoded = json.dumps({key: entry._asdict()}, ensure_ascii=False)[1:-1]
        size = len(encoded.encode("utf-8")) + (2 if entries else 0)
        if size <= remaining:
            entries.append(encoded)
            remaining -= size
    return body[:-1] + prefix + ", ".join(entries) + "}}" if entries else body


def source_key(src: Path, file: Path) -> str | None:
    """The name a record keeps the manuscript file `file` under: its path below the build root src, both with
    symlinks resolved, as 'a/b.tex'. None when the file is not below src or a path cannot be resolved."""
    try:
        below = file.resolve().relative_to(src.resolve())
    except (ValueError, OSError, RuntimeError):
        return None
    return below.as_posix() if below.parts else None


def built_lines(pages: Path, key: str) -> tuple[str, ...] | None:
    """The lines of the file `key` (source_key) as the build of page folder pages read it, from that folder's record.
    None when the folder has no record, the record is not a plain file of at most RECORD_MAX_BYTES, is not JSON of this
    format, or does not hold the file as a list of strings. Nothing is looked up on disk by key: it only names an entry
    of the parsed record."""
    return record_lines(read_record(pages), key)


def read_record(pages: Path) -> object:
    """Decode the bounded private record once for a publication read."""
    raw = read_below(pages, SOURCE_NAME, RECORD_MAX_BYTES)
    if raw is None:
        return None
    try:
        record = _load_json(raw)
    except (ValueError, RecursionError):
        return None
    return record


def record_files(record: object) -> dict[str, tuple[str, ...]]:
    """The lines of every file a record holds, by its path below the build root; empty for no record of this format."""
    files = record.get("files") if is_object(record) else None
    return {
        key: lines for key in (files if is_object(files) else ()) if (lines := record_lines(record, key)) is not None
    }


def record_lines(record: object, key: str) -> tuple[str, ...] | None:
    """The source lines for one key, independent of any optional field."""
    if not isinstance(record, dict) or record.get("format") != SOURCE_FORMAT:
        return None
    files = record.get("files")
    lines = files.get(key) if isinstance(files, dict) else None
    if not isinstance(lines, list) or not all(isinstance(line, str) for line in lines):
        return None
    return tuple(lines)


@dataclass(frozen=True)
class SourceSnapshot:
    """Source lines and alias index decoded from the same publication record."""

    record: object

    @cached_property
    def inputs(self) -> PublishedInputs:
        """Validate the optional index only when a query needs it."""
        return PublishedInputs(self.record)


def _signature(pages: Path) -> tuple[int, int, int, int] | None:
    try:
        st = (pages / SOURCE_NAME).lstat()
    except OSError:
        return None
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns) if stat.S_ISREG(st.st_mode) else None


@dataclass
class SourceRecordCache:
    """Keep one publication of at most 1 MiB per run. Larger records are shared only within a request."""

    _key: tuple[Path, tuple[int, int, int, int]] | None = None
    _snapshot: SourceSnapshot = field(default_factory=lambda: SourceSnapshot(None))
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def read(self, pages: Path) -> SourceSnapshot:
        """Reuse a private record while its file signature holds; never cache a read across a replacement."""
        signature = _signature(pages)
        if signature is None:
            return SourceSnapshot(None)
        key = (pages, signature)
        with self._lock:
            if key == self._key:
                return self._snapshot
        snapshot = SourceSnapshot(read_record(pages))
        if signature[2] <= 1024 * 1024 and signature == _signature(pages):
            with self._lock:
                self._key, self._snapshot = key, snapshot
        return snapshot


class PublicationSources:
    """Share one private source record across every file measured in a publication query."""

    def __init__(self, src: Path, pages: Path, cache: SourceRecordCache) -> None:
        """Bind to one publication; requests that need no lines incur no read."""
        self.src: Path = src
        self.pages: Path = pages
        self.cache: SourceRecordCache = cache

    @cached_property
    def snapshot(self) -> SourceSnapshot:
        """The selected publication; stable through this read even if the cache evicts it."""
        return self.cache.read(self.pages)

    def lines(self, file: Path) -> tuple[str, ...] | None:
        """Read a checkout file's published lines by exact key or a unique case-folded key."""
        key = source_key(self.src, file)
        if key is None:
            return None
        return record_lines(self.snapshot.record, self.snapshot.inputs.key(self.src, key))

    def files(self) -> dict[str, tuple[str, ...]]:
        """Read the lines of every file this publication kept, by its path below the build root."""
        return record_files(self.snapshot.record)

    def names(self, file: Path) -> tuple[SyncTeXInputName, ...]:
        """Literal CLI inputs from this publication, empty for a legacy or absent record."""
        key = source_key(self.src, file)
        if key is None:
            return ()
        return self.snapshot.inputs.by_key.get(self.snapshot.inputs.key(self.src, key), ())


# ---------------------------------------------------------------- The bibliography a build printed

BBL_MAX_BYTES = 4 * 1024 * 1024
BIB_FILES_MAX = 64  # .bib files of one build a drag on an entry looks into


def references_of(doc: Doc, pages: Path) -> References | None:
    """The bibliography the build of page folder pages printed: its .bbl, bounded and read through no link, and the
    .bib files its recipe says it read, below the manuscript and under no dot-named part. None for a document not
    built from source and for a build that left no readable .bbl or no such file."""
    if not doc.builds_from_source:
        return None
    name = doc.main.stem + ".bbl"
    raw = read_below(pages, name, BBL_MAX_BYTES)
    recipe = None if raw is None else read_below(pages, warm.RECIPE_NAME, BBL_MAX_BYTES)
    if raw is None or recipe is None:
        return None
    try:
        stored = _load_json(recipe)
    except (ValueError, RecursionError):
        return None
    reads = warm.stored_reads(stored)
    listed = sorted(rel for rel in (reads.inside if reads else ()) if rel.lower().endswith(".bib"))
    files = tuple(doc.src / rel for rel in listed if not any(map(dot_named, Path(rel).parts)))
    if not files or len(files) > BIB_FILES_MAX:
        return None
    return References(BibliographyText(raw.decode("utf-8", errors="replace")), doc.out / name, files)
