"""limn.pins.store - the pin store's lock, write order and corrupt-line safety, driven directly with no server.

The store is built here from its explicit parts: a temp state directory, a fresh lock, a small record check, a fake
re-sync and a fake renderer. These tests pin the durable invariants of docs/handbook/architecture.md (불변식 4, 6)
and domain.md §저장소 안전성 at the store itself; the same behaviour through server.py (render failure, restore order,
concurrent saves, quarantined lines) is Store at the end of this file, and after it the reads that must never
rewrite a legacy record (LegacyPinsNotRewritten, LegacyMentionsNotRewritten).

Run: uv run pytest -q src/limn/pins/tests/test_store.py
"""

import ast
import errno
import io
import json
import os
import re
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr
from dataclasses import replace
from functools import partial
from pathlib import Path
from unittest import mock

from hypothesis import given, strategies as st

from limn.builds import document_store
from limn.pins import store
from limn.pins.editing.rules import PinOutsideTree
from limn.pins.idem import keyed_pin
from limn.pins.lifecycle.rules import CloseRequest
from limn.pins.location import line_anchors
from limn.pins.model import TrashedPin, parse_pin
from limn.pins.record import Broken
from limn.pins.store import PinFiles, PinReader, PinStore, dump_jsonl
from limn.platform import files
from limn.platform.high_water import HighWater
from limn.security.access import LOCAL_ACTOR
from limn.web.errors import InputRejected

from helpers import TEX, Base, add_pin, edit_pin, ps, record_of, records, req, trash_records, write_records
from helpers_authority import post_authority

STORE_PY = Path(store.__file__)

# The line ends of str.splitlines() that JSON text may hold raw; json.dumps(ensure_ascii=False) escapes the others.
LINE_SEPARATORS = "\x85\u2028\u2029"
ANY_TEXT = st.text(
    st.one_of(st.sampled_from(LINE_SEPARATORS + "\n\r\x0b\x0c\x1c\x1d\x1e"), st.characters(codec="utf-8"))
)


def valid(r: object) -> bool:
    """The test's record check: a JSON object with an integer id."""
    return isinstance(r, dict) and isinstance(r.get("id"), int) and not isinstance(r.get("id"), bool)


def parse_rec(r: object):
    """The test's record parse: a record valid() lets through, parsed into its state; anything else Broken."""
    return parse_pin(r) if valid(r) else Broken()


def parse_trash(r: object):
    """The test's Trash parse: a record valid() lets through, parsed into its Trash copy; anything else Broken."""
    return TrashedPin.from_record(r) if valid(r) else Broken()


def render(pins: list) -> str:
    """A stand-in pins.md: one line per pin id, so the file shows exactly which pins it was rendered from."""
    return "".join("#%d\n" % p.core.id for p in pins)


class StoreBase(unittest.TestCase):
    """A store over a fresh temp state directory; sync() re-syncs nothing unless a test sets self.sync_result."""

    def setUp(self):
        """Fresh state directory, fresh lock, and a sync that reports self.sync_result (and records its calls)."""
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name)
        self.sync_result = False
        self.sync_calls = 0
        self.store = PinStore(PinFiles(self.state), threading.RLock(), parse_rec, parse_trash, self.sync, render)

    def sync(self, pins: list) -> bool:
        """Fake anchor re-sync: replaces every pin with one marked synced when self.sync_result is true, and says so."""
        self.sync_calls += 1
        if self.sync_result:
            for i, pin in enumerate(pins):
                pins[i] = parse_pin(dict(pin.record, synced=True))
        return self.sync_result

    def read(self):
        """(stored records, broken line numbers) of pins.jsonl as the store reads it."""
        pins, bad = self.store.read_pins()
        return records(pins), bad

    def put(self, text: str) -> None:
        """Writes pins.jsonl's raw text."""
        self.store.files.pins_jsonl.write_text(text, encoding="utf-8")

    def add(self, pid: int):
        """A transaction step that appends pin pid -> (pid, True)."""

        def fn(pins):
            """Appends the pin {id: pid} and reports a change."""
            pins.append(parse_pin({"id": pid}))
            return pid, True

        return fn


class ModuleBoundaryTest(unittest.TestCase):
    """The store is below the server: it must not reach back into server.py or the HTTP layer."""

    def test_imports_only_the_standard_library_and_limn_files(self):
        """store.py imports stdlib modules, limn.platform.files and the pin types it hands out (limn.pins.model, and Broken from
        limn.pins.record) - its collaborators arrive as PinStore fields."""
        tree = ast.parse(STORE_PY.read_text(encoding="utf-8"))
        modules = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        modules |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        limn = {m for m in modules if m == "limn" or m.startswith("limn.")}
        self.assertEqual(
            limn,
            {
                "limn.platform.files",
                "limn.platform.effects",
                "limn.platform.diagnostics",
                "limn.pins.retention",
                "limn.pins.model",
                "limn.pins.record",
                "limn.pins.work_list_parse",
                "limn.platform.high_water",
                "limn.runtime.paths",
            },
        )
        self.assertFalse({"http", "http.server", "urllib", "subprocess"} & modules)

    def test_reads_no_server_global(self):
        """No name of the server's run arguments or lock appears in store.py (they come in as fields)."""
        tree = ast.parse(STORE_PY.read_text(encoding="utf-8"))
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        self.assertFalse(names & {"C", "PIN_LOCK", "HTTPError", "sync_all", "pins_md_text", "parse_record", "cur_doc"})


class WriteOrderTest(StoreBase):
    """read -> sync -> change -> pins.jsonl -> pins.md, and nothing when the render fails."""

    def test_pins_md_is_written_after_pins_jsonl(self):
        """A transaction replaces pins.jsonl first and pins.md second, and pins.md shows the rows just written."""
        order = []
        real = store.atomic_write

        def spy(path, text, **how):
            """Records which file was replaced, then replaces it."""
            order.append(path.name)
            real(path, text, **how)

        with mock.patch.object(store, "atomic_write", side_effect=spy):
            self.store.transact(self.add(1))
        self.assertEqual(order, ["pins.jsonl", "pins.md"])
        self.assertEqual(self.store.files.pins_jsonl.read_text(encoding="utf-8"), '{"id": 1}\n')
        self.assertEqual(self.store.files.pins_md.read_text(encoding="utf-8"), "#1\n")

    def test_change_is_applied_after_sync(self):
        """fn sees rows the sync already changed, so its own change is never undone by the re-sync."""
        self.put('{"id": 1}\n')
        self.sync_result = True
        seen = []
        self.store.transact(lambda pins: (seen.append(pins[0].record), False))
        self.assertEqual(seen, [{"id": 1, "synced": True}])

    def test_failed_render_writes_nothing(self):
        """If pins.md cannot be rendered, neither file changes - a 500 after committing pins.jsonl makes a retry
        duplicate the pin."""
        self.put('{"id": 1}\n')

        def boom(rows):
            """A renderer that fails."""
            raise RuntimeError("boom")

        broken = PinStore(self.store.files, self.store.lock, parse_rec, parse_trash, self.sync, boom)
        with self.assertRaises(RuntimeError):
            broken.transact(self.add(2))
        self.assertEqual(self.store.files.pins_jsonl.read_text(encoding="utf-8"), '{"id": 1}\n')
        self.assertFalse(self.store.files.pins_md.exists())

    def test_returns_the_rows_and_the_step_result(self):
        """transact returns (rows as written, fn's result)."""
        rows, result = self.store.transact(self.add(7))
        self.assertEqual((records(rows), result), ([{"id": 7}], 7))


