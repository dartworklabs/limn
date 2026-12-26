"""The pin store: the pin files of one state directory, read and written under one lock in one order.

Files (all in the state directory; names and bytes are the stored format, docs/handbook/api.md):

    pins.jsonl          the live pins, one JSON record per line, rewritten whole on every change
    pins.md             the agents' work list, re-rendered from pins.jsonl after every write of it
    pins.dropped.jsonl  the Trash
    pins.dropped.due    when upkeep first found Trash entries past their days, while it still holds them
    pins.seq            the last pin id handed out - ids are never reused
    pins_<ts>.jsonl.bak, *.corrupt-<ts>.bak   an archive made by clear, and the original bytes of a file
                        that had unreadable lines, kept before the first rewrite
    pins.md.lost-<ts>.bak   a pins.md that named pins no pin file holds any more, kept before it is drawn again

The write-order invariant (docs/handbook/architecture.md 불변식 4): every change to the pins goes through
PinStore.transact() - with the lock: read -> re-sync line numbers -> apply the request's change -> atomic write of
pins.jsonl -> pins.md. pins.md is rendered in memory before anything is written, so a failed render writes nothing.

Reading hands out parsed pins: every pins.jsonl line goes through the record parse (limn.pins.record) into its state
type (limn.pins.model.Pin) and every Trash line into a TrashedPin; a line the parse calls Broken is skipped and
numbered. Writing turns each pin back into its stored line (`record`, in the stored field order), so a pin read and
written back unchanged keeps its bytes, but for the line separators that dump_jsonl escapes.

Reading for a caller that only reads may skip the parse of a line it has parsed before (KeptPinReader over the
run's PinLines): what a line parses to is kept under the line's own text, the file is still read at every call, and
only a line whose text was not in the last read is parsed. A kept value is shared by every such reader, so none of
them may change a pin it was handed or anything inside it. A writer never shares: PinStore parses every line of every
read, and neither reads nor fills what is kept, so nothing kept can reach a pin file.

This module knows no run arguments and no HTTP. What the order needs from outside comes in as fields of PinStore,
set by the composition root (server.pin_store()): where the files are (PinFiles), the process-wide lock, the record
parse of a live line and of a Trash line (parse, parse_trashed), the anchor re-sync of the pins against the .tex
files (sync), the pins.md renderer (render) and, for a keeping reader, the run's kept lines (lines). It creates no
lock and holds no state of its own beyond what the run hands it, so a store or reader value is cheap to make per call.
"""

import codecs
import contextlib
import json
import re
import shutil
import sys
import threading
import time
from collections.abc import Callable, Generator, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Generic, TypeAlias, TypeVar

from limn.pins.model import Pin, TrashedPin
from limn.pins.record import Broken
from limn.pins.retention import TRASH_HOLD_S, due_now, expired, without_live_shadows
from limn.pins.work_list_parse import listed_ids, numbers_text
from limn.platform.diagnostics import diagnostics
from limn.platform.effects import changed, require_writer
from limn.platform.files import atomic_write, replace_files, settle_folder, staged_write
from limn.platform.high_water import HighWater
from limn.runtime.paths import PinFiles as PinFiles

# One stored record as JSON gives it: a pin or a Trash entry as written, or a pin as the API shows it.
Row: TypeAlias = dict[str, Any]
T = TypeVar("T")
# What one readable line of a pin file parses to: a live pin or a Trash copy.
Parsed = TypeVar("Parsed")
# What one line of a pin file is kept as: what it parses to, or Broken.
Value = TypeVar("Value")

# The most characters of line text one KeptLines keeps. What that costs in bytes depends on the lines: a kept line
# holds its text (one byte a character for ASCII, two to four otherwise) and its parsed value, about seven times the
# text for pins of 800 ASCII characters (measured) and more per character for many short lines. A run has two
# KeptLines (PinLines), and while a read builds the next generation the old one is still held. The lines of a file
# past the limit are parsed at every read, as all lines were before anything was kept.
KEPT_LINE_CHARS = 4 * 1024 * 1024


@dataclass(frozen=True)
class PinsMdNotWritten:
    """A link write replaced pairs.json but not pins.md: error is the system's text of why. The new link stands; the
    next maintenance run rewrites pins.md."""

    error: str


@dataclass(frozen=True)
class PreparedPinWrite:
    """The complete live JSONL and Markdown replacement, rendered before either file changes."""

    pins: tuple[Pin, ...]
    jsonl: str
    md: str
    bad: tuple[int, ...]


