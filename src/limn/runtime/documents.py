"""The documents one viewer serves (docs/handbook/domain.md §여러 문서): a document, and what a lookup by key answers.

A single paper repo has several documents - the body, the review response, the cover letter. One viewer (one
address) switches between them by key (?doc=). The pin store is singular - pin numbers are unique across documents
so "handle #12" is unambiguous - while build, page images, PDF copy and build history live under a per-document
folder (Doc.dir). Every service that acts on a document takes it as an argument: nothing reads a "current document"
(docs/handbook/code-style-roadmap.md R5). A request that names a key the instance does not serve is answered with
the keys it does serve; silently falling back to the first document would attach a pin to the wrong document.

The lookups over the instance's documents (by key, by file, a pin's document, a request's document) take the list
as an argument; the list itself is the composition root's (server.DOCS). DocumentFacts is what the request parsers
read about a document from the disk, and to_source maps a SyncTeX path in a document's build copy back to the
manuscript.
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, NamedTuple, TypeAlias

from limn.platform.tex_names import Names
from limn.security.values import AuthorityScope

MAP_SUFFIX = ".limnmap.json"

DOC_KEY_RE = re.compile(r"[a-z0-9-]{1,24}")
DOC_NAME_MAX = 40
DOCS_MAX = 12
DEFAULT_DOC_KEY = "main"

# What a document is, read once from a --doc path's suffix (limn.administration.serve_documents.parse_doc_arg);
# an instance started without --doc serves one "tex" or "typst" document; .hwp, .hwpx and .docx are PARAGRAPH_KINDS; a path ending in MAP_SUFFIX is a "figure", one ending
# in ".md" a "markdown" document, which the browser draws from its source (ADR-0025), and one whose suffix is in
# TEXT_SUFFIXES a "text" document: plain text or source code the browser shows line for line (ADR-0029).
# Branches ask a capability of Doc - builds_from_source, watches_files, takes_line_pins, shows_revisions, view_only,
# has_element_map, renders_in_browser, takes_suggestions - never the kind. Only what reports the kind itself reads it:
# the API's kind, a document's authority identity, the startup line (docs/handbook/domain.md §여러 문서).
DocKind: TypeAlias = Literal["tex", "typst", "hwp", "word", "pdf", "figure", "markdown", "text"]

# The suffixes (any case) of the documents whose paragraphs stand for lines (limn.platform.paragraphs).
PARAGRAPH_KINDS: Mapping[str, DocKind] = {".hwp": "hwp", ".hwpx": "hwp", ".docx": "word"}

# The suffixes (compared case-insensitively) a --doc path registers as a "text" document (ADR-0029 D2): a closed list,
# so that a suffix's kind is chosen once - a suffix added later only adds a kind where startup refused before, and one
# that may get a surface of its own (.typ, .ipynb) or that usually holds credentials (.env, .pem, .key) is left out.
# LaTeX's own sources (.tex) and Markdown (.md) keep their kinds; .bib, .sty, .cls and .bst are shown as text.
TEXT_SUFFIXES: frozenset[str] = frozenset(
    {
        # prose and data
        ".txt", ".text", ".rst", ".org", ".adoc", ".csv", ".tsv",
        # configuration
        ".json", ".toml", ".yaml", ".yml", ".ini", ".cfg", ".xml",
        # source code
        ".py", ".pyi", ".r", ".jl", ".m", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".css", ".scss", ".html",
        ".sh", ".bash", ".zsh", ".c", ".h", ".cc", ".cpp", ".hpp", ".java", ".kt", ".go", ".rs", ".swift", ".rb",
        ".lua", ".sql",
        # LaTeX's other sources
        ".bib", ".sty", ".cls", ".bst",
    }
)  # fmt: skip


def name_suffix(name: str) -> str:
    """The lower-cased suffix that registers a file name's kind: from its last dot to the end, once the leading dots are
    set aside - so a dotfile (.py, ..py) has none - and none when the name ends with a dot (a.). Pure.

    Python's Path.suffix answers these names differently from version to version (3.14 changed '..py' and 'a.'), and
    the instance shell (instance_documents.sh) reads a suffix the same way as this, so startup and `limn add` agree on
    every Python (tests/architecture/test_text_suffixes.py runs both over the same names)."""
    base = name.rsplit("/", 1)[-1].lstrip(".")
    if "." not in base or base.endswith("."):
        return ""
    return "." + base.rsplit(".", 1)[1].lower()


def kind_builds_from_source(kind: DocKind) -> bool:
    """Whether documents of `kind` are built from their source by a local compiler.

    The one rule behind Doc.builds_from_source, for the startup decisions made on a parsed --doc
    (serve_documents.DocSpec) before its Doc exists."""
    return kind in ("tex", "typst", "hwp", "word")


def kind_can_pair(kind: DocKind) -> bool:
    """Translation pairing matches LaTeX blocks and requires SyncTeX on both sides."""
    return kind == "tex"


def kind_has_element_map(kind: DocKind) -> bool:
    """Whether documents of `kind` come with a producer-written element map - "figure" only.

    Doc.has_element_map's rule, for the startup decisions made on a parsed --doc (serve_documents.DocSpec) before its
    Doc exists: only such a document may be given a build command (--doc-build)."""
    return kind == "figure"


class PairDecl(NamedTuple):
    """A translation pair the instance declares (--pair, PAIRS): the keys of two documents, the original and its
    translation. The keys never change; a pair points at them."""

    source: str
    translation: str

    @property
    def key(self) -> str:
        """The declaration as it is written on the command line and in the configuration."""
        return "%s=%s" % (self.source, self.translation)


@dataclass(frozen=True)
class RunPaths:
    """The instance's run paths a document reads (limn.runtime.config.RunConfig.paths), fixed when the run starts: the
    composition root makes the documents once the state folder is known and hands each this value."""

    src: Path  # --manuscript: the manuscript tree
    main: Path  # the main .tex of an instance started without --doc
    state: Path  # the instance state folder

    @property
    def build(self) -> Path:
        """The build copy of an instance started without --doc."""
        return self.state / "build"


@dataclass(frozen=True)
class ApartPaths:
    """What a LaTeX document leaves out of its source list because another document owns it, as path parts below its
    build root (docs/handbook/build-sync.md §원고 변화 감지): `folders` are the folders of figure documents, whose
    figure-set files (images and PDFs) are left out; `files` are view-only PDFs, left out one by one - never their
    folder, which is often the manuscript root itself; `mains` are the main files of the other LaTeX documents on the
    same build root, left out one by one as well - documents on one build root share every other file of it. Only the build's source list
    reads this; it names no document and no pin. A suffix is not part of the answer: the source list decides which
    suffixes it asks about."""

    folders: tuple[tuple[str, ...], ...] = ()
    files: tuple[tuple[str, ...], ...] = ()
    mains: tuple[tuple[str, ...], ...] = ()

    @property
    def empty(self) -> bool:
        """Nothing is set apart: the document has no other document's files inside its tree."""
        return not (self.folders or self.files or self.mains)

    def covers(self, parts: tuple[str, ...]) -> bool:
        """Is the file at `parts` (below the build root) inside a set-apart folder, one of the set-apart files or
        another LaTeX document's main file?"""
        if parts in self.files or parts in self.mains:
            return True
        return any(len(parts) > len(folder) and parts[: len(folder)] == folder for folder in self.folders)

    def is_main(self, parts: tuple[str, ...]) -> bool:
        """Is the file at `parts` (below the build root) another LaTeX document's main file?"""
        return parts in self.mains