class WhenWrittenTest(StoreBase):
    """A step that changes nothing writes only when the re-sync changed rows; a refusal still writes the re-sync."""

    def test_unchanged_read_writes_nothing(self):
        """(result, False) with no re-sync change leaves the files untouched (pins.md is not even created)."""
        self.put('{"id": 1}\n')
        before = self.store.files.pins_jsonl.stat().st_mtime_ns
        rows, result = self.store.transact(lambda rows: ("r", False))
        self.assertEqual((records(rows), result), ([{"id": 1}], "r"))
        self.assertEqual(self.store.files.pins_jsonl.stat().st_mtime_ns, before)
        self.assertFalse(self.store.files.pins_md.exists())
        self.assertEqual(self.sync_calls, 1)

    def test_read_keeps_saved_rows_without_syncing(self):
        """ADR-0028: snapshot retains saved rows; only writers may re-sync."""
        self.put('{"id": 1}\n')
        self.sync_result = True
        self.assertEqual(records(self.store.snapshot()), [{"id": 1}])
        self.assertEqual(self.store.files.pins_jsonl.read_text(encoding="utf-8"), '{"id": 1}\n')
        self.assertFalse(self.store.files.pins_md.exists())

    def test_an_infrastructure_error_after_a_resync_writes_nothing(self):
        """A step failing with an I/O error after a re-sync change writes nothing, not even the re-sync, and the error
        propagates. A refused request is a returned result, so no exception type is written through any more."""
        self.put('{"id": 1}\n')
        self.sync_result = True

        def fail(rows):
            """Fails the way a file read inside the step can."""
            raise OSError("io")

        with self.assertRaises(OSError):
            self.store.transact(fail)
        self.assertEqual(self.store.files.pins_jsonl.read_text(encoding="utf-8"), '{"id": 1}\n')
        self.assertFalse(self.store.files.pins_md.exists())

    def test_an_infrastructure_error_without_resync_writes_nothing(self):
        """The same error when the re-sync changed nothing leaves pins.jsonl untouched."""
        self.put('{"id": 1}\n')
        before = self.store.files.pins_jsonl.stat().st_mtime_ns

        def fail(rows):
            """Fails the way a file read inside the step can."""
            raise OSError("io")

        with self.assertRaises(OSError):
            self.store.transact(fail)
        self.assertEqual(self.store.files.pins_jsonl.stat().st_mtime_ns, before)

    def test_defect_writes_nothing_even_after_a_resync(self):
        """Any other exception writes nothing, not even the re-sync - the step may have left rows half-changed."""
        self.put('{"id": 1}\n')
        self.sync_result = True

        def defect(rows):
            """Half-changes rows, then fails."""
            rows[0] = parse_pin(dict(rows[0].record, half=True))
            raise KeyError("bug")

        with self.assertRaises(KeyError):
            self.store.transact(defect)
        self.assertEqual(self.store.files.pins_jsonl.read_text(encoding="utf-8"), '{"id": 1}\n')


class CorruptLineTest(StoreBase):
    """An unreadable line is skipped on read and its original bytes are backed up before the first rewrite."""

    CORRUPT = '{"id": 1}\n{not json\n{"id": "2"}\n\n{"id": 3}\n'

    def test_read_skips_bad_lines_and_numbers_them(self):
        """Unparseable and invalid lines are skipped with their 1-based numbers; blank lines are not counted as bad."""
        self.put(self.CORRUPT)
        self.assertEqual(self.read(), ([{"id": 1}, {"id": 3}], [2, 3]))

    def test_the_warning_counts_every_bad_line_and_names_the_first_ten(self):
        """A file with twelve bad lines is told in one short sentence."""
        self.put('{"id": 1}\n' + "junk\n" * 12)
        said = io.StringIO()
        with redirect_stderr(said):
            self.read()
        self.assertIn(
            "failed to read 12 line(s) of pins.jsonl (line [2, 3, 4, 5, 6, 7, 8, 9, 10, 11])", said.getvalue()
        )

    def test_rewrite_backs_up_the_original_bytes(self):
        """The first write after a corrupt read copies the original file to pins.jsonl.corrupt-<time>.bak, byte for
        byte and with its time, and then writes only the readable rows (plus the change)."""
        self.put(self.CORRUPT)
        os.utime(self.store.files.pins_jsonl, (1_700_000_000, 1_700_000_000))
        with mock.patch("time.strftime", return_value="20260926-100000"):
            self.store.transact(self.add(4))
        bak = self.state / "pins.jsonl.corrupt-20260926-100000.bak"
        self.assertEqual(bak.read_text(encoding="utf-8"), self.CORRUPT)
        self.assertEqual(bak.stat().st_mtime, 1_700_000_000)
        self.assertEqual(self.store.files.pins_jsonl.read_text(encoding="utf-8"), '{"id": 1}\n{"id": 3}\n{"id": 4}\n')

    def test_second_backup_in_the_same_second_gets_a_new_name(self):
        """Three corrupt rewrites in one second keep every original (-1, -2), never overwriting an earlier one."""
        self.put(self.CORRUPT)
        with mock.patch("time.strftime", return_value="20260926-100000"):
            self.store.transact(self.add(4))
            self.put("junk\n")
            self.store.transact(self.add(5))
            self.put("more junk\n")
            self.store.transact(self.add(6))
        self.assertEqual(
            sorted(p.name for p in self.state.glob("*.bak")),
            ["pins.jsonl.corrupt-20260926-100000%s.bak" % n for n in ("-1", "-2", "")],
        )
        self.assertEqual((self.state / "pins.jsonl.corrupt-20260926-100000-1.bak").read_text(), "junk\n")

    def test_read_only_request_with_a_corrupt_line_writes_nothing(self):
        """A corrupt file is not rewritten (nor backed up) by a read that changes nothing."""
        self.put(self.CORRUPT)
        self.store.snapshot()
        self.assertEqual(list(self.state.glob("*.bak")), [])
        self.assertEqual(self.store.files.pins_jsonl.read_text(encoding="utf-8"), self.CORRUPT)

    def test_trash_rewrite_backs_up_the_original_bytes(self):
        """write_dropped keeps a corrupt Trash as pins.dropped.jsonl.corrupt-<time>.bak before rewriting it."""
        self.store.files.dropped.write_text('{"id": 1}\nbroken\n', encoding="utf-8")
        rows, bad = self.store.read_dropped()
        self.assertEqual((records(rows), bad), ([{"id": 1}], [2]))
        with mock.patch("time.strftime", return_value="20260926-100000"):
            self.store.write_dropped(rows, bad)
        self.assertEqual(
            (self.state / "pins.dropped.jsonl.corrupt-20260926-100000.bak").read_text(), '{"id": 1}\nbroken\n'
        )
        self.assertEqual(self.store.files.dropped.read_text(encoding="utf-8"), '{"id": 1}\n')

    def test_a_line_with_bytes_that_are_not_utf8_keeps_its_pin_and_its_original_bytes(self):
        """A file saved once in another encoding (CP949, Latin-1) still lists its pins, with U+FFFD for the bytes no
        text can be read from; those lines are numbered as damaged, so the first write backs up the original bytes
        of the live file and of the Trash instead of replacing them for good."""
        good, other = '{"id": 1, "note": "메모"}\n'.encode(), '{"id": 2, "note": "메모"}\n'.encode("cp949")
        self.store.files.pins_jsonl.write_bytes(good + other)
        self.store.files.dropped.write_bytes(other + good)
        rows, bad = self.read()
        self.assertEqual(([r["id"] for r in rows], bad), ([1, 2], [2]))
        self.assertEqual(rows[0]["note"], "메모")
        self.assertIn("\ufffd", rows[1]["note"])
        dropped, trash_bad = self.store.read_dropped()
        self.assertEqual((len(dropped), trash_bad), (2, [1]))
        with mock.patch("time.strftime", return_value="20260926-100000"):
            self.store.transact(self.add(4))
            self.store.write_dropped(dropped, trash_bad)
        self.assertEqual((self.state / "pins.jsonl.corrupt-20260926-100000.bak").read_bytes(), good + other)
        self.assertEqual((self.state / "pins.dropped.jsonl.corrupt-20260926-100000.bak").read_bytes(), other + good)
        self.assertEqual(self.read()[1], [])

    def test_a_line_of_blank_characters_of_any_kind_is_no_damage(self):
        """A line left with only a no-break space, an ideographic space (a Korean or Japanese input method) or U+0085
        holds no record to lose: it gives no warning, and the next write makes no backup. Blank bytes that are no
        text are still damage."""
        for blank in ("", " \t\r", "\u00a0", "\u3000", "\x85", "\u3000 \u00a0"):
            with self.subTest(blank=blank):
                self.put('{"id": 1}\n%s\n{"id": 2}\n' % blank)
                self.assertEqual(self.read(), ([{"id": 1}, {"id": 2}], []))
                self.store.transact(self.add(3))
        self.assertEqual(list(self.state.glob("*.corrupt-*.bak")), [])
        self.store.files.pins_jsonl.write_bytes(b'{"id": 1}\n\xa0\n')  # U+00A0 as Latin-1 writes it
        self.assertEqual(self.read(), ([{"id": 1}], [2]))

    def test_a_byte_order_mark_does_not_cost_the_first_pin(self):
        """A Windows editor may save a pin file with a UTF-8 byte order mark and CRLF line ends: every line is read,
        nothing counts as damaged, and the next write leaves the mark out."""
        saved = '\ufeff{"id": 1, "note": "메모"}\r\n{"id": 2}\r\n'.encode()
        rows = [{"id": 1, "note": "메모"}, {"id": 2}]
        self.store.files.pins_jsonl.write_bytes(saved)
        self.store.files.dropped.write_bytes(saved)
        self.assertEqual(self.read(), (rows, []))
        dropped, trash_bad = self.store.read_dropped()
        self.assertEqual((records(dropped), trash_bad), (rows, []))
        self.store.transact(self.add(3))
        self.assertEqual(self.store.files.pins_jsonl.read_text(encoding="utf-8"), dump_jsonl([*rows, {"id": 3}]))
        self.assertEqual(list(self.state.glob("*.corrupt-*.bak")), [])

    def test_line_separators_stored_raw_are_read_and_leave_the_file_at_the_next_write(self):
        """A file of Limn 0.5.1 to 0.8.0 holds LINE_SEPARATORS raw. Its pins are read whole, and the next pin write
        stores them as escapes, so that 0.5.0 reads all of them."""
        rows = [{"id": 1, "note": "above%sbelow" % LINE_SEPARATORS}, {"id": 2}]
        raw = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
        self.put(raw)
        self.assertEqual(self.read(), (rows, []))
        self.store.transact(self.add(3))
        stored = self.store.files.pins_jsonl.read_text(encoding="utf-8")
        self.assertEqual([json.loads(line) for line in stored.splitlines()], [*rows, {"id": 3}])

    def test_missing_file_reads_empty(self):
        """No pins.jsonl yet is an empty store, not an error."""
        self.assertEqual(self.read(), ([], []))

    def test_a_missing_folder_is_an_error_and_not_an_empty_store(self):
        """The state folder went away under the server (a disk that is not mounted any more, a folder deleted): the
        pins are not known to be none, so reading them fails with the path, and neither list reads as empty."""
        gone = PinReader(PinFiles(self.state / "gone"), threading.RLock(), parse_rec, parse_trash)
        for name, read in (("pins.jsonl", gone.read_pins), ("pins.dropped.jsonl", gone.read_dropped)):
            with self.subTest(file=name), self.assertRaises(FileNotFoundError) as caught:
                read()
            self.assertEqual(caught.exception.filename, str(self.state / "gone" / name))

    @given(st.lists(ANY_TEXT, max_size=4))
    def test_a_written_record_reads_back_whatever_its_text_holds(self, notes):
        """Every record written to pins.jsonl or to the Trash reads back equal, and no line counts as broken - neither
        here nor in Limn 0.5.0 and before, whose reader ended a line wherever str.splitlines() does (LINE_SEPARATORS):
        a server put back to such a version did not show the pin."""
        rows = [{"id": i, "note": note} for i, note in enumerate(notes, 1)]
        self.assertEqual([json.loads(line) for line in dump_jsonl(rows).splitlines()], rows)
        self.put(dump_jsonl(rows))
        self.assertEqual(self.read(), (rows, []))
        self.store.files.dropped.write_text(dump_jsonl(rows), encoding="utf-8")
        dropped, bad = self.store.read_dropped()
        self.assertEqual((records(dropped), bad), (rows, []))


