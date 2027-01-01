"""Shared pin file location, anchor re-sync, overlap and build estimation (docs/handbook/domain.md).

The PDF drag's SyncTeX/text resolution lives in pins/location. This module locates stored pin files under
the current manuscript tree, resynchronizes their anchors, and computes overlaps and build estimates for pin views.
The document, tree, state folder and stored pins arrive as arguments; this module does not read server globals.
"""

import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import NamedTuple, Protocol, TypeAlias, final

from limn.pins.location import overlaps
from limn.pins.location.anchor_resync import lose_file, resync, settle
from limn.pins.location.copies_store import SyncedCopies
from limn.pins.location.estimation import EstContext
from limn.pins.location.followed_lines import follow_by_diff
from limn.pins.location.line_anchors import pin_rel_path
from limn.pins.location.line_diff import EarlierCount, NormedLines, Previous, line_diff
from limn.pins.location.moved_rules import MovedText, written
from limn.pins.location.overlaps import PinOverlap, RangeOverlap
from limn.pins.location.source import TokenCache
from limn.pins.location.tex_words import TokenWeights
from limn.pins.model import DonePin, LineSpan, OpenPin, Pin, PinCore, Record, Region, ReviewPin, is_list, is_object
from limn.pins.needs import BuildAnswers
from limn.pins.pages import keep_pages
from limn.platform.files import (
    PATH_MAX_CHARS,
    BadPath,
    ManuscriptFile,
    NotAFile,
    OutsideTree,
    TreeBounds,
    file_within,
    in_state_folder,
    listed_path,
    part_within,
    resolve_below,
    tree_bounds,
)
from limn.runtime.documents import Doc

# One stored pin as the store reads it: a JSON object (limn.pins.store.Row).
Row: TypeAlias = dict[str, object]

# Folders through which stored pin records were written, each with the folder it is in the coordinates the run
# registered (recorded_folders): learned once at startup, read-only for the run.
RecordedFolders: TypeAlias = Mapping[Path, Path]
NO_RECORDED_FOLDERS: RecordedFolders = MappingProxyType({})

# The most distinct folders recorded_folders resolves at startup. A manuscript's records name a few folders; the
# bound keeps a pins file with thousands of made-up folders from holding startup on the file system.
RECORDED_FOLDERS_MAX = 512

# ---------------------------------------------------------------- Lines counted in an earlier version of a file


def followed_from(counted: Sequence[str], now: Sequence[str]) -> Callable[[LineSpan], LineSpan | None]:
    """How a range counted in counted, the lines a file had in one version, goes to now, the lines it has: by the line
    diff a stored pin is followed by (limn.pins.location.followed_lines.follow_by_diff), counted once for all ranges asked.

    The diff pairs lines one by one, so an edit beside the range can cost it a blank edge or give it a neighbour's
    copy of one. An answer that does not read as the range did is therefore held against the file: when the range's
    lines still stand whole, they are the answer if they stood once before and stand once now, and there is no answer
    if a copy of them could be meant. When they stand whole nowhere, the edit was inside the range and the diff's
    answer is the range as edited."""
    diff = line_diff(counted, now)

    def follow(span: LineSpan) -> LineSpan | None:
        """The lines of now that hold span's text, or None when the diff cannot vouch for any."""
        found = follow_by_diff(counted, now, span.lo, span.hi, diff)
        if found is None:
            return None
        text = list(counted[span.lo - 1 : span.hi])
        if list(now[found[0] - 1 : found[1]]) != text:
            standing = _places_of(text, now)
            if len(standing) > 1 or (standing and len(_places_of(text, counted)) > 1):
                return None
            if standing:
                found = (standing[0], standing[0] + len(text) - 1)
        return LineSpan(span.file, *found)

    return follow