def dump_jsonl(rows: Iterable[Row]) -> str:
    """rows as the stored text: one compact JSON object per line (non-ASCII kept), each ending in a newline.

    LF ends a line and nothing else does. U+0085, U+2028 and U+2029 inside a note are written as JSON escapes: Limn
    0.5.0 and before read this file with str.splitlines(), which ends a line at them too, so a server put back to such a
    version would miss the pin at once. (It still loses it after its own first write, which has them raw:
    limn.administration.older_version_service names such pins before `limn update` goes back.)"""
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    # In JSON text these stand only inside a string, where the escape means the same character.
    return text.replace("\x85", "\\u0085").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


@dataclass(frozen=True)
class TrashHeld:
    """An upkeep pass began to count (limn.pins.retention.due_now): `entries` Trash entries are past their days by the
    clock, hidden, and deleted for good at epoch `until` or up to a week later unless the clock is put back."""

    entries: int
    until: float


@dataclass(frozen=True)
class TrashPruned:
    """What one upkeep pass (PinStore.maintain) took out of the Trash file: the number of expired entries, deleted for
    good because of their age, and of shadows, stale copies of pins that are live and lose nothing; and what it began to
    hold for that, None when it began nothing."""

    expired: int
    shadows: int
    held: TrashHeld | None = None


def line_text(line: bytes) -> tuple[str, bool]:
    """(the text of one stored line, whether its bytes are UTF-8). Each stretch of bytes that is not reads as U+FFFD."""
    try:
        return line.decode("utf-8"), True
    except UnicodeDecodeError:
        return line.decode("utf-8", errors="replace"), False


def may_hold(line: bytes, word: str) -> bool:
    """May a string of this stored line hold word (ASCII letters, digits, '_' and '-')? Such a word stands in JSON as
    itself; only a line written by hand can spell one of its characters as an escape, and that begins with \\u00. So
    False is certain, and True means that the line has to be parsed."""
    return word.encode("ascii") in line or b"\\u00" in line


def line_value(text: str, parse: Callable[[object], Parsed | Broken]) -> tuple[Parsed | Broken, bool]:
    """(what one non-blank line of a pin file parses to, whether that is a function of the line's text alone).

    The line is decoded as JSON and handed to parse; a line that is not JSON is handed over as None, which every
    record parse calls Broken. Both are verdicts about the text. A line json.loads gives up on for its depth
    (RecursionError) is handed over as None too, but that verdict depends on how deep the caller's stack already
    is, so it is not settled: KeptLines parses such a line again at every read. Never raises for any text."""
    try:
        decoded: object = json.loads(text)
    except RecursionError:
        return parse(None), False
    except ValueError:
        return parse(None), True
    return parse(decoded), True


class KeptLines(Generic[Value]):
    """What each line of one pin file was at the latest read, by the line's own text, so that a line read again is
    not parsed again.

    The key is the whole text of the line and nothing else - no path, no stat, no line number. A parse is a pure
    function of that text, so a kept value is what parsing the line now would give, whatever happened to the file in
    between: there is nothing to invalidate. What is kept is replaced as a whole by every read (values) with the
    lines of that read, so it holds the file as last read and never more, and at most `limit` characters of line
    text (the file's first lines; from the first line that does not fit, none is kept).

    One KeptLines serves one parse for the whole run: values of two different parses must not meet in it (the live
    pins and the Trash each have their own, PinLines). Threads share it without waiting for one another: a
    generation is never changed after it is published, a reader takes the current one and publishes the next, and
    the lock is held only to take or swap that reference - never across a parse. Two readers that miss the same
    line both parse it, to equal values. The values are shared by everyone who reads through it; see KeptPinReader
    for the rule that follows. Nothing is written anywhere (docs/handbook/architecture.md 불변식 10)."""

    def __init__(self, limit: int = KEPT_LINE_CHARS) -> None:
        """Nothing kept yet; at most `limit` characters of line text will be."""
        self._limit: int = limit
        self._held: Mapping[str, Value] = {}
        self._lock: threading.Lock = threading.Lock()

    def held(self) -> Mapping[str, Value]:
        """The lines kept now, each with its value, in the order of the read that kept them. The mapping is the
        published generation itself: it is never changed again, and the caller must not change it or its values."""
        with self._lock:
            return self._held

    def values(self, lines: Sequence[str], fresh: Callable[[str], tuple[Value, bool]]) -> list[Value]:
        """The value of each of lines, in order: the kept one when the line's text was in the last read, else
        fresh(line)[0]. Afterwards what is kept is these lines.

        fresh(line) answers (the line's value, whether to keep it); a value it says not to keep is answered but
        asked for again at the next read. A value is never None: None is how a line that is not kept reads here, so
        a None value would be asked for again at every read. A line that repeats in lines is asked for once. Lines are kept from the
        first on until one does not fit the limit; that line and every later one are not kept."""
        with self._lock:
            old = self._held
        new: dict[str, Value] = {}
        out: list[Value] = []
        chars, full = 0, False
        for text in lines:
            value = old.get(text)
            if value is None:
                value = new.get(text)
            settled = True
            if value is None:
                value, settled = fresh(text)
            out.append(value)
            if settled and not full and text not in new:
                if chars + len(text) > self._limit:
                    full = True
                else:
                    new[text] = value
                    chars += len(text)
        self._swap(new)
        return out

    def _swap(self, new: Mapping[str, Value]) -> Mapping[str, Value]:
        """Publish new as what is kept and answer the generation it replaced, in one step under the lock. The one
        place a kept value leaves: whatever the replaced generation held and new does not is no longer handed out."""
        with self._lock:
            replaced, self._held = self._held, new
        return replaced