class MaintainTest(StoreBase):
    """maintain() brings pins.md, pins.jsonl and the Trash up to date in one pass, whatever state it finds them in."""

    def test_a_pins_md_that_is_not_utf8_is_rendered_again_and_the_pass_goes_on(self):
        """pins.md is only a rendering, so bytes in it that no text can be read from (the file saved once by an editor
        in another encoding) are replaced like any stale text; they must not stop the re-sync and the Trash expiry,
        which run in the same pass."""
        self.put('{"id": 1}\n')
        self.store.files.pins_md.write_bytes("갱신: 메모\n".encode("cp949"))
        self.store.files.dropped.write_text(
            '{"id": 2, "dropped_at": "2026-01-01 00:00:00", "dropped_by": {"login": "local", "name": "Agent"}}\n'
        )
        self.sync_result = True
        self.store.maintain(30, time.time() - 8 * 86400)
        self.assertEqual(self.store.files.pins_md.read_text(encoding="utf-8"), "#1\n")
        self.assertEqual(self.read()[0], [{"id": 1, "synced": True}])
        self.store.maintain(30, time.time())
        self.assertEqual(self.store.files.dropped.read_text(encoding="utf-8"), "")

    def test_the_trash_gives_up_expired_entries_and_copies_of_live_pins_and_the_pass_counts_them_apart(self):
        """An entry past its days goes for good and a copy of a live pin goes as a shadow, whatever its age; a young
        entry and one whose age cannot be read stay. The age counts once a pass has found it so for a week: a clock
        may be wrong. A later pass finds nothing to take out."""
        self.put('{"id": 1}\n')
        now = 1790000000.0
        week = 7 * 86400

        def entry(pid, days_ago):
            """A Trash line of pin pid dropped days_ago, or without a readable time."""
            at = "?" if days_ago is None else time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - days_ago * 86400))
            return {"id": pid, "dropped_at": at, "dropped_by": {"login": "local", "name": "Agent"}}

        rows = [entry(1, 31), entry(2, 31), entry(3, 1), entry(4, None)]
        self.store.files.dropped.write_text(dump_jsonl(rows), encoding="utf-8")
        held = store.TrashHeld(1, now + week)
        self.assertEqual(self.store.maintain(30, now), store.TrashPruned(expired=0, shadows=1, held=held))
        self.assertEqual(records(self.store.read_dropped()[0]), rows[1:])
        self.assertEqual(self.store.maintain(30, now + week - 1), store.TrashPruned(expired=0, shadows=0))
        self.assertEqual(self.store.maintain(30, now + week), store.TrashPruned(expired=1, shadows=0))
        self.assertEqual(records(self.store.read_dropped()[0]), rows[2:])
        self.assertEqual(self.store.maintain(30, now + week), store.TrashPruned(expired=0, shadows=0))

    def test_a_crash_between_two_replacements_never_loses_the_bytes_of_a_damaged_line(self):
        """The pass may be cut off after any one of its file replacements, with no rollback. At each of them the
        original bytes of a damaged pins.jsonl and of a damaged Trash are still there, under their own name or as a
        .corrupt backup, and pins.md is never newer than pins.jsonl."""
        live, trash = b'{"id": 1}\n{cut off\n', b'{"id": 9}\n{"id": 1}\n{cut off too\n'
        self.store.files.pins_jsonl.write_bytes(live)
        self.store.files.dropped.write_bytes(trash)
        self.store.files.pins_md.write_text("old")
        self.sync_result = True
        moments = []
        real = os.replace

        def replaced(source, target):
            """Replaces the file, then notes what a crash right after it would leave in the state folder."""
            real(source, target)
            if Path(target).parent == self.state:
                moments.append({p.name: p.read_bytes() for p in self.state.iterdir() if p.is_file()})

        with mock.patch("os.replace", replaced):
            self.store.maintain(30, time.time())
        self.assertGreaterEqual(len(moments), 5)
        for left in moments:
            self.assertIn(live, [data for name, data in left.items() if name.startswith("pins.jsonl")])
            self.assertIn(trash, [data for name, data in left.items() if name.startswith("pins.dropped.jsonl")])
            if left["pins.md"] != b"old":
                self.assertNotEqual(left["pins.jsonl"], live)