def _places_of(text: Sequence[str], lines: Sequence[str]) -> list[int]:
    """The 1-based lines of the first two places in lines where text, at least one line, stands whole: two are enough
    to know that a copy could be meant. Read as one string each, so a long range of like lines costs one search and
    not a comparison at every place; a line holds no LF."""
    held, wanted = ("\n" + "\n".join(part) + "\n" for part in (lines, text))
    first = held.find(wanted)
    second = held.find(wanted, first + 1) if first >= 0 else -1
    return [held.count("\n", 0, at) + 1 for at in (first, second) if at >= 0]


# ---------------------------------------------------------------- Where a pin's file is now (ADR-0006)


class PinLocation(NamedTuple):
    """Where a line pin's file is on this machine now (pin_location, docs/adr/0006-relative-pin-paths.md)."""

    rel: str  # POSIX path relative to the manuscript root (--manuscript)
    source: ManuscriptFile

    @property
    def path(self) -> Path:
        """Expose the checked name for API projection; content reads use source."""
        return self.source.path


# Where a stored pin's file is now, as the composition root binds it to one computation's Locations and the pin's
# document (limn.pins.runtime.PinPlaces.pin_file).
Locator: TypeAlias = Callable[[Pin], PinLocation | None]


class LostFile(NamedTuple):
    """What the upkeep found out about the file of a pin that no Locator finds (limn.pins.runtime.PinPlaces.lost_file)."""

    was: Path  # where the file would be
    now: PinLocation | None  # the file it became for certain, None when nothing tells


LostFiles: TypeAlias = Callable[[Pin], LostFile | None]


class TextElsewhere(NamedTuple):
    """Another file of the document that holds the text of a pin now, as the upkeep found it (PinPlaces.elsewhere).
    left_behind: the document is that file alone, and the pin's own is no part of it."""

    location: PinLocation
    text: MovedText
    left_behind: bool


Elsewhere: TypeAlias = Callable[[Pin], TextElsewhere | None]


class BuildRoot(Protocol):
    """A document as doc_scope reads it: only its build root. limn.runtime.documents.Doc is one, and so is the revision
    services' document (limn.revisions.pathspec_service.RevisionDoc), whose recorded paths the composition root locates
    too."""

    @property
    def src(self) -> Path:
        """The build root - the folder a build copies."""
        ...


def doc_scope(D: BuildRoot | None, root: Path) -> str:
    """Document D's build root relative to the manuscript root, in POSIX form ('' for the root itself): where a moved
    record's tail is searched (issue #24), so a same-named file of another document is never picked. A LaTeX
    document's pins come from its own build, which copies only that folder, so nothing of D lies outside it. '' when
    D is None (a record whose document is no longer configured - the whole root, as in 0.3.2) or D.src is not under
    root."""
    if D is None:
        return ""
    try:
        return _scope_below(D, root.resolve())
    except (ValueError, OSError, RuntimeError):
        return ""


def _scope_below(D: BuildRoot, base: Path) -> str:
    """doc_scope for a document that is configured, against a manuscript root already resolved (base): D's build root
    relative to base in POSIX form, '' for base itself or when D.src does not resolve to a path under base."""
    try:
        rel = D.src.resolve().relative_to(base).as_posix()
    except (ValueError, OSError, RuntimeError):
        return ""
    return "" if rel == "." else rel


def _rel_key(file_rel: object) -> str | None:
    """A stored file_rel as Locations keys a judgment by it: the string itself, None for anything else. The rule
    (pin_rel_path) reads a file_rel only when it is a string, so every other value judges alike and shares a key -
    and a hand-edited record's list or object, which cannot be a dictionary key, never reaches one.

    The second case is `object()` and not `_`: an irrefutable case needs assert_never (tools/check_fitness.py)."""
    match file_rel:
        case str() as rel:
            return rel
        case object():
            return None


