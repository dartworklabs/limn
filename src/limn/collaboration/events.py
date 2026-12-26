"""Notices: <state>/events.jsonl and what a viewer's poll picks from it (docs/handbook/api.md §이벤트 (`events.jsonl`),
§브라우저 알림 커서).

events.jsonl is an append-only record of notices (mention, review_requested, replied, reopened, assigned, dropped, and
the audit notices cleared and purged) for the viewer's browser notifications and a future external integration to
read. Each record gets the next seq (seq only increases; consumers follow along by seq) and only the newest `keep`
records are kept. The file is written to a temp file under a lock and then os.replace'd (atomic) - readers only ever
see the old file or the new one.

Two parts:

- Pure: make_event() builds one notice and decides who it goes to; events_since() picks what one person's poll
  returns. They read no file and no clock.
- The file: EventLog appends notices (emit) and reads the records back (read, cached by the file's mtime/size).
  The collaboration notice service binds the path, the process's lock and cache, and the clock.

The module knows no run arguments, no HTTP and no server.
"""

import json
import os
import sys
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeAlias, get_args

from limn.collaboration.contracts import EventType as EventType, Notice
from limn.platform.files import atomic_write
from limn.platform.text import flat
from limn.platform.values import is_int
from limn.runtime.paths import EVENTS_FILE as EVENTS_FILE

# One notice or events.jsonl record, a pin record, an actor or a thread post as read from JSON.
Row: TypeAlias = dict[str, Any]
# The file signature the read cache is keyed by: (path, st_mtime_ns, st_size).
Signature: TypeAlias = tuple[str, int, int]
# The process's read cache: {"v": (signature, records)}.
ReadCache: TypeAlias = dict[str, tuple[Signature, list[Row]]]

EVENTS_KEEP = 5000  # number of recent events kept in events.jsonl. seq only increases (consumers follow along by seq)
# The notices make_event() builds - every one of them reaches a viewer's poll (events_since). The audit notices
# `cleared` and `purged` are written by the Trash service directly and are never notified.
NOTIFY_TYPES: tuple[EventType, ...] = get_args(EventType)
EVENTS_SINCE_MAX = 20
EXCERPT_CHARS = 140  # a notice's excerpt, on one line (limn.pins.location.mapping.flat)


# ---------------------------------------------------------------- Pure: building and picking notices


def make_event(notice: Notice, local_login: str) -> Row | None:
    """Filter recipients and serialize completed facts; pin/thread extraction belongs to pins."""
    rcpt = [
        login
        for login in dict.fromkeys(notice.recipients)
        if login and login != notice.actor_login and login != local_login
    ]
    if not rcpt:
        return None
    ev: Row = {
        "type": notice.type,
        "pin": notice.pin,
        "doc": notice.document,
        "to": rcpt,
        "by": {"login": notice.actor_login, "name": notice.actor_name},
    }
    if notice.kind:
        ev["kind_req"] = notice.kind
    if notice.has_message:
        ev["msg"] = notice.message_id
    ex = flat(notice.text, EXCERPT_CHARS)
    if ex:
        ev["excerpt"] = ex
    return ev


def last_seq(rows: Iterable[Mapping[str, Any]]) -> int:
    """The highest seq among the records, 0 for none."""
    return max((e.get("seq", 0) for e in rows), default=0)


def events_since(rows: list[Row], me: str | None, cursor: int | None, doc_names: Mapping[str, str]) -> Row:
    """Notification material carried in /api/meta polling (docs/handbook/api.md §브라우저 알림 커서).

    Always includes ev_seq (the latest event number). With a cursor (the parsed ev=<number>) it also includes
    `events`: up to EVENTS_SINCE_MAX records after it of a NOTIFY_TYPES type addressed to `me` and not by `me`, each
    with doc_name (its document's name from doc_names, else the doc key) - empty when me is None (local/agent or no
    login: nobody to notify). Pure: the caller reads the records."""
    out: Row = {"ev_seq": last_seq(rows)}
    if cursor is None:
        return out
    if not me:
        out["events"] = []
        return out
    evs = [
        _with_doc_name(e, doc_names)
        for e in rows
        if e.get("seq", 0) > cursor
        and e.get("type") in NOTIFY_TYPES
        and me in (e.get("to") or [])
        and (e.get("by") or {}).get("login") != me
    ]
    out["events"] = evs[-EVENTS_SINCE_MAX:]
    return out