# What a stored key or a field near it may be: two keys, one with every class of character, and values that are none.
KEYS = ("q-7f3a9c2e1b4d5a6c", "AZaz09_-AZaz09_-")
KEY_LIKE = st.sampled_from([*KEYS, KEYS[0][:-1], KEYS[0] + "x", None, 7])


def key_row(pid: int, key: object, note: str, spelled: bool) -> bytes:
    """The stored line of pin pid with this key and note; spelled writes the key's letters as JSON escapes, as an editor
    of the file may."""
    line = json.dumps({"id": pid, "note": note, "idem": key}, ensure_ascii=False)
    if spelled and isinstance(key, str):
        line = line.replace(json.dumps(key), '"%s"' % "".join("\\u%04x" % ord(c) for c in key))
    return line.encode()


KEY_ROWS = st.lists(st.tuples(KEY_LIKE, st.one_of(ANY_TEXT, st.sampled_from(KEYS)), st.booleans()), max_size=6)


class HoldingTest(StoreBase):
    """read_holding: the look-up of an idempotency key among the stored pins without a parse of all of them."""

    def counted(self) -> tuple[PinStore, list[object]]:
        """The store with parses that note every line they are asked for, and those notes."""
        asked: list[object] = []

        def noted(parse):
            """parse, which notes what it is given."""
            return lambda r: (asked.append(r), parse(r))[1]

        return replace(self.store, parse=noted(parse_rec), parse_trashed=noted(parse_trash)), asked

    def test_only_the_lines_with_the_key_are_parsed(self):
        """Of two hundred live pins and as many in the Trash, each with a key of its own, one of each is parsed: the
        history of closed and removed pins grows for ever, and every new pin asks."""
        rows = [{"id": n, "note": "n", "idem": "key-%016d" % n} for n in range(1, 401)]
        self.store.files.pins_jsonl.write_text(dump_jsonl(rows[:200]), encoding="utf-8")
        self.store.files.dropped.write_text(dump_jsonl(rows[200:]), encoding="utf-8")
        counted, asked = self.counted()
        self.assertEqual([p.core.id for p in counted.read_holding("key-%016d" % 7)[0]], [7])
        self.assertEqual([e.pin.core.id for e in counted.read_holding("key-%016d" % 307)[1]], [307])
        self.assertEqual(len(asked), 2)

    @given(live=KEY_ROWS, dropped=KEY_ROWS)
    def test_the_key_is_held_by_the_same_pin_as_in_a_full_read(self, live, dropped):
        """Whatever the notes hold and however the key is spelled in the file, with damaged lines between."""
        for path, rows, first in ((self.store.files.pins_jsonl, live, 1), (self.store.files.dropped, dropped, 50)):
            lines = [key_row(first + n, *row) for n, row in enumerate(rows)]
            path.write_bytes(b"\n".join([*lines, b"{", b"\xff" + KEYS[0].encode(), b""]))
        with redirect_stderr(io.StringIO()):
            every = self.store.read_pins()[0], self.store.read_dropped()[0]
            for key in KEYS:
                self.assertEqual(keyed_pin(key, *self.store.read_holding(key)), keyed_pin(key, *every))