@final
class Locations:
    """Where stored paths are under one manuscript tree, each judged once: locate_file for one computation.

    A listing, a rendering of pins.md or a re-sync asks where the file of every pin is, and most pins of a
    manuscript name the same few files. Judging a path resolves symlinks (the path, the root, the state folder)
    and stats the file, so asking per pin costs file-system work in proportion to the pins. One Locations value
    resolves the tree's two folders once (limn.platform.files.tree_bounds) and remembers each judgment by what the
    rule reads: the stored `file`, the stored `file_rel`, and the build root of the pin's document, which scopes
    the tail guess. The answer for a path is locate_file's, for every path.

    The value is for one computation and is never kept past it: nothing here notices a file, a link or a folder
    that changes afterwards, so a value shared by two requests would place a pin by what the first one saw. The
    composition root makes a fresh one per listing, per rendering and per re-sync
    (limn.pins.runtime.PinCommands.places). What is remembered is where a file is, never permission to read it:
    PinLocation.source reads through limn.platform.files.ManuscriptFile, which opens no-follow descriptors and
    judges the path against the tree again at each read, so a link put in a file's place after the judgment is
    refused there.
    """

    def __init__(self, root: Path, state: Path, registered: Path | None = None) -> None:
        """Bind the manuscript root and the state folder as the run names them. Nothing is resolved or read until
        the first path is asked about. With registered, where the root was at startup, a root that leads elsewhere by
        then holds no file: in a home another paper may be there."""
        self.root: Path = root
        self._registered: Path | None = registered
        self.state: Path = state
        self._bounds: TreeBounds | None = None
        self._bounded: bool = False
        self._found: dict[tuple[str, str | None, Path | None], PinLocation | None] = {}
        self._scopes: dict[Path, str] = {}

    def _tree(self) -> TreeBounds | None:
        """The tree's bounds, taken at the first judgment and kept for this value's life; None when the root or the
        state folder cannot be resolved or the root is not where it was registered, and then nothing is located."""
        if not self._bounded:
            bounds = tree_bounds(self.root, self.state)
            astray = bounds is not None and self._registered not in (None, bounds.base)
            self._bounds = None if astray else bounds
            self._bounded = True
        return self._bounds

    def _scope(self, doc: BuildRoot | None, bounds: TreeBounds) -> str:
        """doc_scope of doc against the resolved root, resolved once per build root for this value's life."""
        if doc is None:
            return ""
        src = doc.src
        if src not in self._scopes:
            self._scopes[src] = _scope_below(doc, bounds.base)
        return self._scopes[src]

    def file(self, file: object, file_rel: object, doc: BuildRoot | None) -> PinLocation | None:
        """Where a stored absolute path is under the manuscript root on this machine now (locate_file's answer and
        rule), judged at the first ask for this file, file_rel and document folder and answered from memory after."""
        if not isinstance(file, str) or not file:
            return None
        key = (file, _rel_key(file_rel), None if doc is None else doc.src)
        if key not in self._found:
            self._found[key] = self._judge(file, file_rel, doc)
        return self._found[key]

    def _judge(self, file: str, file_rel: object, doc: BuildRoot | None) -> PinLocation | None:
        """locate_file's rule for one non-empty stored path, against this value's bounds. Reads file metadata only."""
        bounds = self._tree()
        if bounds is None:
            return None
        rel = self._rel(file, file_rel, doc, bounds)
        if rel is None:
            return None
        match file_within(str(bounds.root / rel), bounds):
            case ManuscriptFile() as source:
                return PinLocation(rel, source)
            case BadPath() | OutsideTree() | NotAFile():
                return None

    def _rel(self, file: str, file_rel: object, doc: BuildRoot | None, bounds: TreeBounds) -> str | None:
        """Where the one rule of ADR-0006 puts a stored path below the root of bounds, whether a file is there or not
        (pin_rel_path), or None. Reads file metadata only."""
        root = bounds.root
        try:
            under: str | None = resolve_below(Path(file), bounds.base).relative_to(bounds.base).as_posix()
        except (ValueError, OSError, RuntimeError):
            under = None
        scope = self._scope(doc, bounds) if under is None else ""  # only a moved record needs its document folder

        def listed(rel: str) -> Path:
            """rel under the names the tree's folders list, so that every pin of a file names it alike."""
            return listed_path(bounds.base, Path(rel))

        rel = pin_rel_path(
            file,
            file_rel,
            under,
            lambda t: (root / listed(t)).is_file() and part_within(root / t, bounds) is not None,
            scope,
        )
        return None if rel is None else listed(rel).as_posix()

    def missing(self, pin: Pin, doc: BuildRoot | None) -> Path | None:
        """Where a stored line pin's file would be under the manuscript root when nothing is there: the path the rule of
        file() puts it at, inside the tree. None for a pin whose file is there, one the rule cannot place or places
        outside the tree - it was never this manuscript's - and one without lines."""
        bounds = self._tree()
        match pin.core.place:
            case LineSpan(file=file) if bounds is not None and file and self.pin(pin, doc) is None:
                rel = self._rel(file, pin.core.file_rel, doc, bounds)
                path = None if rel is None else bounds.root / rel
                return path if path is not None and part_within(path, bounds) and not path.exists() else None
            case LineSpan() | Region() | None:
                return None

    def record(self, r: Record, doc: BuildRoot | None) -> PinLocation | None:
        """pin_location's answer for r - a record, or the location fields of one (file, file_rel) - from memory."""
        return self.file(r.get("file"), r.get("file_rel"), doc)

    def pin(self, pin: Pin, doc: BuildRoot | None) -> PinLocation | None:
        """Where a stored line pin's file is under the manuscript root on this machine now, from memory: its
        LineSpan's file and its file_rel by the rule of file(), as record() reads them off a record. None for a pin
        placed on a region (it has no file) or on nothing, or a file the rule cannot place inside the tree."""
        match pin.core.place:
            case LineSpan(file=file):
                return self.file(file, pin.core.file_rel, doc)
            case Region() | None:
                return None