@dataclass(frozen=True)
class PinLines:
    """One run's kept lines of its two pin files: `live` for pins.jsonl, `dropped` for the Trash. Each is answered
    by its own parse, so the same text in both files is a pin in one and a Trash copy in the other. The run owns one
    (limn.runtime.resources.RuntimeResources.pin_lines) and hands it to its keeping readers alone."""

    live: KeptLines[Pin | Broken] = field(default_factory=KeptLines)
    dropped: KeptLines[TrashedPin | Broken] = field(default_factory=KeptLines)


class OwnWrite:
    """The pins.jsonl this run wrote last together with the pins.md of the same pins, by its stamp (modification time,
    size and inode): what tells the upkeep that a changed file is the run's own finished work and not somebody else's.
    In memory only; callers hold the store lock."""

    def __init__(self) -> None:
        """Nothing written yet."""
        self.stamp: tuple[int, int, int] | None = None

    def finished(self, path: Path) -> None:
        """The pins.jsonl at path and the pins.md that goes with it are both written. OSError when it is gone."""
        st = path.stat()
        self.stamp = (st.st_mtime_ns, st.st_size, st.st_ino)


def find_pin(rows: list[Row], pid: int) -> Row | None:
    """The first record whose id is pid, or None - a lookup over records as the API shows them (limn.revisions.commit_scope)."""
    return next((r for r in rows if r.get("id") == pid), None)


def pin_index(pins: Sequence[Pin], pid: int) -> int | None:
    """The position of the first pin whose id is pid, or None - so a transaction step can replace it in place."""
    return next((i for i, pin in enumerate(pins) if pin.core.id == pid), None)


def top_id(ids: Iterable[int | None]) -> int:
    """The largest pin id among ids, 0 for none. A pin the record parse let through always has an integer id; a
    missing one (a pin built in code without one) counts for nothing."""
    return max((pid for pid in ids if pid is not None), default=0)


@contextlib.contextmanager
def file_named(path: Path) -> Generator[None, None, None]:
    """Let an OSError of the block, which reads path alone, out with path as its file: the system names the file of a
    failed open, but not of a failed read, and whoever repairs the state folder needs to know which file it was."""
    try:
        yield
    except OSError as error:
        error.filename = str(path)
        raise