class LockTest(StoreBase):
    """One re-entrant lock orders every change; nested use under it works and excludes other threads."""

    def test_nested_transact_under_the_lock(self):
        """A caller holding the lock can run a transaction and more writes inside it (restore_pin does)."""
        with self.store.lock:
            self.store.transact(self.add(1))
            self.store.write_dropped([])
        self.assertEqual(records(self.store.read_pins()[0]), [{"id": 1}])

    def test_other_thread_waits_for_the_holder(self):
        """While one caller holds the lock, another thread's transaction does not read or write until it is
        released - so a bundle of transaction + Trash write is seen by others as one step."""
        started, done = threading.Event(), threading.Event()

        def other():
            """Runs a transaction from another thread."""
            started.set()
            self.store.transact(self.add(2))
            done.set()

        with self.store.lock:
            self.store.transact(self.add(1))
            t = threading.Thread(target=other)
            t.start()
            self.assertTrue(started.wait(5))
            self.assertFalse(done.wait(0.3))  # blocked on the lock
            self.assertEqual(records(self.store.read_pins()[0]), [{"id": 1}])
        t.join(5)
        self.assertTrue(done.is_set())
        self.assertEqual(records(self.store.read_pins()[0]), [{"id": 1}, {"id": 2}])

    def test_concurrent_saves_all_survive_with_unique_ids(self):
        """30 threads each add a pin with next_id at once: all 30 are kept with ids 1..30 (without the lock, 2 of
        30 survived - observed)."""
        barrier = threading.Barrier(30)

        def save():
            """Waits for the others, then appends one pin with a fresh id."""
            barrier.wait(5)
            self.store.transact(lambda pins: (pins.append(parse_pin({"id": self.store.next_id(pins)})), True))

        threads = [threading.Thread(target=save) for _ in range(30)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual(sorted(p.core.id for p in self.store.read_pins()[0]), list(range(1, 31)))
        self.assertEqual(self.store.files.seq.read_text(), "30")


class IdTest(StoreBase):
    """Pin ids come from pins.seq and are never reused."""

    def test_next_id_is_past_both_seq_and_rows(self):
        """next_id is one more than the larger of pins.seq and the largest id in rows, and is recorded."""
        self.store.files.seq.write_text("9")
        self.assertEqual(self.store.next_id([parse_pin({"id": 3})]), 10)
        self.assertEqual(self.store.next_id([parse_pin({"id": 20})]), 21)
        self.assertEqual(self.store.files.seq.read_text(), "21")

    def test_unreadable_seq_falls_back_to_the_rows(self):
        """A garbled pins.seq in a folder with no other records falls back to the rows' largest id."""
        self.store.files.seq.write_text("x")
        self.assertEqual(self.store.next_id([parse_pin({"id": 4})]), 5)

    def test_an_unreadable_seq_never_hands_out_the_id_of_a_dropped_or_archived_pin(self):
        """A pins.seq that holds no number (empty after a full disk, garbled) or is gone while the server runs says
        nothing about the ids handed out, so the next id is past the Trash and the archives too: a live pin with a
        trashed pin's id hides that Trash entry, and the next cleanup deletes it. Each case is a run of its own, which
        knows no number yet."""
        self.put('{"id": 2}\n')
        for text in ("", "\n", "x", None):
            for path, last in ((self.store.files.dropped, 7), (self.state / "pins_260101_000000.jsonl.bak", 9)):
                with self.subTest(seq=text, file=path.name):
                    self.store = replace(self.store, numbers=HighWater())
                    if text is None:
                        self.store.files.seq.unlink()
                    else:
                        self.store.files.seq.write_text(text)
                    path.write_text('{"id": %d}\n' % last)
                    self.assertEqual(self.store.next_id(self.store.read_pins()[0]), last + 1)
                    path.unlink()

    def test_init_seq_replaces_a_seq_that_holds_no_number(self):
        """Startup repairs an empty or garbled pins.seq as it fills a missing one."""
        self.store.files.dropped.write_text('{"id": 5}\n')
        for text in ("", "x"):
            with self.subTest(seq=text):
                self.store.files.seq.write_text(text)
                self.store.init_seq()
                self.assertEqual(self.store.files.seq.read_text(), "5")

    def test_init_seq_raises_a_number_that_is_lower_than_an_id_on_disk(self):
        """A pins.seq whose number is below a live, dropped or archived id (left by a version that counted a garbled
        file as 0) is raised to the largest of them at startup."""
        archive = self.state / "pins_260101_000000.jsonl.bak"
        for path in (self.store.files.pins_jsonl, self.store.files.dropped, archive):
            with self.subTest(file=path.name):
                path.write_text('{"id": 5}\n')
                self.store.files.seq.write_text("3")
                self.store.init_seq()
                self.assertEqual(self.store.files.seq.read_text(), "5")
                path.unlink()

    def test_a_trashed_pin_outlives_the_pins_saved_after_a_seq_that_was_too_low(self):
        """Live #2, #5 in the Trash and a pins.seq of 3: no pin saved after the startup gets the number 5, so upkeep
        does not take the Trash entry for a stale copy of a live pin and delete it."""
        self.put('{"id": 2}\n')
        self.store.files.dropped.write_text('{"id": 5}\n')
        self.store.files.seq.write_text("3")
        self.store.init_seq()
        for _ in range(3):
            self.store.transact(lambda pins: (pins.append(parse_pin({"id": self.store.next_id(pins)})), True))
        self.store.maintain(30, time.time())
        self.assertEqual([p.core.id for p in self.store.read_pins()[0]], [2, 6, 7, 8])
        self.assertEqual(records(self.store.read_dropped()[0]), [{"id": 5}])

    def id_files(self):
        """The files that say which ids were handed out: pins.seq, and the ones read when it holds no number."""
        archive = self.state / "pins_260101_000000.jsonl.bak"
        return self.store.files.seq, self.store.files.pins_jsonl, self.store.files.dropped, archive

    def test_no_id_is_handed_out_while_the_last_one_cannot_be_read(self):
        """A pins.seq that is there but cannot be read, or without one a pin file that cannot be read, leaves the last
        id unknown - only that file may remember a purged pin - so a save fails, names the file and writes nothing."""
        for path in self.id_files():
            with self.subTest(file=path.name):
                path.symlink_to(path.name)  # a loop: there, and every read fails, also for root
                before = {p.name: p.lstat().st_ino for p in self.state.iterdir()}
                with self.assertRaisesRegex(OSError, re.escape(path.name)):
                    self.store.next_id([parse_pin({"id": 4})])
                with self.assertRaises(OSError):
                    self.store.transact(lambda pins: (pins.append(parse_pin({"id": self.store.next_id(pins)})), True))
                self.assertEqual({p.name: p.lstat().st_ino for p in self.state.iterdir()}, before)
                path.unlink()

    def test_startup_leaves_pins_seq_alone_while_the_last_id_cannot_be_read(self):
        """Startup goes on with one warning that names the file it could not read, and replaces nothing: a number
        taken from the other files could be one that was handed out before."""
        for path in self.id_files():
            with self.subTest(file=path.name):
                self.store.files.seq.write_text("3")
                path.unlink(missing_ok=True)
                path.symlink_to(path.name)
                before = {p.name: p.lstat().st_ino for p in self.state.iterdir()}
                with redirect_stderr(io.StringIO()) as output:
                    self.store.init_seq()
                self.assertRegex(output.getvalue(), r"\Awarning: [^\n]*%s[^\n]*\n\Z" % re.escape(str(path)))
                self.assertEqual({p.name: p.lstat().st_ino for p in self.state.iterdir()}, before)
                path.unlink()

    @unittest.skipUnless(Path("/proc/self/mem").exists(), "needs a file that opens and fails at its first read")
    def test_a_read_that_fails_after_the_open_names_the_file_too(self):
        """The system names no file in the error of a failed read (a bad disk); the warning and the refused save do."""
        for path in (self.store.files.seq, self.store.files.dropped):
            with self.subTest(file=path.name):
                path.symlink_to("/proc/self/mem")
                with redirect_stderr(io.StringIO()) as output:
                    self.store.init_seq()
                self.assertIn(str(path), output.getvalue())
                with self.assertRaisesRegex(OSError, re.escape(str(path))) as refused:
                    self.store.next_id([])
                self.assertEqual(refused.exception.errno, errno.EIO)
                path.unlink()

    @unittest.skipIf(os.geteuid() == 0, "root lists a folder whatever its mode")
    def test_a_state_folder_that_cannot_be_listed_hides_no_archive(self):
        """Without the folder's listing the archives are unseen, not absent: no id is handed out from what is left."""
        (self.state / "pins_260101_000000.jsonl.bak").write_text('{"id": 9}\n')
        self.state.chmod(0o300)
        self.addCleanup(self.state.chmod, 0o700)
        with self.assertRaises(PermissionError):
            self.store.next_id([parse_pin({"id": 4})])

    def test_init_seq_takes_the_max_over_live_archived_and_dropped(self):
        """A state directory without pins.seq gets it from the largest id anywhere; a higher number is never lowered."""
        self.put('{"id": 2}\n')
        (self.state / "pins_260101_000000.jsonl.bak").write_text('{"id": 8}\n')
        self.store.files.dropped.write_text('{"id": 5}\n')
        self.store.init_seq()
        self.assertEqual(self.store.files.seq.read_text(), "8")
        self.store.files.seq.write_text("40")
        self.store.init_seq()
        self.assertEqual(self.store.files.seq.read_text(), "40")

    def test_clear_archives_and_keeps_the_seq(self):
        """clear moves pins.jsonl to pins_<time>.jsonl.bak (a second one the same second gets -1), renders an empty
        pins.md and leaves pins.seq alone, so ids keep going up."""
        self.store.transact(lambda pins: (pins.append(parse_pin({"id": self.store.next_id(pins)})), True))
        with mock.patch("time.strftime", return_value="260926_100000"):
            self.assertEqual(self.store.clear(), (1, "pins_260926_100000.jsonl.bak"))
            self.store.transact(self.add(9))
            self.assertEqual(self.store.clear(), (1, "pins_260926_100000-1.jsonl.bak"))
        self.assertFalse(self.store.files.pins_jsonl.exists())
        self.assertEqual(self.store.files.pins_md.read_text(), "")
        self.assertEqual(self.store.next_id([]), 2)

    def test_clear_without_pins_has_no_archive(self):
        """Clearing an empty store archives nothing."""
        self.assertEqual(self.store.clear(), (0, None))

    def test_clear_keeps_live_pins_when_empty_markdown_render_fails(self):
        """A failed empty-list render leaves the live file and work list intact, with no archive."""
        self.store.transact(self.add(1))
        before_pins = self.store.files.pins_jsonl.read_bytes()
        before_md = self.store.files.pins_md.read_bytes()

        def fail_render(_pins):
            """Simulate a renderer defect before clear changes any file."""
            raise RuntimeError("render failed")

        broken = PinStore(self.store.files, self.store.lock, parse_rec, parse_trash, self.sync, fail_render)
        with self.assertRaisesRegex(RuntimeError, "render failed"):
            broken.clear()
        self.assertEqual(self.store.files.pins_jsonl.read_bytes(), before_pins)
        self.assertEqual(self.store.files.pins_md.read_bytes(), before_md)
        self.assertEqual(list(self.state.glob("pins_*.jsonl.bak")), [])


class WriteLinkTest(StoreBase):
    """write_link (spec §2 쓰기): under the pin lock both new texts are prepared, then pairs.json and pins.md are
    replaced in that order; a pins.md failure leaves the new link and says so."""

    LINKS = b'{"format": "limn-pairs/1", "links": {"ms=en": {"linked": false}}}\n'

    def md(self, pins):
        """A pins.md that shows the pins and the link value about to be written."""
        return "link off\n" + render(pins)

    def test_write_link_replaces_pairs_json_then_pins_md(self):
        """pairs.json first, then pins.md drawn from the pins read under the lock."""
        self.put('{"id": 1}\n')
        order = []
        real = store.atomic_write

        def spy(path, text, **how):
            """Records which file was replaced, then replaces it."""
            order.append(path.name)
            real(path, text, **how)

        with mock.patch.object(store, "atomic_write", side_effect=spy):
            self.assertIsNone(self.store.write_link(self.LINKS, None, self.md))
        self.assertEqual(order, ["pairs.json", "pins.md"])
        self.assertEqual(self.store.files.pairs_json.read_bytes(), self.LINKS)
        self.assertEqual(self.store.files.pins_md.read_text(encoding="utf-8"), "link off\n#1\n")

    def test_a_failure_while_preparing_changes_neither_file(self):
        """A renderer that fails writes neither file and leaves no backup."""
        self.store.files.pairs_json.write_bytes(b"old")

        def boom(pins):
            """A renderer that fails."""
            raise RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            self.store.write_link(self.LINKS, b"old", boom)
        self.assertEqual(self.store.files.pairs_json.read_bytes(), b"old")
        self.assertFalse(self.store.files.pins_md.exists())
        self.assertEqual(sorted(p.name for p in self.state.iterdir()), ["pairs.json"])

    def test_a_pins_md_failure_leaves_the_new_link_and_says_so(self):
        """When pins.md cannot be replaced the new link stands and the answer is PinsMdNotWritten."""
        real = store.atomic_write

        def fail_md(path, text, **how):
            """Replaces pairs.json; refuses pins.md."""
            if path.name == "pins.md":
                raise OSError("disk full")
            real(path, text, **how)

        with mock.patch.object(store, "atomic_write", side_effect=fail_md):
            answer = self.store.write_link(self.LINKS, None, self.md)
        self.assertIsInstance(answer, store.PinsMdNotWritten)
        self.assertIn("disk full", answer.error)
        self.assertEqual(self.store.files.pairs_json.read_bytes(), self.LINKS)
        self.assertFalse(self.store.files.pins_md.exists())

    def test_the_original_bytes_of_a_damaged_file_are_kept_as_a_bak(self):
        """With backup the damaged bytes are kept as pairs.json.corrupt-<when>.bak before pairs.json is replaced."""
        self.store.files.pairs_json.write_bytes(b"\xffnot json")
        self.store.write_link(self.LINKS, b"\xffnot json", self.md)
        baks = [p for p in self.state.iterdir() if p.name.startswith("pairs.json.corrupt-")]
        self.assertEqual(len(baks), 1)
        self.assertTrue(baks[0].name.endswith(".bak"))
        self.assertEqual(baks[0].read_bytes(), b"\xffnot json")
        self.assertEqual(self.store.files.pairs_json.read_bytes(), self.LINKS)

    def test_write_link_is_fenced_when_the_run_stops(self):
        """After RuntimeResources.stop() holds the pin lock, a link write from another thread waits and writes
        nothing, as every pin write does."""
        rt = ps.new_runtime(None)
        folder = self.state / "held"
        folder.mkdir()
        rt.folder_holds.append(files.hold_exclusively(folder / ".serve.lock"))
        fenced = PinStore(self.store.files, rt.pin_lock, parse_rec, parse_trash, self.sync, render)
        rt.stop(timeout=1.0)
        done = threading.Event()
        thread = threading.Thread(
            target=lambda: (fenced.write_link(self.LINKS, None, self.md), done.set()), daemon=True
        )
        thread.start()
        self.assertFalse(done.wait(0.3))
        self.assertFalse(self.store.files.pairs_json.exists())
        self.assertFalse(self.store.files.pins_md.exists())


class HelperTest(unittest.TestCase):
    """The stored line format."""

    def test_dump_jsonl_keeps_non_ascii_and_ends_each_line(self):
        """Each record is one compact JSON line with non-ASCII kept as is."""
        self.assertEqual(dump_jsonl([{"id": 1, "note": "고쳐"}, {"id": 2}]), '{"id": 1, "note": "고쳐"}\n{"id": 2}\n')


# ---------------------------------------------------------------- through server.py's wiring
#
# The store under the running server's add, edit, clear and Trash. These classes load server.py (helpers.ps) and drive
# the module through its bindings; the tests above call the module on its own.


class Store(Base):
    """The server store keeps concurrent writes, malformed lines, and legacy pins safe."""

    def test_concurrent_adds_all_kept(self):
        """Thirty simultaneous adds retain thirty distinct ids and records under the store lock."""
        ids, errs = [], []

        def go(i):
            try:
                ids.append(self.add(note="c%d" % i))
            except Exception as e:  # noqa: BLE001
                errs.append(e)

        ts = [threading.Thread(target=go, args=(i,)) for i in range(30)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(errs, [])
        self.assertEqual(len(set(ids)), 30)
        self.assertEqual(len(ps.APP.snapshot_pins()), 30)

    def test_bad_record_is_quarantined_not_500(self):
        """A malformed stored pin is skipped and its original bytes survive the next transaction's rewrite."""
        self.add()
        with open(ps.APP.C.pins_jsonl, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"id": 900, "file": str(self.main), "lo": "5", "hi": None}) + "\n")
            fh.write(json.dumps({"id": 950, "lo": 3, "hi": 3}) + "\n")
        original = ps.APP.C.pins_jsonl.read_bytes()
        self.assertEqual([p.core.id for p in ps.APP.snapshot_pins()], [1])
        nid = self.add()
        self.assertEqual(nid, 2)
        backups = list(ps.APP.C.state.glob("pins.jsonl.corrupt-*.bak"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), original)

    def test_a_line_separator_in_what_people_write_keeps_the_pin(self):
        """A note, a reply and a close reason holding U+2028, U+2029 or U+0085 are stored and shown as written, and the
        writes after them leave no backup of a broken file. A reply is enough to lose somebody else's pin otherwise."""
        for mark in LINE_SEPARATORS:
            with self.subTest(mark="U+%04X" % ord(mark)):
                text = "see the paragraph%sbelow" % mark
                noted, answered = self.add(note=text), self.add(note="an ordinary request")
                acting = partial(post_authority, ps.APP.pin_lifecycle.context().store, LOCAL_ACTOR, target=answered)
                ps.APP.pin_lifecycle.reply_pin(answered, text, acting("reply"))
                ps.APP.pin_lifecycle.close_pin(answered, acting("close"), CloseRequest(reply=text))
                self.add(note="the next write")
                pins = {r["id"]: r for r in records(ps.APP.snapshot_pins())}
                self.assertEqual(pins[noted]["note"], text)
                self.assertEqual(pins[answered]["thread"][0]["text"], text)
                self.assertEqual(pins[answered]["close_reply"], text)
        self.assertEqual(list(ps.APP.C.state.glob("*.corrupt-*.bak")), [])

    def test_mistyped_fields_are_quarantined(self):
        """Invalid optional and required field types are skipped with the original file backed up."""
        self.add()
        good = {"file": str(self.main), "lo": 4, "hi": 4}
        bad = [
            dict(good, id=960, file="main.tex"),  # relative path
            dict(good, id=961, author="str"),
            dict(good, id=962, frac="bad"),
            dict(good, id=963, edited_by=5),
            dict(good, id=964, rev="x"),
            dict(good, id=965, synced_at="x"),
            dict(good, id=966, edited_at=5),
            dict(good, id=967, done="yes"),
            dict(good, id=968, frac=[0, 0, 1]),
            dict(good, id=969, author={"name": 3}),
        ]
        with open(ps.APP.C.pins_jsonl, "a", encoding="utf-8") as fh:
            for r in bad:
                fh.write(json.dumps(r) + "\n")
        os.utime(self.main, (time.time() + 5, time.time() + 5))  # so sync_all compares synced_at
        self.assertEqual([p.core.id for p in ps.APP.snapshot_pins()], [1])
        ps.APP.pin_store().transact(lambda pins: (None, True))
        self.assertEqual(len(list(ps.APP.C.state.glob("pins.jsonl.corrupt-*.bak"))), 1)

    def test_out_of_tree_file_is_not_read(self):
        """Editing a pin outside the manuscript refuses access without leaking its file content."""
        outside = Path(self.tmp.name) / "outside.tex"
        outside.write_text("line one outsidesecret\nline two\n", encoding="utf-8")
        with open(ps.APP.C.pins_jsonl, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"id": 970, "file": str(outside), "lo": 1, "hi": 1, "anchor": {}}) + "\n")
        self.assertEqual(edit_pin(970, {"lo": 1, "hi": 2, "base_rev": 0}, dict(LOCAL_ACTOR)), PinOutsideTree())
        self.assertNotIn("outsidesecret", json.dumps(records(ps.APP.snapshot_pins())))

    def test_lines_edit_drops_via_score(self):
        pid = add_pin(
            {"file": str(self.main), "lo": 4, "hi": 5, "page": 1, "via": "synctex", "score": 0.74}, dict(LOCAL_ACTOR)
        ).record["id"]
        p = record_of(edit_pin(pid, {"lo": 4, "hi": 6, "scope": "lines", "base_rev": 0}, dict(LOCAL_ACTOR)))
        self.assertNotIn("via", p)
        self.assertNotIn("score", p)

    def test_a_pin_keeps_a_map_picks_fill_and_rival_until_its_range_moves(self):
        """fill and rival are stored with the score and come back on the pin; a lines edit that moves the range forgets them
        with via and score, as the range is no longer what the pick found."""
        pid = add_pin(
            {
                "file": str(self.main),
                "lo": 4,
                "hi": 5,
                "page": 1,
                "via": "map",
                "score": 0.8,
                "fill": 0.97,
                "rival": False,
            },
            dict(LOCAL_ACTOR),
        ).record["id"]
        pin = next(r for r in records(ps.APP.snapshot_pins()) if r["id"] == pid)
        self.assertEqual((pin["score"], pin["fill"], pin["rival"]), (0.8, 0.97, False))
        p = record_of(edit_pin(pid, {"lo": 4, "hi": 6, "scope": "lines", "base_rev": 0}, dict(LOCAL_ACTOR)))
        for gone in ("via", "score", "fill", "rival"):
            self.assertNotIn(gone, p)

    def test_stale_term_in_pins_md(self):
        """Independent upkeep persists lost anchors and renders their warning in Markdown."""
        pid = self.add(8, 9)
        self.main.write_text(
            TEX.replace("Body line seven betaunique.", "rewritten").replace(
                "Body line eight gammaunique.", "rewritten2"
            ),
            encoding="utf-8",
        )
        os.utime(self.main, (time.time() + 5, time.time() + 5))
        ps.APP.assembly.pins.startup.maintain()
        self.assertTrue(self.pin(pid).get("stale"))
        md = ps.APP.C.pins_md.read_text(encoding="utf-8")
        self.assertIn("%d · 위치 잃음" % pid, md)  # "위치 잃음" is spelled out in the number column (formerly ⚠)
        self.assertIn("'위치 잃음' = 위치를 되찾지 못함", md)  # the legend line
        self.assertNotIn("원문에서 사라짐", md)

    def test_render_failure_does_not_commit(self):
        """An in-memory pins.md render error leaves the live JSONL bytes unchanged."""
        self.add()
        before = ps.APP.C.pins_jsonl.read_text()
        with (
            mock.patch.object(ps.APP.pin_markdown, "pins_md_text", side_effect=RuntimeError("boom")),
            self.assertRaises(RuntimeError),
        ):
            self.add(note="x")
        self.assertEqual(ps.APP.C.pins_jsonl.read_text(), before)

    def test_two_clears_same_second_keep_both(self):
        """Archive names remain unique when two clear operations share one timestamp."""
        self.add(note="FIRST")
        ps.APP.pin_trash.clear_pins(
            post_authority(
                ps.APP.pin_trash.context().store, {"login": "local", "name": "Owner"}, "clear", None, role="owner"
            )
        )
        self.add(note="SECOND")
        ps.APP.pin_trash.clear_pins(
            post_authority(
                ps.APP.pin_trash.context().store, {"login": "local", "name": "Owner"}, "clear", None, role="owner"
            )
        )
        baks = list(ps.APP.C.state.glob("pins_*.jsonl.bak"))
        self.assertEqual(len(baks), 2)
        blob = "".join(p.read_text() for p in baks)
        self.assertIn("FIRST", blob)
        self.assertIn("SECOND", blob)

    def test_restore_survives_failed_pins_write(self):
        """A failed live write keeps the Trash copy available for a later restore."""
        pid = self.add()
        ps.APP.pin_trash.drop_pin(pid, post_authority(ps.APP.pin_trash.context().store, dict(LOCAL_ACTOR), "drop", pid))
        # the transaction's own write
        with (
            mock.patch.object(PinStore, "write_prepared", side_effect=OSError("disk full")),
            self.assertRaises(OSError),
        ):
            ps.APP.pin_trash.restore_pin(
                pid, post_authority(ps.APP.pin_trash.context().store, dict(LOCAL_ACTOR), "restore", pid)
            )
        self.assertIn(pid, [r["id"] for r in trash_records()])
        self.assertEqual(
            record_of(
                ps.APP.pin_trash.restore_pin(
                    pid, post_authority(ps.APP.pin_trash.context().store, dict(LOCAL_ACTOR), "restore", pid)
                )
            )["id"],
            pid,
        )
        self.assertEqual(trash_records(), [])

    def test_edit_loc_keeps_page_frac_and_defaults_kind(self):
        pid = add_pin(
            {"file": str(self.main), "lo": 4, "hi": 5, "page": 3, "frac": [0.1, 0.2, 0.3, 0.4]}, dict(LOCAL_ACTOR)
        ).record["id"]
        p = record_of(
            edit_pin(pid, {"loc": {"file": str(self.main), "lo": 8, "hi": 9}, "base_rev": 0}, dict(LOCAL_ACTOR))
        )
        self.assertEqual((p["lo"], p["hi"], p["page"], p["kind"]), (8, 9, 3, "lines"))
        self.assertEqual(p["frac"], [0.1, 0.2, 0.3, 0.4])

    def test_add_pin_stamps_pdf_build(self):
        # design 1: pin the coordinate system frac points into by "which build it was" (pdf_build), not the wall clock.
        pid = self.add()
        self.assertEqual(self.pin(pid)["pdf_build"], document_store.cur_pages(ps.APP.docs[0]).name)

    def test_add_pin_keeps_client_pdf_build(self):
        """A pin keeps the pdf_build the viewer sends; a bad name is refused as bad_pdf_build."""
        # the viewer sends back pdf_build from the pick response as-is (the build on screen at drag time) —
        # a drag made right after a rebuild, before the screen updates, must stay tagged with the old build.
        (ps.APP.C.state / "pages-20260101000000").mkdir()
        (ps.APP.C.state / "pages.cur").write_text("pages-20260101000000")
        pid = add_pin(
            {"file": str(self.main), "lo": 4, "hi": 5, "page": 1, "pdf_build": "pages"}, dict(LOCAL_ACTOR)
        ).record["id"]
        self.assertEqual(self.pin(pid)["pdf_build"], "pages")
        self.assertEqual(
            add_pin({"file": str(self.main), "lo": 4, "hi": 5, "pdf_build": "../pins"}, dict(LOCAL_ACTOR)),
            InputRejected("pdf_build 는 쪽 디렉토리 이름(pages 또는 pages-<시각>)이어야 합니다.", "bad_pdf_build"),
        )

    def _new_build(self, name="pages-20260101000000"):
        (ps.APP.C.state / name).mkdir(exist_ok=True)
        (ps.APP.C.state / "pages.cur").write_text(name)
        return name

    def test_edit_loc_with_new_frac_restamps_pdf_build(self):
        pid = add_pin(
            {"file": str(self.main), "lo": 4, "hi": 5, "page": 1, "frac": [0, 0, 1, 1]}, dict(LOCAL_ACTOR)
        ).record["id"]
        old_build = self.pin(pid)["pdf_build"]
        nb = self._new_build()
        p = record_of(
            edit_pin(
                pid,
                {"loc": {"file": str(self.main), "lo": 4, "hi": 5, "frac": [0.1, 0.1, 0.2, 0.2]}, "base_rev": 0},
                dict(LOCAL_ACTOR),
            )
        )
        self.assertNotEqual(p["pdf_build"], old_build)
        self.assertEqual(p["pdf_build"], nb)

    def test_edit_loc_without_frac_keeps_pdf_build_even_if_sent(self):
        pid = self.add()
        old_build = self.pin(pid)["pdf_build"]
        nb = self._new_build()
        p = record_of(
            edit_pin(
                pid,
                {"loc": {"file": str(self.main), "lo": 8, "hi": 9, "pdf_build": nb}, "base_rev": 0},
                dict(LOCAL_ACTOR),
            )
        )
        self.assertEqual(p["pdf_build"], old_build)

    def test_edit_loc_replaces_legacy_frac_build_field(self):
        pid = self.add()
        rows = records(ps.APP.read_pins()[0])
        rows[0].pop("pdf_build")
        rows[0]["frac_build"] = "pages"
        write_records(rows)
        nb = self._new_build()
        p = record_of(
            edit_pin(
                pid,
                {"loc": {"file": str(self.main), "lo": 4, "hi": 5, "frac": [0, 0, 1, 1]}, "base_rev": 0},
                dict(LOCAL_ACTOR),
            )
        )
        self.assertEqual(p["pdf_build"], nb)
        self.assertNotIn("frac_build", p)

    def test_edit_note_only_does_not_touch_pdf_build(self):
        # bug (must-2, branch a): editing just the note used to bump edited_at to now (old logic), turning off the "estimated" flag.
        pid = self.add()
        old_build = self.pin(pid)["pdf_build"]
        self._new_build()
        p = record_of(edit_pin(pid, {"note": "고친 메모", "base_rev": 0}, dict(LOCAL_ACTOR)))
        self.assertEqual(p["pdf_build"], old_build)

    def test_note_append_does_not_touch_pdf_build(self):
        pid = self.add()
        old_build = self.pin(pid)["pdf_build"]
        self._new_build()
        p = record_of(edit_pin(pid, {"note_append": "덧붙임"}, dict(LOCAL_ACTOR)))
        self.assertEqual(p["pdf_build"], old_build)

    def test_lo_hi_only_edit_does_not_touch_pdf_build(self):
        # moving lo/hi by hand without frac doesn't re-stamp the frac coordinates themselves, so pdf_build stays put too.
        pid = self.add()
        old_build = self.pin(pid)["pdf_build"]
        self._new_build()
        p = record_of(edit_pin(pid, {"lo": 4, "hi": 6, "base_rev": 0}, dict(LOCAL_ACTOR)))
        self.assertEqual(p["pdf_build"], old_build)

    def test_meta_exposes_pages_build(self):
        d = ps.APP.document_views.meta(ps.APP.docs[0], dict(LOCAL_ACTOR), light=True)
        self.assertEqual(d["pages_build"], document_store.cur_pages(ps.APP.docs[0]).name)


