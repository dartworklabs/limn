"""The history of a document's builds (builds.json): reading it, writing it under the document's lock without losing what
cannot be read, and the build before the one on screen."""

import contextlib
import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TypeAlias

from limn.builds.build_history_parse import (
    BuildEntry,
    History,
    LastBuild,
    no_builds,
    parsed_builds,
    previous_build,
    restated_builds,
    restored_last,
)
from limn.builds.document_store import BuildDoc, cur_pages, cur_pdf, read_built_at, read_built_src_mtime, state_update
from limn.builds.page_folder_store import count_folder_pages, is_slimmed
from limn.builds.source_mtime_store import src_mtime
from limn.builds.source_scan_queries import doc_fingerprint
from limn.platform.effects import require_writer
from limn.platform.files import atomic_write
from limn.platform.values import is_int

BUILDS_KEEP = 200  # number of successful builds kept in builds.json (roughly 200 bytes each)


def previous_pages(D: BuildDoc) -> Path | None:
    """The page directory of the build D showed before the one on screen, or None when it is not kept or there was none:
    the last build the history lists before that one, and by the names (previous_build) when it lists none of those kept.
    The names follow the local clock, which may go back between two builds. A slimmed held directory (is_slimmed) is
    never the previous build: it kept only its reverse-mapping material, not its page images. Lists D.dir and checks
    each candidate for the marker."""
    try:
        names = [
            entry.name
            for entry in os.scandir(D.dir)
            if entry.is_dir(follow_symlinks=False) and not is_slimmed(Path(entry.path))
        ]
    except OSError:
        return None
    current = cur_pages(D).name
    recorded = list(load_builds(D)["by"])
    before = recorded[: recorded.index(current)] if current in recorded else []
    name = next((n for n in reversed(before) if n in names), None) or previous_build(names, current)
    return None if name is None else D.dir / name


HISTORY_FILE = "builds.json"


@dataclass(frozen=True)
class HistoryMissing:
    """builds.json does not exist yet: the history starts empty and may be written."""


@dataclass(frozen=True)
class HistoryUnreadable:
    """builds.json exists but could not be read (an I/O error, no permission). The cause may pass, so nothing may write
    over it this time; ``error`` says why, for the warning."""

    error: OSError


@dataclass(frozen=True)
class HistoryBroken:
    """builds.json was read but is not a history (not JSON, or JSON that is not an object). ``raw`` is the bytes read,
    for the copy kept aside before a write replaces them."""

    raw: bytes


@dataclass(frozen=True)
class HistoryRead:
    """builds.json held a JSON object; ``data`` is the history parsed from it (parsed_builds)."""

    data: History


HistoryFile: TypeAlias = HistoryMissing | HistoryUnreadable | HistoryBroken | HistoryRead


def _read_history(D: BuildDoc) -> HistoryFile:
    """Read D's builds.json once and say which of the four cases it is. Never raises."""
    try:
        raw = (D.dir / HISTORY_FILE).read_bytes()
    except FileNotFoundError:
        return HistoryMissing()
    except OSError as e:
        return HistoryUnreadable(e)
    h = parsed_builds(raw)
    return HistoryRead(h) if h is not None else HistoryBroken(raw)


def load_builds(D: BuildDoc) -> History:
    """{seq, builds, last, by} for reading. Empty history if the file is missing, unreadable or broken - the server
    still runs without history (estimation just stays conservative). Writers use _history_for_write instead, which
    never writes over a history it could not read."""
    match _read_history(D):
        case HistoryRead(data):
            return data
        case HistoryMissing() | HistoryUnreadable() | HistoryBroken():
            return no_builds()


def _keep_aside(D: BuildDoc, raw: bytes) -> Path:
    """Write raw to a new <dir>/builds.json.corrupt-<local time>.bak (or -1, -2, ... if that name is taken), mode 0600,
    and return its path. The name is created exclusively, so an earlier copy is never overwritten. Raises OSError if
    the copy cannot be written whole; a partial copy is removed."""
    require_writer()
    stem = "%s.corrupt-%s" % (HISTORY_FILE, time.strftime("%Y%m%d-%H%M%S"))
    k = 0
    while True:
        path = D.dir / ("%s%s.bak" % (stem, "-%d" % k if k else ""))
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            k += 1
            continue
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
        except OSError:
            with contextlib.suppress(OSError):
                path.unlink()
            raise
        return path


def _history_for_write(D: BuildDoc) -> History | None:
    """The history a writer starts from, or None when it must not write this time. Missing: the empty history. Read:
    that history. Unreadable: None, with a warning - the file is left for a later read. Broken: its bytes are kept
    aside first (_keep_aside) and the empty history is returned; if they cannot be kept, None, with a warning, so the
    only copy is never replaced. Callers hold D.builds_lock."""
    match _read_history(D):
        case HistoryMissing():
            return no_builds()
        case HistoryRead(data):
            return data
        case HistoryUnreadable(error):
            print("warning: build history not updated, it could not be read: %s" % error, file=sys.stderr)
            return None
        case HistoryBroken(raw):
            try:
                kept = _keep_aside(D, raw)
            except OSError as e:
                print(
                    "warning: build history not updated, it is broken and could not be kept aside: %s" % e,
                    file=sys.stderr,
                )
                return None
            print("warning: build history was broken; kept it as %s and started a new one" % kept.name, file=sys.stderr)
            return no_builds()