def _with_doc_name(e: Row, doc_names: Mapping[str, str]) -> Row:
    """A copy of record e with doc_name: the name doc_names gives its doc key, else the key itself (None if absent)."""
    doc: Any = e.get("doc")
    return dict(e, doc_name=doc_names.get(doc, doc))


# ---------------------------------------------------------------- The file


@dataclass(frozen=True)
class EventLog:
    """events.jsonl of one state directory, with the process's write lock and read cache.

    The composition root makes the lock and the cache once and passes them to every value it makes; the clock
    (epoch seconds and the local wall-clock string the notices carry) comes in the same way, so a frozen clock in a
    test reaches every record."""

    path: Path
    lock: threading.Lock
    cache: ReadCache
    now: Callable[[], float]
    stamp: Callable[[], str]

    def _signature(self) -> Signature:
        """The file as it is now, as the read cache knows it. OSError when it is not there."""
        st = self.path.stat()
        return str(self.path), st.st_mtime_ns, st.st_size

    def read(self) -> tuple[list[Row], Signature | None]:
        """(event list, file signature); ([], None) when the file is missing or cannot be read. Since polling reads
        this often, the cache is used when mtime/size are unchanged. Lines end at LF only: emit() writes U+0085, U+2028 and U+2029
        in a notice's text as they are. Lines that are not JSON objects with an integer seq are skipped. Returns a new
        list each time (the records themselves are shared with the cache)."""
        try:
            sig = self._signature()
            c = self.cache.get("v")
            if c and c[0] == sig:
                return list(c[1]), sig
            text = self.path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return [], None
        rows = []
        for line in text.split("\n"):
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict) and is_int(e.get("seq")):
                rows.append(e)
        self.cache["v"] = (sig, rows)
        return list(rows), sig

    def _stored(self, rows: Sequence[Row], keep: int) -> str:
        """The lines of the newest `keep` of rows, the records just read, as the file holds them: writing thousands of
        records again for each notice would keep every other pin write waiting. A file with a line that is no record is
        written again from the records, without it. OSError when it cannot be read."""
        try:
            lines = self.path.read_bytes().decode("utf-8").split("\n")
        except UnicodeDecodeError:
            lines = []
        if len(lines) != len(rows) + 1 or lines[-1]:
            lines = [json.dumps(e, ensure_ascii=False) for e in rows] + [""]
        return "\n".join(lines[max(0, len(rows) - max(0, keep)) :])

    def emit(self, events: Iterable[Row | None], keep: int = EVENTS_KEEP) -> None:
        """Appends events (Nones skipped) to the end of events.jsonl (lock + full atomic replace, leaving the earlier
        part untouched - append-only). seq starts from the file's last seq+1; each record gets seq, at (the stamp at
        that moment) and ts (the clock read once, rounded to milliseconds), on a copy of the caller's event. Only the
        newest `keep` records stay. Called only after the pin write has committed (prevents phantom events). A failure
        is just a warning - the pin change already went through and caller-owned events remain unstamped - and so is a
        file that is there but cannot be read, which is left as it is."""
        batch = [dict(e) for e in events or [] if e]
        if not batch:
            return
        with self.lock:
            rows, signature = self.read()
            if signature is None and os.path.exists(self.path):  # replacing it would lose its records and its seq
                print("warning: cannot read events.jsonl - a notice was not recorded", file=sys.stderr)
                return
            seq = last_seq(rows)
            now = self.now()
            for e in batch:
                seq += 1
                e.update(seq=seq, at=self.stamp(), ts=round(now, 3))
            added = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in batch[-keep:])
            try:
                stored = self._stored(rows, keep - len(batch)) if signature is not None else ""
                # Nobody is told that a notice is saved, so a loss of power may take the newest ones back.
                atomic_write(self.path, stored + added, settled=False)
                rows = (rows + batch)[-keep:]
                self.cache["v"] = (self._signature(), rows)  # the next poll need not parse what was just written
            except OSError as e:
                print("warning: failed to write events.jsonl: %s" % e, file=sys.stderr)