def locate_file(file: object, file_rel: object, root: Path, state: Path, doc: BuildRoot | None) -> PinLocation | None:
    """Where a stored absolute path is under the manuscript root on this machine now, by the one rule of ADR-0006
    (pin_rel_path) - a pin's own `file` (with its file_rel) or a path in its `changes` (none), the tail guess searched
    in the folder of doc (doc_scope). None for a missing path or one the rule cannot place inside root.

    Only file metadata is read (resolve, is_file) - under root, apart from resolving the stored path itself as 0.3.0's
    in_tree() did - and never file contents: a line read from outside the tree would leak into the anchor and out
    through GET /api/pins. The result is checked once more after resolving symlinks against the tree rule
    (limn.platform.files.tree_part), so a link inside the tree cannot lead outside, and a path under a dot-named part (.git,
    .env) or in the state folder `state` is never located - a pin recorded there before that rule is outside the tree
    (a tail through such a link or part is skipped for the next one).

    This is one judgment made now. A caller with many pins asks one Locations value instead, which gives this
    answer for every path and judges each path once."""
    return Locations(root, state).file(file, file_rel, doc)


def recorded_root(file: object, file_rel: object) -> Path | None:
    """The manuscript root a pin record was written under, as the record itself says: its absolute `file` with its
    file_rel taken off the end - when file_rel is a non-empty relative path without '..' parts that `file` ends with
    and is shorter than, the check of rule 2 of ADR-0006 (limn.pins.location.line_anchors.pin_rel_path) - else None (a
    record written before 0.3.2 has no file_rel, and 0.3.1 relocating a pin left a stale one). Lexical ('..' parts of
    `file` folded): asks the filesystem nothing. Pure."""
    if not isinstance(file, str) or not isinstance(file_rel, str) or "\x00" in file or not os.path.isabs(file):
        return None
    if file_rel.startswith("/"):
        return None
    parts, rel = Path(os.path.normpath(file)).parts, Path(file_rel).parts
    n = len(rel)
    if not n or ".." in rel or len(parts) <= n + 1 or parts[-n:] != rel:
        return None
    return Path(*parts[:-n])