NO_APART = ApartPaths()

INPUT_CACHE_MAX = (
    32  # parsed recorder files one document keeps: its current and previous builds, with room for a few more
)


class MemoClock:
    """The two clocks a document's manuscript-mtime memo is read against (limn.builds.source_mtime_store owns the rules): the
    wall clock, which dates a measurement for the 2 second memo, and a clock that never goes back, on which the times
    a summary asked and the manuscript watch measured are kept - a wall clock set back must not make a kept value look
    fresh for longer. Each document has its own (Doc.mcache_clock); a test gives a document a clock it controls instead
    of patching the time module."""

    def wall(self) -> float:
        """Seconds since the epoch, as time.time() gives them now."""
        return time.time()

    def steady(self) -> float:
        """Seconds on a clock that never goes back (time.monotonic())."""
        return time.monotonic()


@dataclass
class InputSetCache:
    """One document's memo of parsed latexmk recorder files (.fls), so a poll or a pick does not read and parse a build's
    .fls again (limn.builds.build_inputs_queries.build_inputs). It belongs to the Doc, next to the src_mtime memo and its lock, so
    two documents - or two servers in one process - never share it. An entry is keyed by the caller (the file's path, its
    (mtime_ns, size) and the folders its paths were resolved against), so a file written again misses; what an entry
    holds is a function of that key's bytes alone, a frozen set, so a warm memo answers what a cold one does. At most
    `limit` entries, the oldest dropped first.

    Request threads share it: every read and write of the entries is under the lock. `parse` runs outside the lock, so
    two threads that miss the same key at once both parse it, each gets an equal set, and the later one is kept."""

    limit: int = INPUT_CACHE_MAX
    _entries: dict[tuple[str, int, int, str, str], frozenset[str]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def get(self, key: tuple[str, int, int, str, str], parse: Callable[[], frozenset[str]]) -> frozenset[str]:
        """The entry for key - from the memo while it is there, else what parse() answers, which is then kept."""
        with self._lock:
            hit = self._entries.get(key)
        if hit is not None:
            return hit
        got = parse()
        with self._lock:
            self._entries[key] = got
            while len(self._entries) > self.limit:
                del self._entries[next(iter(self._entries))]
        return got

    def held(self) -> int:
        """How many parsed recorder files the memo holds now: at most `limit`."""
        with self._lock:
            return len(self._entries)


FileStamp: TypeAlias = tuple[int, int, int, int, int]
"""Device, inode, size, mtime_ns and ctime_ns of a file: a write, a replacement and a set-back mtime all change it."""


Sought: TypeAlias = Mapping[str, frozenset[str]]
"""Names of files a build would have read, had they been there, by folder below the build root."""


@dataclass(frozen=True)
class KeptFile:
    """What was read of one manuscript file while it had this stamp: its digest, and the names of files it asks for."""

    stamp: FileStamp
    digest: bytes
    names: Names | None


@dataclass(frozen=True)
class GivenVerdict:
    """Whether the pages of one build were found outdated - None for a build that does not say what it read - when that
    was measured on the steady clock, and whether the manuscript watch did it."""

    outdated: bool | None
    at: float
    by_watch: bool


@dataclass
class FreshnessMemo:
    """One document's memo of whether its PDF is outdated and of the files read to tell
    (limn.builds.page_validity.outdated has the rules). A file's entry is a function of its bytes under one stamp. All
    of it is under the lock."""

    epoch: int = 0
    _files: dict[str, KeptFile] = field(default_factory=dict)
    _sought: tuple[str, tuple[Names | None, ...], Sought | None] | None = None
    _given: tuple[str, GivenVerdict] | None = None
    _made_from: tuple[str, Mapping[str, bytes]] | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def file(self, path: str) -> KeptFile | None:
        """What is kept of the file at path."""
        with self._lock:
            return self._files.get(path)

    def keep_file(self, path: str, kept: KeptFile) -> None:
        """Keep what was read of the file at path until keep_only leaves it out."""
        with self._lock:
            self._files[path] = kept

    def keep_only(self, paths: Collection[str]) -> None:
        """Drop the files that the build now judged did not read, so that the memo holds one build's files."""
        with self._lock:
            if self._files.keys() - paths:
                self._files = {path: kept for path, kept in self._files.items() if path in paths}

    def sought(self, pages: str, texts: tuple[Names | None, ...], find: Callable[[], Sought | None]) -> Sought | None:
        """What find gives for the build of page folder `pages` and the names its texts ask for: found once while
        neither changes. find is called without the lock."""
        with self._lock:
            held = self._sought
        if held is not None and held[:2] == (pages, texts):
            return held[2]
        found = find()
        with self._lock:
            self._sought = (pages, texts, found)
        return found

    def given(self, pages: str) -> GivenVerdict | None:
        """The last verdict on the build of page folder `pages`, when that is the one kept."""
        with self._lock:
            return self._given[1] if self._given is not None and self._given[0] == pages else None

    def give(self, pages: str, outdated: bool | None, at: float, by_watch: bool, epoch: int) -> None:
        """Keep a verdict, unless forget was called since epoch was read, when its measurement began."""
        with self._lock:
            if self.epoch == epoch:
                self._given = (pages, GivenVerdict(outdated, at, by_watch))

    def made_from(self, pages: str) -> Mapping[str, bytes] | None:
        """The digest of each file the build of page folder `pages` was made from, by its path below the build root;
        None when this process did not make it, or it is a LaTeX build, which keeps its record with its pages."""
        with self._lock:
            return self._made_from[1] if self._made_from is not None and self._made_from[0] == pages else None

    def keep_made_from(self, pages: str, files: Mapping[str, bytes]) -> None:
        """Keep what a build that writes a line map was made from; it is about to be the one on screen."""
        with self._lock:
            self._made_from = (pages, files)

    def forget(self) -> None:
        """Drop the verdict, and every one still being measured."""
        with self._lock:
            self.epoch += 1
            self._given = None


@dataclass(frozen=True)
class DrawnPages:
    """The page images of one build: the name of the page folder that holds them, what drew them (compared, never read),
    and what each page shows (limn.builds.pdf_page_parse.page_digests)."""

    folder: str
    drawn_by: object
    shows: tuple[bytes | None, ...]


class DrawnMemo:
    """One document's memory of the pages its last render drew, so that the next draws only what looks otherwise. Only
    this process's own: after a restart every page is drawn once. Used under the document's build lock."""

    def __init__(self) -> None:
        """Nothing was drawn yet."""
        self.last: DrawnPages | None = None

    def forget(self) -> None:
        """Have the next render draw every page."""
        self.last = None


@dataclass(frozen=True)
class GoodByproducts:
    """The LaTeX byproducts a good build left, by their path below the build copy, with the style files and the cold
    digest of the pages that were on screen then (limn.builds.warm.Recipe) and the signature of the manuscript that was
    built with them next."""

    files: Mapping[str, bytes]
    styles: tuple[str, ...]
    cold: str
    taken: bytes


class GoodMemo:
    """One document's memory of what a good build left, for the build after a failed one
    (limn.builds.good_byproducts_service). Only this process's own, and used under the document's build lock."""

    def __init__(self) -> None:
        """Nothing is held."""
        self.held: GoodByproducts | None = None
        """Of the build that runs now, or of the last one when it failed."""

    def take(self) -> GoodByproducts | None:
        """What is held, which is then held no more."""
        held, self.held = self.held, None
        return held


def _parts_below(root: Path, path: Path) -> tuple[str, ...] | None:
    """The parts of `path` below `root`, both with symlinks resolved, when it lies strictly inside; None when it is
    root itself, lies elsewhere or a path cannot be resolved."""
    try:
        parts = path.resolve().relative_to(root).parts
    except (ValueError, OSError, RuntimeError):
        return None
    return parts or None


def apart_paths(src: Path, main: Path, others: Iterable[tuple[DocKind, Path, Path]]) -> ApartPaths:
    """What the LaTeX document with build root `src` and main file `main` sets apart, given the (kind, src, main) of
    every other document the instance serves.

    - A figure document's folder, when it lies strictly inside src and does not hold this document's main file: its
      figure-set files are another document's output, not this document's source. A folder equal to src or holding
      src sets nothing apart - every file of the tree would be left out.
    - A view-only PDF, when the file lies strictly inside src: that one file. Its folder (what the document calls its
      src) is not set apart; it is the manuscript root as often as not.
    - The main file of another LaTeX document on the same build root (its src resolves to this src), when it lies
      strictly inside src and is not this document's own main file: that one file, listed once however many documents
      name it. Nothing else of that document is set apart - documents on one build root share its bibliography, its
      preamble and every file either may \\input. A LaTeX document on another build root - beside src, above it or
      nested in it - sets nothing apart: its folder is its own, and what the two share is not this rule's to say.
    - Anything outside src sets nothing apart.
    - A document the browser draws (a Markdown file) sets nothing apart: the source list keeps only LaTeX and figure-set
      suffixes (limn.builds.source_list_queries.SRC_MTIME_EXTS), so its file is never one of this document's sources.
    Symlinks are resolved on both sides, as limn.platform.files.state_in_source does."""
    try:
        root = src.resolve()
        main_real = main.resolve()
    except (OSError, RuntimeError):
        return NO_APART
    own = _parts_below(root, main_real)
    folders: list[tuple[str, ...]] = []
    files: list[tuple[str, ...]] = []
    mains: list[tuple[str, ...]] = []
    for kind, other_src, other_main in others:
        if kind == "figure":
            below = _parts_below(root, other_src)
            if below is None:
                continue
            try:
                main_real.relative_to(other_src.resolve())
            except ValueError:
                folders.append(below)
            except (OSError, RuntimeError):
                continue
        elif kind == "pdf":
            below = _parts_below(root, other_main)
            if below is not None:
                files.append(below)
        elif kind_builds_from_source(kind):
            try:
                shared = other_src.resolve() == root
            except (OSError, RuntimeError):
                continue
            below = _parts_below(root, other_main) if shared else None
            if below is not None and below != own and below not in mains:
                mains.append(below)
    return ApartPaths(tuple(folders), tuple(files), tuple(mains))


def fresh_build_state() -> dict[str, object]:
    """A document's build state before its first build (what GET /api/build reports then)."""
    return {
        "state": "idle",
        "phase": None,
        "started_at": None,
        "start_ts": None,
        "last_s": None,
        "pages": 0,
        "errors": [],
        "log_tail": "",
        "built_at": None,
        "seq": 0,
        "finished_at": None,
        "last": None,
        "head": None,
        "pull": None,
    }


def _resolved_once(p: Path | None) -> Path | None:
    """p with its symlinks resolved (Path.resolve, which needs no file to exist), or p as given when it cannot be
    resolved; None stays None. Doc keeps what this gives at construction as the path it was registered with."""
    if p is None:
        return None
    try:
        return p.resolve()
    except (OSError, RuntimeError):
        return p


class Doc:
    """One document of a kind (DocKind): 'tex' is LaTeX, lines traced back via SyncTeX; 'pdf' is a view-only PDF,
    pinned by page and region; 'figure' is a PDF a figure repository renders with its element map (limn.builds.figure_map),
    imported rather than built; 'markdown' is a source the browser draws, pinned by its lines, with no pages at all;
    'text' is plain text or source code the browser shows line for line, pinned by its lines, with no pages either.
    What it can do is read from its capability properties (builds_from_source, watches_files, takes_line_pins,
    shows_revisions, view_only, has_element_map, renders_in_browser, takes_suggestions, and runs_build_command and
    rebuildable, which also read its build command), never from kind.

    paths are the instance's run paths (RunPaths, a frozen value), given at construction by the composition root.
    legacy=True means a single document started without --doc: its manuscript and build folders are the run paths'
    own, so the legacy state-folder layout keeps working. root=True puts build artifacts at the state folder
    root (the same place as for a single document). Under --doc, only the LaTeX document keyed main gets this - so
    adding documents to a single-document instance keeps the body's build history (the source of location
    estimation) continuous. A Doc carries its own build lock, build state and its lock, history lock, src_mtime memo
    with its lock and its epoch (a count of the times the memo was expired, so an answer measured across an expiry is
    never stored), the memo of the recorder files parsed for it (input_sets), and the paths its source list leaves out
    (apart) (limn.builds.document_store.BuildDoc).

    Its src and main, and the manuscript root, are also kept as they were registered (registered_src, registered_main,
    registered_manuscript): resolved once, when the composition root makes the document at startup. The revision services name the document's files to Git from these
    and never resolve its folders again, so a folder replaced by a symlink after startup cannot change which file the
    document is (limn.revisions.pathspec_service.registered_repo)."""

    def __init__(
        self,
        key: str,
        name: str,
        kind: DocKind = "tex",
        src: Path | None = None,
        main: Path | None = None,
        legacy: bool = False,
        root: bool | None = None,
        lock: threading.Lock | None = None,
        bstate: dict[str, object] | None = None,
        bstate_lock: threading.Lock | None = None,
        builds_lock: threading.Lock | None = None,
        mcache: list[object] | None = None,
        *,
        paths: RunPaths,
        apart: ApartPaths = NO_APART,
        build_command: Path | None = None,
    ) -> None:
        """A document; src/main are its build root and main file unless legacy (then the run paths' own).
        A supplied mcache is copied so its mutable memo and lock belong only to this document. apart is what its source
        list leaves out because another document owns it (apart_paths); only a LaTeX document is given any.
        build_command is the build command the instance owner set for a figure document (--doc-build), as the path
        relative to the manuscript tree it was given as - never resolved here: the build checks it again each time it
        runs it (limn.builds.figure.command_build). None: no command."""
        self.key: str = key
        self.name: str = name
        self.kind: DocKind = kind
        self.apart: ApartPaths = apart
        self.build_command: Path | None = build_command
        self._src: Path | None = src
        self._main: Path | None = main
        self.legacy: bool = legacy
        self.paths: RunPaths = paths
        self.root: bool = legacy if root is None else root
        self.lock: threading.Lock = lock or threading.Lock()
        self.bstate: dict[str, object] = bstate if bstate is not None else fresh_build_state()
        self.bstate_lock: threading.Lock = bstate_lock or threading.Lock()
        self.builds_lock: threading.Lock = builds_lock or threading.Lock()
        self.holds_lock: threading.Lock = threading.Lock()
        self.mcache: list[object] = list(mcache) if mcache is not None else [None, 0.0, 0.0]
        self.mcache_lock: threading.Lock = threading.Lock()
        self.mcache_epoch: int = 0
        # What limn.builds.source_mtime_store keeps beside the memo (it owns the rules; this is only where they live): when a
        # summary last asked for the manuscript mtime and when the manuscript watch last finished measuring it, both on
        # the clock that never goes back and both read and written under mcache_lock; and the lock one measurement of
        # this document holds while it walks the tree. Minus infinity is "never", whatever the clock reads at startup.
        # mcache_clock is the pair of clocks all of that is read against.
        self.mcache_clock: MemoClock = MemoClock()
        self.mcache_asked: float = float("-inf")
        self.mcache_watched: float = float("-inf")
        self.mcache_measuring: threading.Lock = threading.Lock()
        self.input_sets: InputSetCache = InputSetCache()
        self.freshness: FreshnessMemo = FreshnessMemo()
        self.drawn: DrawnMemo = DrawnMemo()
        self.good: GoodMemo = GoodMemo()
        # Set only at startup if this key's last publication belongs to another registration.
        # Keep the old folder for history, but show an empty one until pages.cur advances.
        self.withheld_pages: tuple[str, Path] | None = None
        registered = (paths.src, paths.main) if legacy else (src, main)
        self._registered: tuple[Path | None, Path | None] = (
            _resolved_once(registered[0]),
            _resolved_once(registered[1]),
        )
        manuscript = _resolved_once(paths.src)
        self._registered_manuscript: Path = paths.src if manuscript is None else manuscript

    def write_fences(self) -> tuple[threading.Lock, ...]:
        """The locks this document's state writers hold while they write, in the order they take them: one build at a
        time (lock), builds.json (builds_lock), and holds.json with the page retention decided under it (holds_lock).
        RuntimeResources.stop takes them before it lets the run's state folder go."""
        return (self.lock, self.builds_lock, self.holds_lock)

    @property
    def src(self) -> Path:
        """Build root - the scope copied into the build copy. For view-only, the folder holding the PDF; for a figure
        document, its folder - the base of the map's source paths (the root before '::', else the map's folder)."""
        if self.legacy:
            return self.paths.src
        assert self._src is not None, "a document started with --doc has its own src"
        return self._src

    @property
    def main(self) -> Path:
        """The main .tex for LaTeX, the PDF file for view-only, the element map for a figure document."""
        if self.legacy:
            return self.paths.main
        assert self._main is not None, "a document started with --doc has its own main"
        return self._main

    @property
    def registered_src(self) -> Path:
        """src as it was when the document was made (startup), symlinks resolved then and never again: the folder the
        revision services find the document's repository from."""
        assert self._registered[0] is not None, "a document started with --doc has its own src"
        return self._registered[0]

    @property
    def registered_main(self) -> Path:
        """main as it was when the document was made (startup), symlinks resolved then and never again: the file whose
        repository-relative path is the document's history (a Markdown or text document), or whose folder is
        (LaTeX)."""
        assert self._registered[1] is not None, "a document started with --doc has its own main"
        return self._registered[1]

    @property
    def registered_manuscript(self) -> Path:
        """The manuscript root (--manuscript, paths.src) as it was when the document was made (startup), symlinks
        resolved then and never again: what the revision services judge the document's dot-named parts against
        (limn.revisions.pathspec_service.dot_named_document)."""
        return self._registered_manuscript

    def registered_in(self, root: Path) -> bool:
        """Whether the document was made of places in root, a manuscript named without links: no link led one of them
        elsewhere at the moment it was looked at."""
        places = (self.src, self.main, self.registered_src, self.registered_main)
        return self.registered_manuscript == root and all(place.is_relative_to(root) for place in places)

    def strays(self) -> bool:
        """Whether the manuscript, or the document's folder or main file, leads elsewhere now than into the manuscript that
        was registered, which held them all at startup. Whoever can push to a repository can put a link in the place of a
        folder, and what it leads to would be read, built and shown as the manuscript. What git keeps of the repository
        (.git) is no manuscript either."""
        root = self.registered_manuscript
        try:
            if self.paths.src.resolve() != root:
                return True
            places = (self.src.resolve(), self.main.resolve())
        except (OSError, RuntimeError):  # a circle of links is a RuntimeError before Python 3.13
            return True
        return any(
            not place.is_relative_to(root) or ".git" in map(str.casefold, place.relative_to(root).parts)
            for place in places
        )

    @property
    def dir(self) -> Path:
        """Per-document state folder - page images, build history, built_at, etc."""
        return self.paths.state if self.root else self.paths.state / "docs" / self.key

    @property
    def build(self) -> Path:
        """The build copy of the manuscript."""
        return self.paths.build if self.legacy else self.dir / "build"

    @property
    def main_rel(self) -> Path:
        """The main file relative to src (just its name when it lies elsewhere)."""
        try:
            return self.main.relative_to(self.src)
        except ValueError:
            return Path(self.main.name)

    @property
    def out(self) -> Path:
        """The folder where latexmk runs and the PDF comes out. A --doc document runs in the folder holding
        its main .tex (the same as running latexmk there normally would - the build root before '::' is only
        the copy scope). A legacy single-document run builds in the copy root, where startup requires its main file."""
        return self.build if self.legacy else self.build / self.main_rel.parent

    @property
    def pdf_name(self) -> str:
        """Name of the PDF copy inside the page directory: the main file's stem + .pdf, and for a document with an
        element map the map's name without MAP_SUFFIX + .pdf (figures.limnmap.json -> figures.pdf)."""
        if self.has_element_map:
            return self.main.name.removesuffix(MAP_SUFFIX) + ".pdf"
        return self.main.stem + ".pdf"

    @property
    def builds_from_source(self) -> bool:
        """A local compiler builds it from its source tree: startup and POST /api/rebuild compile it, --git-pull rebuilds it,
        stale_build applies, and its fingerprint and src_mtime scan the tree. False: its pages come
        from a file Limn only reads."""
        return kind_builds_from_source(self.kind)

    @property
    def uses_typst(self) -> bool:
        """Built with the offline Typst compiler."""
        return self.kind == "typst"

    @property
    def numbers_paragraphs(self) -> bool:
        """A HWP or Word document: its line numbers are paragraph numbers, and only limn para edits the original
        (docs/adr/0090-office-documents.md)."""
        return self.kind in ("hwp", "word")

    @property
    def has_line_map(self) -> bool:
        """Its build writes where each line, or paragraph, is printed (limn.builds.typst_parse.Mark). A drag and a mark
        are answered from that map, so it needs no SyncTeX."""
        return self.uses_typst or self.numbers_paragraphs

    @property
    def runs_build_command(self) -> bool:
        """A figure document whose instance owner set a build command (--doc-build, docs/adr/0059-figure-document-builds.md):
        startup (with --no-build only when needed, limn.builds.run.command_due_at_startup), --git-pull once the command
        is due - HEAD is a commit it has not run for, it is another command, or a run was cut short (limn.builds.figure.
        command_due) - and POST /api/rebuild run that executable in
        the document folder before the import. A capability of the
        configuration, not of the kind: a figure document without a command imports what its repository wrote, as it
        always did."""
        return self.has_element_map and self.build_command is not None

    @property
    def rebuildable(self) -> bool:
        """POST /api/rebuild builds it and --git-pull rebuilds it when the checkout moves past it: a document built
        from source (builds_from_source) or a figure document with a build command (runs_build_command). Any other
        document is refused a rebuild (view_only_no_rebuild): its pages follow its files."""
        return self.builds_from_source or self.runs_build_command

    @property
    def watches_files(self) -> bool:
        """The watch thread brings in new pages when its files change - a view-only PDF's file, a figure document's
        map and the PDF the map names - and startup does so when they changed since the last time (--no-build or
        not)."""
        return self.kind in ("pdf", "figure")

    @property
    def takes_line_pins(self) -> bool:
        """Its pins are file/lo/hi line ranges with anchor re-sync, and a request that names only a file can route to
        it (doc_for_file): a LaTeX document, a figure document - its pins are lines of the code that drew it - and a
        Markdown or text document, whose pins are lines of its own source (docs/handbook/domain.md §여러 문서)."""
        return self.kind in ("tex", "typst", "hwp", "word", "figure", "markdown", "text")

    @property
    def shows_revisions(self) -> bool:
        """The changes view is available: the Git history of its files - a LaTeX document's manuscript files, compared
        as a latexdiff PDF; a figure document's map, PDF and drawing files, compared by laying the previous build's
        pages over the current ones; a Markdown or text document's own file, compared as its source diff alone; a HWP or
        Word document's own file, compared paragraph by paragraph (docs/handbook/viewer.md §변경 보기)."""
        return self.kind in ("tex", "figure", "markdown", "text", "hwp", "word")

    @property
    def view_only(self) -> bool:
        """Its pins are page regions only - the API's view_only. Exactly the absence of line pins."""
        return not self.takes_line_pins

    @property
    def has_element_map(self) -> bool:
        """Its pages come with a producer-written element map (limn.builds.figure_map) - a figure document: the watch imports the
        map with the PDF it names instead of rendering one file, and every page directory keeps the map it was
        imported with."""
        return self.kind == "figure"

    @property
    def renders_in_browser(self) -> bool:
        """The viewer draws it from its source, not from page images: a Markdown document (ADR-0025 D1) and a text
        document (ADR-0029 D1). It has no PDF and no page images to build or watch, so startup builds nothing for it
        (limn.builds.run.needs_build)."""
        return self.kind in ("markdown", "text")

    @property
    def takes_suggestions(self) -> bool:
        """A suggested edit of its lines fits its line pins (docs/adr/0020-suggested-edit-pins.md, ADR-0025 D8): a
        LaTeX or Typst manuscript, a Markdown document and a text document, whose lines are prose or code a person writes and
        edits by hand (ADR-0029 D4). A view-only PDF has no lines and a figure document's lines are the code that drew
        it - a figure repository re-renders from them. The suggestion gate reads it
        (limn.pins.editing.rules.check_suggestion, through SuggestFacts on an edit)."""
        return self.kind in ("tex", "typst", "hwp", "word", "markdown", "text")

    def rel_path(self) -> str:
        """The main file's path relative to --manuscript, for display: a document's `path` in GET /api/docs and
        GET /api/meta, its line in the pins.md header, the startup line, and the `pdf` a pick answers for a view-only
        PDF (and for a figure document whose map names its main file). The main file's own path when it does not lie
        under the manuscript.

        Answered from the paths resolved when the document was made (registered_main, registered_manuscript), so the
        file system is asked nothing: the light poll reports this for every document every few seconds, and resolving
        two paths per document was most of what was left of a poll's file-system calls. A main file or a folder above
        it replaced by a link to another place after startup therefore keeps showing the path it had at startup until
        the server restarts - the same rule by which the revision services name the document's files. It is a display
        value only: which file may be read is decided where it is read (limn.platform.files)."""
        try:
            return str(self.registered_main.relative_to(self.registered_manuscript))
        except ValueError:
            return str(self.main)


@dataclass(frozen=True)
class DocNotFound:
    """No document of this instance has the key a request named. known lists the keys it serves, in order (the
    404 body's `docs`)."""

    key: str
    known: tuple[str, ...]


# ---------------------------------------------------------------- Which document: lookups over the instance's list
#
# The list of documents is the composition root's (server.DOCS; the first is the default). Each lookup takes it as an
# argument, so nothing here holds "the documents" or "the current document".


def doc_by_key(docs: Sequence[Doc], key: object) -> Doc | None:
    """The document of docs whose key is `key`, or None."""
    return next((d for d in docs if d.key == key), None)


def pin_doc_key(r: Mapping[str, object], docs: Sequence[Doc]) -> str:
    """The document key pin record r belongs to. A legacy record without a doc field (or with an empty or non-string
    one) is read as the first document's - never migrated by a write."""
    k = r.get("doc")
    return k if isinstance(k, str) and k else docs[0].key


# The suffixes of a LaTeX document's own source files (compared case-insensitively). doc_for_file sends such a file to
# a document built from source when two line-pin documents contain it at the same folder depth; any other file
# (a drawing script, a data file) goes to the figure document.
LATEX_SOURCE_SUFFIXES: frozenset[str] = frozenset({".tex", ".bib", ".sty", ".cls", ".bst"})


# What doc_for_file is told about a document's build: the files, as POSIX paths below the document's build root
# ('1st/intro.tex'), that the build it has on screen read. The build owner answers it; the composition root injects it.
BuildReads: TypeAlias = Callable[["Doc"], frozenset[str]]


def no_reads(_doc: Doc) -> frozenset[str]:
    """The BuildReads of a caller that knows no build: no document's build read any file."""
    return frozenset()


def doc_for_file(docs: Sequence[Doc], root: Path, path: object, reads: BuildReads = no_reads) -> Doc:
    """Which document of docs that takes line pins (LaTeX, figure, Markdown or text) a request that only gave a file
    (agent curl) belongs to: the one whose folder most deeply contains it (a relative path is taken under the manuscript
    root), or the first document if none does or the path cannot be resolved. Of documents equally deep, a file with a
    LaTeX source suffix (LATEX_SOURCE_SUFFIXES, any case) goes to the one built from source, any other file to the one
    with an element map. Documents built from source that are still level (LaTeX documents on one folder) are told apart
    by whose file it is (_owner_among): the one whose main file it is, else the first whose build on screen read it
    (`reads`), else the first listed. Any other tie goes to the first listed. View-only documents never match. A
    document the browser draws (renders_in_browser) is one file: it holds its own main file - first listed, before any
    folder match - and nothing else, so a file beside or below it goes on to the folder rule.

    `reads` is asked only when two or more documents built from source are level and the file is the main file of
    none of them; it is given each of those documents at most once."""
    try:
        p = Path(str(path)) if os.path.isabs(str(path)) else root / str(path)
        p = p.resolve()
    except (OSError, RuntimeError, ValueError):
        return docs[0]
    latex_file = p.suffix.lower() in LATEX_SOURCE_SUFFIXES
    level: list[Doc] = []
    rank = (-1, False)
    for d in docs:
        if not d.takes_line_pins:
            continue
        if d.renders_in_browser:
            try:
                if p == d.main.resolve():
                    return d
            except (OSError, RuntimeError):
                pass
            continue
        try:
            p.relative_to(d.src.resolve())
        except (ValueError, OSError, RuntimeError):
            continue
        preferred = d.builds_from_source and not d.has_line_map if latex_file else d.has_element_map
        if p.suffix.lower() == ".typ":
            preferred = d.uses_typst
        elif p.suffix.lower() in PARAGRAPH_KINDS:
            preferred = d.numbers_paragraphs
        cand = (len(d.src.resolve().parts), preferred)
        if cand > rank:
            level, rank = [d], cand
        elif cand == rank:
            level.append(d)
    if not level:
        return docs[0]
    # For source files the matching compiler wins at equal depth. Break ties by actual build inputs.
    return _owner_among(level, p, reads) if len(level) > 1 and level[0].builds_from_source else level[0]


def _owner_among(level: Sequence[Doc], p: Path, reads: BuildReads) -> Doc:
    """Which of `level` - two or more documents built from source whose build roots hold the resolved file p equally
    deep, in list order - the file belongs to: the first whose main file it is, whether or not that document was ever
    built; else the first whose build on screen read it (`reads`, paths below the document's build root); else the
    first. A document whose paths cannot be resolved neither has p as its main file nor read it."""
    for d in level:
        try:
            if p == d.main.resolve():
                return d
        except (OSError, RuntimeError):
            continue
    for d in level:
        try:
            rel = p.relative_to(d.src.resolve()).as_posix()
        except (ValueError, OSError, RuntimeError):
            continue
        if rel in reads(d):
            return d
    return level[0]


def request_doc(
    docs: Sequence[Doc], root: Path, key: str | None, file_hint: object | None = None, reads: BuildReads = no_reads
) -> Doc | DocNotFound:
    """The document of docs that key names (limn.web.parse.parse_doc_key checked it). With no key, the document holding
    file_hint when several are served (agent curl names only a file; doc_for_file, which reads `reads` to tell LaTeX
    documents on one folder apart), else the first. An unknown key is DocNotFound with the keys served (answered 404) -
    silently falling back to the first document would attach the pin to the wrong document."""
    if not key:
        if file_hint and len(docs) > 1:
            return doc_for_file(docs, root, file_hint, reads)
        return docs[0]
    D = doc_by_key(docs, key)
    if D is None:
        return DocNotFound(key, tuple(d.key for d in docs))
    return D


# ---------------------------------------------------------------- Source-text access


def to_source(D: Doc, path: str) -> Path:
    """Maps a path in document D's build copy (as SyncTeX reports it) back to the original checkout path.

    If the state directory was moved or cloned, SyncTeX points at the old build path: then the longest tail of the
    path that is a real file inside the manuscript tree wins (never reads outside the tree). A path that matches
    nothing comes back unchanged."""
    p = Path(path)
    for base in (D.build, D.build.resolve()):
        try:
            return D.src / p.relative_to(base)
        except ValueError:
            pass
    try:
        return D.src / p.resolve().relative_to(D.build.resolve())
    except (ValueError, OSError):
        pass
    parts = p.parts
    for k in range(1, len(parts)):
        cand = D.src.joinpath(*parts[k:])
        if cand.is_file():
            return cand
    return p


def document_authority_target(doc: Doc) -> AuthorityScope:
    """Snapshot the selected document's identity and filesystem destinations.

    A mutable document cannot redirect an issued request by replacing paths while
    retaining the same object or key. Build status and locks are not destinations.
    """
    return AuthorityScope(
        doc,
        (
            doc.key,
            doc.kind,
            str(doc.src.resolve()),
            str(doc.main.resolve()),
            str(doc.dir.resolve()),
            str(doc.build.resolve()),
        ),
    )