class LegacyPinsNotRewritten(Base):
    """A record from before kinds and threads is read as it is: reads (the payload, GET /api/pins, GET /pins.md)
    never rewrite pins.jsonl."""

    def test_legacy_records_are_not_rewritten_by_reads(self):
        """Payload and HTTP reads preserve legacy JSONL bytes and mtime while deriving state."""
        legacy = {
            "id": 7,
            "file": str(self.main),
            "name": "main.tex",
            "lo": 4,
            "hi": 5,
            "page": 1,
            "note": "옛 핀",
            "at": "2026-09-21 20:00:00",
            "done": True,
            "done_at": "2026-09-21 21:00:00",
            "close_reply": "고침",
            "anchor": line_anchors.anchor_of(
                files.tex_lines(files.file_in_tree(str(self.main), self.main.parent, self.main.parent / "state")), 4, 5
            ),
            "synced_at": self.main.stat().st_mtime + 10,
        }
        ps.APP.C.pins_jsonl.write_text(json.dumps(legacy, ensure_ascii=False) + "\n", encoding="utf-8")
        before = ps.APP.C.pins_jsonl.read_bytes()
        mtime = ps.APP.C.pins_jsonl.stat().st_mtime_ns
        rows = ps.APP.pin_listing.pins_payload(ps.APP.snapshot_pins(), True)
        self.talk(req("GET", "/api/pins?all=1"))
        self.talk(req("GET", "/pins.md"))
        self.assertEqual(ps.APP.C.pins_jsonl.read_bytes(), before)
        self.assertEqual(ps.APP.C.pins_jsonl.stat().st_mtime_ns, mtime)
        self.assertEqual(rows[0]["state"], "done")
        self.assertNotIn("thread", rows[0])


class LegacyMentionsNotRewritten(Base):
    """A pin stored without mentions or assignee is read as it is: reads never rewrite pins.jsonl to add them."""

    S = {"login": "bob@example.com", "name": "Bob Park"}

    W = {"login": "wendy@example.com", "name": "Wendy Kim"}

    def setUp(self):
        super().setUp()

    def test_legacy_pins_read_without_rewrite(self):
        """Mention inference on old records remains a read-time view, not a stored migration."""
        ps.APP.people_directory.record(dict(self.S))
        pid = add_pin({"file": str(self.main), "lo": 4, "hi": 5, "note": "@Bob Park 확인 부탁"}, dict(self.W)).record[
            "id"
        ]
        f = ps.APP.C.pins_jsonl
        before = f.read_bytes()
        for _ in range(2):
            ps.APP.pin_listing.pins_payload(ps.APP.snapshot_pins(), True)
            self.talk(req("GET", "/api/pins?all=1"))
            self.talk(req("GET", "/pins.md"))
        self.assertEqual(f.read_bytes(), before)
        self.assertNotIn("assignee", self.pin(pid))


if __name__ == "__main__":
    unittest.main()