def recorded_place(
    file: object, record: Record, root: Path, state: Path, folders: RecordedFolders = NO_RECORDED_FOLDERS
) -> Path | None:
    """Where a path pin record `record` stores - its own `file`, or a path in its `changes` - is in the coordinates the
    run registered, for the changes view: root is the manuscript root as startup resolved it (limn.server). The first
    rule that places the path wins.

    - A path lexically below root ('..' parts folded) is root / that part (rule 1 of ADR-0006).
    - Any other path - a record from a moved or cloned checkout - is placed by the record's own file_rel: its part
      below the root the record was written under (recorded_root) is that part below root. So the pin's file is
      root / file_rel, and a recorded change goes with it.
    - A path whose folder is in folders - one the record was written through, under another path to this manuscript,
      that startup translated once (recorded_folders) - is that folder's registered counterpart / its file name.
    - None for a path no rule places (a record without a usable file_rel whose folder startup did not translate, a
      change outside its record's root), for one with a dot-named part below root and for one in the state folder
      `state` (the tree rule, limn.platform.files.tree_part, judged on the path's own parts).

    The manuscript tree is asked nothing about the file (only `state` is resolved, and a path below a state folder in
    the tree is told by whether that folder stands on its way): the changes view's pin scope reads its files from Git (limn.revisions.commit_scope.revision_pin_scope), never from this path, so a folder replaced by a symlink
    after startup moves neither the pin nor its recorded ranges to another file, and a path is placed even when its
    file is gone, as the commit the pin was closed on still names it. folders is the startup's answer, never asked
    again. The tail guesses of locate_file, which read the tree as it is now, place a pin everywhere else (its
    listing, pins.md)."""
    stored = _stored(file)
    if stored is None:
        return None
    rel = _recorded_rel(stored, record, root)
    if rel is None and stored.name:
        known = folders.get(stored.parent)
        rel = None if known is None else _below(known / stored.name, root)
    if rel is None or not rel.parts or any(part.startswith(".") for part in rel.parts):
        return None
    placed = root / rel
    return None if _in_state(placed, root, state) else placed


def recorded_folders(records: Iterable[Record], root: Path, state: Path) -> RecordedFolders:
    """The folders the stored records were written through that lead into the manuscript under another path, each
    with its folder in the coordinates the run registered - the third rule of recorded_place, learned once at startup
    (limn.pins.application binds it) and immutable for the run.

    A record can name this manuscript by another path: its `file` or its `changes` written through a link to the
    folder, or by the old place of a checkout moved away with a link left there. Rules 1 and 2 of recorded_place cannot
    place such a path when the record has no file_rel (before 0.3.2) or its `changes` went through another path than
    its `file`. For each stored path they cannot place (a record's `file`, each `changes[].file`; absolute, at most
    PATH_MAX_CHARS characters), its folder is resolved once (os.path.realpath; an error skips it), at most
    RECORDED_FOLDERS_MAX distinct folders in all. A folder is kept only when it resolves lexically below root (resolved
    at startup), under no dot-named part below root and not in the state folder `state` - the checks recorded_place
    applies to a placed path, which it applies again to the path the folder places. The file name itself is not
    resolved: the commit the pin was closed on names the file, which may be gone.

    Resolving happens here and only here: a link swapped, made or removed after startup changes no placement until the
    next start, which learns its folders afresh from the records stored then. A record the server writes after
    startup is in the registered coordinates already (a pin's file by stamp_location, a close's changes by
    limn.pins.lifecycle.input.parse_close_changes) and needs no folder."""
    known: dict[Path, Path] = {}
    seen: set[Path] = set()
    for record in records:
        for stored in map(_stored, _stored_files(record)):
            if stored is None or not stored.name or _recorded_rel(stored, record, root) is not None:
                continue
            folder = stored.parent
            if folder in seen:
                continue
            if len(seen) >= RECORDED_FOLDERS_MAX:
                return MappingProxyType(known)
            seen.add(folder)
            try:
                real = Path(os.path.realpath(folder))
            except (OSError, ValueError, RuntimeError):
                continue
            rel = _below(real, root)
            if rel is None or any(part.startswith(".") for part in rel.parts) or _in_state(real, root, state):
                continue
            known[folder] = real
    return MappingProxyType(known)