def _write_builds(D: BuildDoc, h: History) -> None:
    """Write the history, keeping the last BUILDS_KEEP builds. A failed write only warns - the build itself already succeeded."""
    body = {"seq": h["seq"], "last": h["last"], "builds": h["builds"][-BUILDS_KEEP:]}
    try:
        atomic_write(D.dir / HISTORY_FILE, json.dumps(body, ensure_ascii=False, indent=1) + "\n")
    except OSError as e:
        print("warning: failed to write build history: %s" % e, file=sys.stderr)


def record_build(D: BuildDoc, last: LastBuild, ent: BuildEntry | None) -> int:
    """Add one finished build to the history and return the new seq. seq still advances (in memory) even if the
    history cannot be read or written; an unreadable history is left as it is (_history_for_write)."""
    with D.builds_lock:
        h = _history_for_write(D)
        with D.bstate_lock:
            counted = D.bstate.get("seq")
        seq = max(h["seq"] if h is not None else 0, counted if is_int(counted) else 0) + 1
        if h is None:
            return seq
        h["seq"] = seq
        h["last"] = {**last, "seq": seq, "build": ent["build"] if ent else None}
        if ent:
            made: BuildEntry = {**ent, "seq": seq}
            h["builds"] = [b for b in h["builds"] if b["build"] != made["build"]] + [made]
        _write_builds(D, h)
        return seq


def confirm_build(D: BuildDoc, name: str, src_mtime: float) -> None:
    """A rebuild found build `name`'s manuscript unchanged at src_mtime (limn.builds.values.BuildUnchanged): move that
    build's history entry src_mtime there, so the "manuscript modified" badge (build_ref_mtime) measures from it. The
    content is the same, so the build stands for the manuscript as it is now. Nothing else in the history changes: no
    seq, no last. An entry that is gone (or a history that cannot be read or written) is left as it is."""
    with D.builds_lock:
        h = _history_for_write(D)
        if h is None:
            return
        ent = h["by"].get(name)
        if ent is None:
            return
        ent["src_mtime"] = src_mtime
        _write_builds(D, h)


def restate_fingerprint(D: BuildDoc, name: str, fingerprint: str) -> None:
    """Build `name` was proved to be made from this fingerprint (page_validity.RegisteredPages.restated): record it
    there and in its equals (restated_builds). A history that cannot be read or written is left as it
    is."""
    with D.builds_lock:
        h = _history_for_write(D)
        if h is None:
            return
        _write_builds(D, {**h, "builds": restated_builds(h, name, fingerprint)})


def seed_builds(D: BuildDoc, state_dir: Path) -> None:
    """Add the current build (made by an earlier instance) to history once if it isn't already there, and restore the last build result into D's build state.

    The history keeps no page count, so the restored state counts the pages on screen; a failed build made none.
    Which manuscript that build was made from is unknown. But if the current manuscript's src_mtime is at or
    before that build's reference time (built_src_mtime.txt, or the PDF timestamp if absent), no file has
    been edited since, so the current manuscript's fingerprint is adopted as that build's fingerprint - this
    keeps the first pin placed after startup from being misjudged as estimated on a "rebuild that didn't
    change the manuscript". If it can't be determined, the fingerprint is left empty (that build's pins fall
    back to conservative estimation after the next build). A history that cannot be read is not written over, and a
    broken one is kept aside before the seed entry starts a new one (_history_for_write)."""
    with D.builds_lock:
        h = load_builds(D)
        cur = cur_pages(D)
        # Only a write needs the guarded read (it keeps a broken file aside); a startup that writes nothing reads plainly.
        seeding = cur.is_dir() and cur.name not in h["by"] and any(cur.glob("page-*.png"))
        w = _history_for_write(D) if seeding else None
        if w is not None:
            h = w
        # The guarded read decides: a first read that failed for a moment must not seed a build the history holds.
        if w is not None and cur.name not in h["by"]:
            bsm = read_built_src_mtime(D)
            ref = bsm
            if ref is None:
                try:
                    ref = cur_pdf(D, cur).stat().st_mtime
                except OSError:
                    ref = None
            ent: BuildEntry = {
                "build": cur.name,
                "seq": h["seq"],
                "src_mtime": bsm,
                "src_hash": None,
                "finished_at": read_built_at(D),
                "seeded": True,
            }
            now_m = src_mtime(D, state_dir, force=True)
            if ref is not None and now_m <= ref + 1e-6:
                ent["src_hash"] = doc_fingerprint(D, state_dir)
                if ent["src_mtime"] is None:
                    ent["src_mtime"] = now_m
            h["builds"].append(ent)
            _write_builds(D, h)
    last = h["last"]
    if last is None:
        state_update(D, seq=h["seq"])
        return
    pages = 0 if last["state"] == "fail" else count_folder_pages(cur)
    state_update(D, seq=h["seq"], **restored_last(last, h["seq"]), pages=pages)