@dataclass(frozen=True)
class PinReader:
    """Read capability for one state directory: saved parsed values with no resynchronization or persistence.

    lock is the process-wide lock of this state directory. Every path that touches the pin files holds it - without
    it a read-modify-write race lost most concurrent writes (of 30 pins saved at once only 2 survived, observed). It
    must be re-entrant: a caller bundles a transaction with the Trash write or its notices under the same lock
    (restore_pin, drop_pin). parse turns one parsed pins.jsonl line into its pin or Broken, parse_trashed one Trash
    line into its TrashedPin or Broken (limn.pins.record).
    """

    files: PinFiles
    lock: threading.RLock
    parse: Callable[[object], Pin | Broken]
    parse_trashed: Callable[[object], TrashedPin | Broken]

    def read_jsonl(
        self,
        path: Path,
        parse: Callable[[object], Parsed | Broken],
        kept: KeptLines[Parsed | Broken] | None = None,
        word: str | None = None,
    ) -> tuple[list[Parsed], list[int]]:
        """(what each readable line of a JSONL file parses to, damaged line numbers); a missing file is ([], []). Takes
        no lock. FileNotFoundError, naming the file, when its folder is missing too: then the state folder went away
        under the server (a disk no longer mounted, a folder deleted), and an empty list would say that every pin is
        gone.

        Lines end at LF only, as dump_jsonl writes them; a byte order mark that an editor put before the first is no
        part of it. A line that is not JSON, or that parse calls Broken, is skipped with a warning on stderr and its
        number returned - one bad record must not turn every request into a 500. A line holding bytes that are not
        UTF-8 is read with U+FFFD in their place, so its pin stays, but it is numbered too: a rewrite would lose those
        bytes, and a caller that rewrites keeps the original file when lines are numbered. Blank lines are ignored:
        those whose text is only white space, U+00A0, U+0085 and U+3000 included.

        With kept, a line whose text was in the last read through it is answered with the value kept for it instead
        of being parsed (KeptLines.values), and what is kept becomes this read's lines - none for a missing file.
        The answer is the same either way; the lists are the caller's own, the values in them are shared. kept must
        be the one that serves this parse.

        With word, only the lines that may hold it are read at all (may_hold); every other line is neither parsed nor
        numbered. Not together with kept, which must see the whole file."""

        def fresh(line: str) -> tuple[Parsed | Broken, bool]:
            """One line's value by this read's parse, and whether it may be kept (line_value)."""
            return line_value(line, parse)

        try:
            stored = path.read_bytes().removeprefix(codecs.BOM_UTF8).split(b"\n")
        except FileNotFoundError:
            if not path.parent.is_dir():
                raise
            if kept is not None:
                kept.values((), fresh)
            return [], []
        asked = [(i, line) for i, line in enumerate(stored, 1) if word is None or may_hold(line, word)]
        numbered = [
            (i, text, intact) for i, (text, intact) in ((i, line_text(line)) for i, line in asked) if text.strip()
        ]
        texts = [text for _, text, _ in numbered]
        values = [fresh(t)[0] for t in texts] if kept is None else kept.values(texts, fresh)
        out: list[Parsed] = []
        bad: list[int] = []
        for (i, _, intact), parsed in zip(numbered, values, strict=True):
            if isinstance(parsed, Broken):
                bad.append(i)
                continue
            out.append(parsed)
            if not intact:
                bad.append(i)
        if bad:
            diagnostics.emit(
                "damaged pin file:" + str(path),
                lambda: "warning: failed to read %d line(s) of %s (line %s)." % (len(bad), path.name, bad[:10]),
            )
        return out, bad

    def read_pins(self) -> tuple[list[Pin], list[int]]:
        """The live pins, parsed, and pins.jsonl's broken line numbers, as read_jsonl(). Takes no lock and never
        re-syncs."""
        return self.read_jsonl(self.files.pins_jsonl, self.parse)

    def read_dropped(self) -> tuple[list[TrashedPin], list[int]]:
        """The Trash entries, parsed, and the Trash file's broken line numbers, as read_jsonl(). Takes no lock: only a
        file that finished an atomic replace is ever read, so a reader never sees a half-written Trash."""
        return self.read_jsonl(self.files.dropped, self.parse_trashed)

    def read_holding(self, word: str) -> tuple[list[Pin], list[TrashedPin]]:
        """The live pins and the Trash entries whose stored line may hold word, ASCII letters, digits, '_' and '-' as
        an idempotency key is, in file order: every record with word in any of its strings, and perhaps others, so the
        caller still compares. What a lookup by such a word costs is then the reading of the two files and the parse of
        the few lines that hold it, not of every pin that was ever closed. Takes no lock and never re-syncs."""
        return (
            self.read_jsonl(self.files.pins_jsonl, self.parse, word=word)[0],
            self.read_jsonl(self.files.dropped, self.parse_trashed, word=word)[0],
        )

    def snapshot(self) -> list[Pin]:
        """Return saved pins under the transaction lock; positions and revisions always describe durable records."""
        with self.lock:
            return self.read_pins()[0]


@dataclass(frozen=True)
class KeptPinReader(PinReader):
    """The reader issued to callers that only read: a PinReader whose reads of the two pin files skip the parse of
    every line the run has read before (lines, the run's PinLines).

    The pins it hands out are shared with every other caller of the run's keeping readers, in this request and in
    later ones. A caller owns the list it gets and nothing in it: it must not change a pin, a Trash copy, or any
    value inside one - the dicts and lists a record holds, and so the nested values of `pin.record`, whose outermost
    dict alone is new at every call. A caller that will write what it read to a pin file reads through a PinStore
    instead, which has no kept lines to read."""

    lines: PinLines

    def read_pins(self) -> tuple[list[Pin], list[int]]:
        """The live pins and pins.jsonl's broken line numbers, as PinReader.read_pins(), each line parsed at most
        once per run while its text stays the same. Takes no lock and never re-syncs."""
        return self.read_jsonl(self.files.pins_jsonl, self.parse, self.lines.live)

    def read_dropped(self) -> tuple[list[TrashedPin], list[int]]:
        """The Trash entries and the Trash file's broken line numbers, as PinReader.read_dropped(), each line parsed
        at most once per run while its text stays the same. Takes no lock."""
        return self.read_jsonl(self.files.dropped, self.parse_trashed, self.lines.dropped)