def _stored_files(record: Record) -> list[object]:
    """The paths record stores: its `file` and each `changes[].file`, unchecked. Pure."""
    changes = record.get("changes")
    if not is_list(changes):
        return [record.get("file")]
    return [record.get("file"), *(change.get("file") for change in changes if is_object(change))]


def _stored(file: object) -> Path | None:
    """A stored path as recorded_place reads it: absolute, '..' parts folded, without NUL and at most PATH_MAX_CHARS
    characters, else None. Pure."""
    if not isinstance(file, str) or not file or len(file) > PATH_MAX_CHARS or "\x00" in file:
        return None
    return Path(os.path.normpath(file)) if os.path.isabs(file) else None


def _recorded_rel(stored: Path, record: Record, root: Path) -> Path | None:
    """stored's part below root by rules 1 and 2 of recorded_place - lexically below root, else below the root the
    record says it was written under (recorded_root) - or None. Pure."""
    rel = _below(stored, root)
    if rel is not None:
        return rel
    base = recorded_root(record.get("file"), record.get("file_rel"))
    return None if base is None else _below(stored, base)


def _in_state(path: Path, root: Path, state: Path) -> bool:
    """Does path, below root, lie in the state folder `state` held inside root (the tree rule's state part, state
    resolved)? True when state cannot be resolved or placed, so that nothing is placed then."""
    try:
        return in_state_folder(root, state.resolve())(path)
    except (OSError, RuntimeError):
        return True


def _below(path: Path, folder: Path) -> Path | None:
    """path relative to folder when it lies lexically below it, else None. Pure."""
    try:
        return path.relative_to(folder)
    except ValueError:
        return None


def pin_location(r: Record, root: Path, state: Path, doc: Doc | None) -> PinLocation | None:
    """Where the file of r - a record, or the location fields of one (file, file_rel) - is under the manuscript root
    on this machine now (locate_file, the tail guess limited to the folder of doc - the pin's own document, None when
    it is no longer configured), or None: no file (a view-only PDF pin), or a file the rule cannot place inside the
    tree (root minus the state folder `state`). A stored pin is located by Locations.pin."""
    return locate_file(r.get("file"), r.get("file_rel"), root, state, doc)


def stamp_location(r: Row, root: Path, state: Path, doc: Doc | None) -> PinLocation | None:
    """Records where line pin r's file is now (ADR-0006 §1): `file` becomes the current absolute path and `file_rel` the
    path relative to root. Only for a write to this very pin (create, edit, restore) - other writes keep the stored
    record, so there is no write migration. A pin that cannot be located, or a view-only PDF pin, is left as it is.
    Mutates r and returns its location (or None)."""
    loc = pin_location(r, root, state, doc)
    if loc is not None:
        r["file"], r["file_rel"] = str(loc.path), loc.rel
    return loc


def located_file(pin: Pin, locate: Locator) -> str:
    """The file an open line pin is counted in for overlaps: where locate places it now, else its stored `file` - so
    pins made before and after a move of the checkout are one file."""
    loc = locate(pin)
    if loc is not None:
        return str(loc.path)
    span = pin.core.place
    return str(span.file if isinstance(span, LineSpan) else None)


# ---------------------------------------------------------------- Overlap - a computed field, never stored
#
# The rule is limn.pins.location.overlaps's (overlaps_by_id, selection_rel, overlaps_for_range); here each pin is counted in
# the file locate finds for it now (located_file), so a moved checkout's old and new pins overlap as one file.


def overlaps_by_id(pins: Sequence[Pin], locate: Locator) -> dict[int, list[PinOverlap]]:
    """The relationship of every pair of open line pins on the same file, as locate places each pin's file now
    (limn.pins.location.overlaps.overlaps_by_id): {id: [{"id", "rel"}, ...]} with an entry for every open pin. Never stored."""
    return overlaps.overlaps_by_id(pins, lambda pin: located_file(pin, locate))