@dataclass(frozen=True)
class PinStore(PinReader):
    """A writer issued only outside the HTTP read scope; all mutations retain the transaction lock."""

    sync: Callable[[list[Pin]], bool]
    render: Callable[[Sequence[Pin]], str]
    # The highest id this run knows of, the run's own (limn.runtime.resources.RuntimeResources.pin_numbers).
    numbers: HighWater = field(default_factory=HighWater)
    # The run's last whole write, which the upkeep need not do again (limn.pins.maintenance.PinMaintenance).
    own_write: OwnWrite = field(default_factory=OwnWrite)

    def __post_init__(self) -> None:
        """Refuse construction from GET/HEAD, including indirectly through captured feature services."""
        require_writer()

    def unique_path(self, stem: str, suffix: str) -> Path:
        """<state>/<stem><suffix>, or the first free <stem>-1<suffix>, <stem>-2<suffix>, ... - so archiving twice in
        the same second never overwrites."""
        p = self.files.state / (stem + suffix)
        k = 1
        while p.exists():
            p = self.files.state / ("%s-%d%s" % (stem, k, suffix))
            k += 1
        return p

    def _keep_corrupt(self, path: Path) -> None:
        """Copies path's current bytes (and mtime) to <name>.corrupt-<local time>.bak before a rewrite drops its
        unreadable lines - they are never lost silently, a loss of power right after the rewrite included. Nothing if
        path does not exist."""
        require_writer()
        if path.exists():
            kept = self.unique_path("%s.corrupt-%s" % (path.name, time.strftime("%Y%m%d-%H%M%S")), ".bak")
            replace_files({kept: path.read_bytes()})
            shutil.copystat(path, kept)

    def _keep_vanished(self, pins: Sequence[Pin]) -> None:
        """Before pins.md is drawn again from pins: when it names pins that are in none of pins, the Trash and the
        archives, keep it as pins.md.lost-<local time>.bak, because it is then the last file with their notes, and say so
        on stderr. Nobody deleted those: a deleted pin is in the Trash until after pins.md was drawn without it. Nothing
        when pins.md cannot be read. A failure to keep the copy propagates, and the old pins.md stays."""
        try:
            shown = self.files.pins_md.read_bytes()
        except OSError:
            return
        gone = listed_ids(shown.decode("utf-8", errors="replace")) - {pin.core.pid for pin in pins}
        if not gone:
            return
        for path in (self.files.dropped, *self._archives()):
            with contextlib.suppress(OSError):  # what cannot be read accounts for nothing
                gone -= {pin.core.pid for pin in self._pins_in(path)}
        if not gone:
            return
        kept = self.unique_path("pins.md.lost-%s" % time.strftime("%Y%m%d-%H%M%S"), ".bak")
        replace_files({kept: shown})
        print(
            "warning: pins.jsonl no longer holds %s, and neither the Trash nor an archive does. pins.md still had their "
            "notes and is kept as %s. Put pins.jsonl back from a backup, or enter them again."
            % (numbers_text(gone), kept.name),
            file=sys.stderr,
            flush=True,
        )

    def write_pins(self, pins: Sequence[Pin], bad: list[int] | None = None) -> None:
        """Rewrites pins.jsonl with pins, each as its stored record, then pins.md from them. Callers hold the lock
        (transact does).

        pins.md is rendered in memory first: if rendering fails nothing is written - committing pins.jsonl and then
        answering 500 would make the client retry and create a duplicate pin. With bad (pins.jsonl had unreadable
        lines) the original file is kept as a .corrupt-*.bak before it is replaced."""
        self.write_prepared(self.prepare_pins(pins, bad))

    def prepare_pins(self, pins: Sequence[Pin], bad: Sequence[int] | None = None) -> PreparedPinWrite:
        """Render and serialize a complete live replacement without touching disk; callers hold the store lock."""
        md = self.render(pins)
        return PreparedPinWrite(tuple(pins), dump_jsonl(pin.record for pin in pins), md, tuple(bad or ()))

    def write_prepared(self, prepared: PreparedPinWrite) -> None:
        """Commit prepared live bytes in JSONL then Markdown order, backing up unreadable original lines first.

        Callers hold the store lock and must not change the pins between preparation and this write. An error means
        that the pins are as they were; only the disk failing in the last step, the one that makes the names outlive a
        loss of power (settle_folder), leaves the new pins with an error. That one step at the end covers every file
        this change moved into place, pins.seq (next_id) included."""
        require_writer()
        if prepared.bad:
            self._keep_corrupt(self.files.pins_jsonl)
        self._keep_vanished(prepared.pins)
        atomic_write(self.files.pins_jsonl, prepared.jsonl, settled=False)

        def write_md() -> None:
            """The pins.md of these pins; once it is there, this write leaves the upkeep nothing to do."""
            atomic_write(self.files.pins_md, prepared.md, settled=False)
            self.own_write.finished(self.files.pins_jsonl)

        self._after_commit("pins.md", write_md)
        settle_folder(self.files.state)

    def _after_commit(self, name: str, write: Callable[[], None]) -> None:
        """Run write, the replacement of the file called name that follows from a change already on disk. When it cannot
        be written the change stands all the same, and an error answer would make the person send it again: a warning on
        stderr names the file, and the next upkeep pass (maintain) writes it from the pins."""
        try:
            write()
        except OSError as error:
            text = "warning: the pins are saved, but %s could not be written: %s" % (name, error)
            diagnostics.emit("after a pin write:%s:%s" % (name, error.errno), lambda: text)

    def transact(
        self, fn: Callable[[list[Pin]], tuple[T, bool]], before_write: Callable[[T], None] | None = None
    ) -> tuple[list[Pin], T]:
        """The write-order invariant: with the lock -> read -> sync -> fn applies the change -> prepare -> commit.

        fn(pins) changes the list in place - appends a pin, removes one, or replaces one with its next state - only
        after its own checks pass, and returns (result, whether it changed the pins): a refused request is a result
        with nothing changed, never an exception. The change is applied after sync, so a caller-supplied lo/hi is
        never reverted by a stale anchor. The file is written when sync or fn changed the pins - a read-only step
        still writes a re-sync. If fn raises (a defect or an infrastructure failure), nothing is written, not even
        the re-sync, and the exception propagates. An optional before_write step runs only after both replacement
        texts are prepared and before the live replacement, for the Trash-first drop. Returns (the pins as written or
        read, fn's result). A manuscript read failure propagates before fn or any save, preserving the batch."""
        require_writer()
        with self.lock:
            pins, bad = self.read_pins()
            synced = self.sync(pins)
            result, mutated = fn(pins)
            if synced or mutated:
                prepared = self.prepare_pins(pins, bad)
                if before_write is not None:
                    before_write(result)
                self.write_prepared(prepared)
                if mutated:
                    changed()
            return pins, result

    def write_link(
        self, links: bytes, backup: bytes | None, md: Callable[[Sequence[Pin]], str]
    ) -> PinsMdNotWritten | None:
        """Switch a translation pair's link (spec §2 쓰기): under the lock, read the pins and prepare pins.md with md -
        the caller's renderer, which draws with the link value about to be written - then, with backup (the original
        bytes of a damaged pairs.json), keep those bytes as pairs.json.corrupt-<local time>.bak, then replace
        pairs.json with links (UTF-8 JSON) and pins.md with the prepared text, in that order.

        A failure before pairs.json is replaced (md raises, the backup cannot be kept, pairs.json cannot be replaced)
        changes neither file and propagates. When pins.md cannot be replaced the new link stands and the answer is
        PinsMdNotWritten with the system's text. Records a change (limn.platform.effects.changed) once pairs.json is
        replaced."""
        require_writer()
        with self.lock:
            pins, _ = self.read_pins()
            text = md(pins)
            if backup is not None:
                stem = "%s.corrupt-%s" % (self.files.pairs_json.name, time.strftime("%Y%m%d-%H%M%S"))
                replace_files({self.unique_path(stem, ".bak"): backup})
            atomic_write(self.files.pairs_json, links.decode("utf-8"))
            changed()
            try:
                atomic_write(self.files.pins_md, text, settled=False)
            except OSError as error:
                return PinsMdNotWritten(str(error))
            return None

    def render_md(self, pins: Sequence[Pin]) -> None:
        """Rewrites pins.md from pins alone (startup). Callers hold the lock."""
        require_writer()
        self._keep_vanished(pins)
        atomic_write(self.files.pins_md, self.render(pins), settled=False)

    def clear(self, before_archive: Callable[[Sequence[Pin]], None] | None = None) -> tuple[int, str | None]:
        """Archives pins.jsonl to pins_<local time>.jsonl.bak (never over an earlier archive) and renders an empty
        pins.md, under the lock. The empty pins.md is rendered and written beside the old one before the archive move,
        so a renderer error or a full disk leaves the live file in place; after the move only its replacement is left,
        and when that fails the pins are archived all the same (_after_commit).
        An optional before_archive step receives the live snapshot after that, for clearing its Trash shadows; its
        failure also leaves the live file in place. pins.seq is untouched, so ids keep incrementing. Returns (how many
        readable pins there were, the archive's file name or None without pins.jsonl)."""
        require_writer()
        with self.lock:
            pins, _ = self.read_pins()
            n, archive = len(pins), None
            with staged_write(self.files.pins_md, self.render([])) as put_in_place:
                if before_archive is not None:
                    before_archive(pins)
                if self.files.pins_jsonl.exists():
                    dest = self.unique_path("pins_%s" % time.strftime("%y%m%d_%H%M%S"), ".jsonl.bak")
                    self.files.pins_jsonl.rename(dest)
                    archive = dest.name
                self._after_commit("pins.md", put_in_place)
                settle_folder(self.files.state)
        changed()
        return n, archive

    def write_dropped(self, entries: Sequence[TrashedPin], bad: list[int] | None = None) -> None:
        """Rewrites the Trash with entries, each as its stored record. Callers hold the lock. With bad (the Trash had
        unreadable lines) the original file is kept as a .corrupt-*.bak first, as write_pins does for pins.jsonl. The
        new Trash outlives a loss of power when this returns, so a drop may take the pin out of pins.jsonl next."""
        require_writer()
        if bad:
            self._keep_corrupt(self.files.dropped)
        atomic_write(self.files.dropped, dump_jsonl(entry.record for entry in entries))
        changed()

    def tidy_trash(self, write: Callable[[], None]) -> None:
        """Run write, which takes the Trash copy of a pin that is live again out of the Trash. The live pin counts and
        its copy is hidden meanwhile, so a copy that cannot be taken out now is a warning; the upkeep takes it later."""
        self._after_commit(self.files.dropped.name, write)

    def _max_id_in(self, path: Path) -> int:
        """The largest id among path's readable records, 0 for none or a missing file. Read with the live-pin parse: an
        archive holds live records, and a Trash entry passes the same check. An OSError names the file (file_named)."""
        with file_named(path):
            return top_id(pin.core.id for pin in self._pins_in(path))

    def _pins_in(self, path: Path) -> list[Pin]:
        """The readable records of path parsed as live pins (read_jsonl with the live-pin parse)."""
        read: tuple[list[Pin], list[int]] = self.read_jsonl(path, self.parse)
        return read[0]

    def _recorded_id(self) -> int | None:
        """The last id handed out as pins.seq records it; None when the file is missing or holds no number. Any other
        failure to read it propagates as an OSError that names the file: the number is there, but unknown."""
        try:
            with file_named(self.files.seq):
                return int(self.files.seq.read_text())
        except (FileNotFoundError, ValueError):
            return None

    def _archives(self) -> list[Path]:
        """What clear has archived so far (pins_*.jsonl.bak). OSError when the folder cannot be listed."""
        return [path for path in self.files.state.iterdir() if path.match("pins_*.jsonl.bak")]

    def _largest_id(self) -> int:
        """The largest id on disk: among the readable live, archived and dropped records, 0 for none. An OSError other
        than a missing file propagates and names the file, or the folder that cannot be listed: a file that cannot be
        read may hold the largest id."""
        return max(self._max_id_in(path) for path in (self.files.pins_jsonl, self.files.dropped, *self._archives()))

    def _keep_numbers(self) -> None:
        """Raise pins.seq to the highest id this run has given out when it records a lower one or none, and say so: the
        file was put back to an older one while the server ran, and the numbers since would be given out again. Callers
        hold the lock. An OSError names the file."""
        recorded = self._recorded_id()
        if self.numbers.top > (recorded or 0):
            atomic_write(self.files.seq, str(self.numbers.top))
            print(
                "warning: pins.seq went back to %s although #%d was given out already; the next pin is #%d. Was a backup "
                "put back while the server ran? Pins made after it are not in it."
                % ("nothing" if recorded is None else "#%d" % recorded, self.numbers.top, self.numbers.top + 1),
                file=sys.stderr,
                flush=True,
            )

    def init_seq(self) -> None:
        """Raises pins.seq to the largest id on disk (_largest_id), under the lock, when it is missing, holds no number
        or holds a lower one; a number that is not lower is kept. Run at startup, so that next_id can trust the
        number without reading the Trash and the archives for every new pin.

        When one of those files cannot be read the last id is unknown: pins.seq stays as it is, one warning on stderr
        names the file, and startup goes on."""
        require_writer()
        with self.lock:
            try:
                recorded, largest = self._recorded_id(), self._largest_id()
            except OSError as error:
                print("warning: pins.seq was not checked at startup: %s" % error, file=sys.stderr, flush=True)
                return
            if recorded is None or recorded < largest:
                atomic_write(self.files.seq, str(largest))
            self.numbers.raise_to(max(recorded or 0, largest))

    def next_id(self, pins: Sequence[Pin]) -> int:
        """Hands out the next pin id and records it in pins.seq: one more than the last id handed out (pins.seq, or the
        largest id on disk when it holds no number), than every id this run knows of (numbers) and every id in pins. An id is never reused - "#2" in a
        chat message must never end up pointing at a different pin, and a live pin with a trashed pin's id makes that
        Trash entry a shadow, which the next cleanup deletes. So when the last id cannot be read (_recorded_id,
        _largest_id) the OSError propagates before anything is written. Called inside a transaction, which holds the
        lock, writes nothing when this raises, and settles the new number together with the pin that has it."""
        require_writer()
        self._keep_numbers()
        last = self._recorded_id()
        if last is None:
            last = self._largest_id()
        nid = max(last, top_id(pin.core.id for pin in pins)) + 1
        atomic_write(self.files.seq, str(nid), settled=False)
        self.numbers.raise_to(nid)
        return nid

    def _noted_due(self) -> float | None:
        """The note of the passes before (limn.pins.retention.due_now), None without one or with one that holds no
        number."""
        try:
            return float(int(self.files.dropped_due.read_text()))
        except (OSError, ValueError):
            return None

    def _note_due(self, noted: float | None) -> None:
        """Leave noted as the note for the next pass; None removes it."""
        if noted is None:
            self.files.dropped_due.unlink(missing_ok=True)
        else:
            atomic_write(self.files.dropped_due, "%d\n" % noted)

    def maintain(self, days: int, now: float) -> TrashPruned:
        """Prepare current pins, Markdown and retained Trash before any replacement; leave unchanged bytes alone.
        Returns what the pass took out of the Trash file. An entry past its days goes only once a pass has found it so for
        TRASH_HOLD_S (due_now), and the pass that begins to count says so in its answer.

        Original damaged bytes are included as backups in the same prepared replacement set, committed first; then
        pins.jsonl, pins.md and the Trash, so a crash between two replacements leaves nothing lost.
        Manuscript read failures propagate before preparation, preserving this entire state-file batch for retry.
        """
        require_writer()
        with self.lock:
            pins, bad = self.read_pins()
            synced = self.sync(pins)
            entries, trash_bad = self.read_dropped()
            visible = without_live_shadows(entries, pins)
            noted = self._noted_due()
            due = due_now(visible, days, float(int(now)), noted)
            keep = due.keep
            md = self.render(pins)
            if self.files.pins_md.exists():
                old = self.files.pins_md.read_text(encoding="utf-8", errors="replace")
                stamp = r"(?m)^갱신: \d{4}-\d{2}-\d{2} \d{2}:\d{2}"
                if re.sub(stamp, "갱신:", old) == re.sub(stamp, "갱신:", md):
                    md = old
            # In the order they are committed: a pass cut off between two of them must have lost nothing.
            replacements: dict[Path, str | bytes] = {}
            if synced and bad:
                backup = self.unique_path("pins.jsonl.corrupt-" + time.strftime("%Y%m%d-%H%M%S"), ".bak")
                replacements[backup] = self.files.pins_jsonl.read_bytes()
            if len(keep) != len(entries) and trash_bad:
                backup = self.unique_path("pins.dropped.jsonl.corrupt-" + time.strftime("%Y%m%d-%H%M%S"), ".bak")
                replacements[backup] = self.files.dropped.read_bytes()
            if synced:
                replacements[self.files.pins_jsonl] = dump_jsonl(pin.record for pin in pins)
            replacements[self.files.pins_md] = md
            if len(keep) != len(entries):
                replacements[self.files.dropped] = dump_jsonl(entry.record for entry in keep)
            replacements = {
                path: text
                for path, text in replacements.items()
                if not path.exists() or path.read_bytes() != (text.encode("utf-8") if isinstance(text, str) else text)
            }
            if self.files.pins_md in replacements:
                self._keep_vanished(pins)
            replace_files(replacements)
            held = None
            if due.noted != noted:
                self._note_due(due.noted)
                if due.noted is not None:
                    held = TrashHeld(sum(expired(entry, days, now) for entry in keep), due.noted + TRASH_HOLD_S)
            with contextlib.suppress(OSError):  # one that cannot be read refuses the next new pin and says why
                self._keep_numbers()
            return TrashPruned(len(visible) - len(keep), len(entries) - len(visible), held)