def overlaps_for_range(file: str, lo: int, hi: int, pins: Sequence[Pin], locate: Locator) -> list[RangeOverlap]:
    """The overlap relationships between a not-yet-saved range lo..hi of file and the open line pins that locate
    places in that file now (limn.pins.location.overlaps.overlaps_for_range): [{"id", "lo", "hi", "rel"}] in the pins' order.
    Nothing is saved."""
    return overlaps.overlaps_for_range(file, lo, hi, pins, lambda pin: located_file(pin, locate))


# ---------------------------------------------------------------- Anchors and re-syncing


def _weigher(lines: Sequence[str], path: str) -> Callable[[str], TokenWeights]:
    """A quote's word weights in lines, the file at path as one sync_all call read it (TokenCache.weights): the
    file's word counts are counted at the first quote weighed and kept for the call."""
    tokens, key = TokenCache(), (path, 0, 0)
    return lambda quote: tokens.weights(quote, lines, key)


def sync_all(
    pins: list[Pin],
    locate: Locator,
    has_pages: Callable[[Record], bool] = lambda record: True,
    copies: SyncedCopies | None = None,
    lost: LostFiles = lambda pin: None,
    elsewhere: Elsewhere = lambda pin: None,
) -> bool:
    """If the manuscript has another time than a pin, re-match its line numbers (limn.pins.location.anchor_resync.resync).
    A re-matched pin replaces its old state in pins - written like any pin, so without the page fields of a line pin
    whose document has none (has_pages, limn.pins.pages.keep_pages); returns whether any pin changed. The pin store
    calls this under its lock before every transaction (limn.pins.store.PinStore.sync).

    Open line pins only (a view-only PDF's pin has no lines). The pin's file is the one locate finds (ADR-0006: a moved
    checkout is followed; outside the tree is never read); a pin whose file cannot be located or is not a file now is
    left alone, unless lost says what became of the file (ADR-0096): the pin goes on to the file it became when its text
    is there, and is marked lost where it was when it is not, or when no file is certain. A pin that would be lost, or is,
    goes where elsewhere says its text is in another file (ADR-0154), once that file as read now has it there. Each file
    is read once per call. A located file read failure raises ManuscriptReadError; the store must discard this batch rather than persist
    anchors inferred from empty text.

    copies is the run's (ADR-0064 D1): each pin gets the version of its file it was synced at, if kept, to follow
    its lines by a line diff, counted once per version (Previous); once every pin is re-matched each file read is kept as its version at its mtime -
    after every read succeeded, so a failed call keeps nothing. A pin lost in this call leaves the version it stood on there, and
    a lost pin is given that version to come back by when its text does (SyncedCopies.leave). A quote is weighed by the words of the file read
    now, counted once per file per call (TokenCache keyed by the path alone: the run's shared cache is keyed by a
    stat taken apart from this read, which could describe a newer file). A pin that a release through 0.6.0 numbered
    past a form feed or U+2028 gets today's numbers (EarlierCount), also when its file has not changed since."""
    changed = False
    cache: dict[Path, tuple[list[str], NormedLines, float, Callable[[str], TokenWeights], EarlierCount]] = {}
    kept: dict[tuple[Path, Path, float], Previous | None] = {}  # each file version a pin was synced at, diffed once
    stood_on: dict[tuple[Path, float], Previous] = {}  # each file version lost pins stood on last, the same way
    lost_from: dict[tuple[Path, float], tuple[Previous, set[int]]] = {}  # the versions pins are lost from in this call

    def read(at: PinLocation) -> tuple[list[str], NormedLines, float, Callable[[str], TokenWeights], EarlierCount]:
        """The file at a location, read once."""
        if at.path not in cache:
            ls, mtime = at.source.snapshot_checked()
            cache[at.path] = (ls, NormedLines(ls), mtime, _weigher(ls, str(at.path)), EarlierCount(ls))
        return cache[at.path]

    def settled(pin: OpenPin, span: LineSpan, *, unasked: bool = False) -> OpenPin | None:
        """pin where its text is in another file, None when that is not known or not so any more. unasked: only when the
        document has left the pin's file behind."""
        there = elsewhere(pin)
        if there is None or (unasked and not there.left_behind):
            return None
        lines, _, mtime, _, _ = read(there.location)
        lo, hi = there.text.lo, there.text.hi
        if written(lines[lo - 1 : hi]) != there.text.text:
            return None
        return settle(pin, span, str(there.location.path), there.location.rel, lo, hi, lines, mtime)

    for i, pin in enumerate(pins):
        match pin:
            case OpenPin(core=PinCore(place=LineSpan() as span)):
                pass
            case OpenPin() | ReviewPin() | DonePin():  # closed, or a view-only PDF's pin: no lines to re-match
                continue
        ahead = settled(pin, span, unasked=True)
        if ahead is not None:
            pins[i], changed = keep_pages(ahead, has_pages(ahead.record)), True
            continue
        loc = locate(pin)
        gone = lost(pin) if loc is None else None
        if gone is not None:
            loc = gone.now
        if loc is None:
            unfollowed = None if gone is None else settled(pin, span) or lose_file(pin)
            if unfollowed is not None:
                pins[i], changed = keep_pages(unfollowed, has_pages(unfollowed.record)), True
            if gone is not None and unfollowed is not None and unfollowed.core.stale and copies is not None:
                text = copies.get(str(gone.was), pin.core.synced_at)
                if text is not None and pin.core.id is not None and pin.core.synced_at is not None:
                    copies.leave(str(gone.was), pin.core.synced_at, text, {pin.core.id})
            continue
        f = loc.path
        lines, nlines, mtime, weigh, earlier = read(loc)
        prev = None
        if copies is not None and pin.core.synced_at is not None:
            was = f if gone is None else gone.was
            at = (f, was, pin.core.synced_at)
            if at not in kept:
                copy = copies.get(str(was), pin.core.synced_at)
                kept[at] = None if copy is None else Previous(copy, lines)
            prev = kept[at]
        left = None
        if copies is not None and gone is None and pin.core.stale and pin.core.id is not None:
            left = copies.left(str(f), pin.core.id)
        stood = None if left is None else stood_on.setdefault((f, left.mtime), Previous(left.lines, lines))
        new = resync(
            pin,
            span,
            lines,
            nlines,
            mtime,
            str(f),
            prev,
            weigh,
            earlier,
            rel=loc.rel,
            renamed=gone is not None,
            stood=stood,
        )
        astray = pin.core.stale or gone is not None if new is None else new.core.stale
        if astray:
            new = settled(pin, span) or (new if gone is None else lose_file(pin))  # its text did not go with the file
        if new is not None:
            now_lost = new.core.stale and not pin.core.stale and gone is None
            if now_lost and prev is not None and pin.core.id is not None and pin.core.synced_at is not None:
                lost_from.setdefault((f, pin.core.synced_at), (prev, set()))[1].add(pin.core.id)
            pins[i] = keep_pages(new, has_pages(new.record))
            changed = True
    if copies is not None:
        for (f, at_mtime), (was_on, ids) in lost_from.items():
            copies.leave(str(f), at_mtime, was_on.lines, ids)
        for f, (lines, _, mtime, _, _) in cache.items():
            copies.put(str(f), mtime, lines)
    return changed


# ---------------------------------------------------------------- Location estimation (.est)


def est_context(D: Doc, builds: BuildAnswers) -> EstContext:
    """Estimation facts answered by the build owner once for document D. builds is the run's injected query bundle;
    the caller passes it, since this module makes none."""
    facts = builds.position(D)
    return EstContext(facts.cur, facts.exact_builds, facts.built_at, facts.built_src_mtime)
