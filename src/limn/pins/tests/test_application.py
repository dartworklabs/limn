"""Public pin read contracts expose projections without models or storage."""

import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from limn.pins import maintenance
from limn.pins.application import PinReadView
from limn.pins.maintenance import PinMaintenance, signature
from limn.pins.model import parse_pin

from helpers import Base, ps


class PinReadViewTests(unittest.TestCase):
    """Consumers receive counts, people facts, and one revision projection."""

    def setUp(self) -> None:
        """Bind three records in different documents and states."""
        head = "a" * 40
        self.head = head
        self.records = [
            {
                "id": 1,
                "doc": "paper",
                "file": "/old/paper/main.tex",
                "lo": 4,
                "hi": 4,
                "author": {"login": "alice@example.com", "name": "Alice"},
                "done_at": "now",
                "changes_at": "now",
                "close_ref": head[:8],
                "changes": [{"file": "/old/paper/main.tex", "lo": 10, "hi": 12}],
            },
            {"id": 2, "doc": "paper", "done": True, "review": True},
            {"id": 3, "doc": "removed"},
            {"id": 4, "doc": "paper", "done": True},
        ]
        pins = [parse_pin(record) for record in self.records]
        self.view = PinReadView(
            _read=lambda: (pins, []),
            _snapshot=lambda: pins,
            _document_key=lambda record: str(record.get("doc") or "paper"),
        )

    def test_counts_and_people_are_plain_read_facts(self) -> None:
        """Document and collaboration consumers do not receive mutable pin values. Every state is counted once: a pin that
        waits for review is not done."""
        counts, other = self.view.counts_by_document({"paper"})

        self.assertEqual((counts, other), ({"paper": 1, "removed": 1}, 1))
        self.assertEqual(self.view.state_counts(), {"n_open": 2, "n_done": 1, "n_review": 1})
        self.assertEqual(self.view.actors()[0]["login"], "alice@example.com")
        self.assertIsNot(self.view.actors()[0], self.records[0])

    def test_revision_projection_resolves_current_paths(self) -> None:
        """The view selects the document's pin and resolves every stored path before crossing."""
        projection = self.view.revision_pin(
            1,
            "paper",
            lambda path: "paper/main.tex" if str(path).startswith("/old/") else None,
        )

        self.assertIsNotNone(projection)
        assert projection is not None
        self.assertEqual(projection.relative_path, "paper/main.tex")
        self.assertEqual(projection.changes, (("paper/main.tex", 10, 12),))
        self.assertIsNone(self.view.revision_pin(1, "other", lambda _path: None))

    def test_people_projection_contains_only_detached_actor_facts(self) -> None:
        """Collaboration cannot observe source paths or mutate nested pin attribution."""
        actors = self.view.actors()[0]
        self.assertEqual(set(actors), {"login", "name"})
        actors["name"] = "Changed"
        self.assertEqual(self.view.actors()[0]["name"], "Alice")

    def test_importing_pin_read_view_does_not_load_http_adapters(self) -> None:
        """The read contract remains importable without initializing pin routes."""
        code = (
            "import sys; from limn.pins.contracts import PinCountQueries; "
            "print(sorted(n for n in sys.modules if n.startswith('limn.pins.') and (n.endswith('.http') or n.endswith('.routes'))))"
        )
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, "[]"), result.stderr)


class MaintenanceBeforeLockTest(Base):
    """A maintenance pass prepares the translation pairs' alignments before it takes the pin lock."""

    def lock_free_elsewhere(self) -> bool:
        """Whether another thread can take this run's pin lock now (and gives it straight back)."""
        free: list[bool] = []

        def attempt() -> None:
            """Try the lock without waiting; release it at once when taken."""
            taken = ps.APP.RT.pin_lock.acquire(blocking=False)
            if taken:
                ps.APP.RT.pin_lock.release()
            free.append(taken)

        thread = threading.Thread(target=attempt)
        thread.start()
        thread.join(5)
        return free == [True]

    def test_before_lock_runs_outside_the_pin_lock(self) -> None:
        """before_lock runs first, with the pin lock free, and the pass then converges; the app wires it to the search
        for files that are gone and the pair service's refresh, which runs also when the search fails; a failing
        before_lock does not stop the pass."""
        steps: list[str] = []
        upkeep = PinMaintenance(
            ps.APP.pin_store, 30, before_lock=lambda: steps.append("free" if self.lock_free_elsewhere() else "held")
        )
        upkeep.run()
        self.assertEqual(steps, ["free"])
        self.assertTrue(ps.APP.C.pins_md.exists())
        assembled = ps.APP.assembly.pins
        wired = assembled.startup.maintain.__self__.before_lock
        commands = assembled.commands
        ran: list[str] = []
        with (
            mock.patch.object(type(commands), "look_for_files", lambda _self: ran.append("files")),
            mock.patch.object(type(commands.pairs), "refresh", lambda _self: ran.append("pairs")),
        ):
            wired()
            self.assertEqual(ran, ["files", "pairs"])
            with (
                mock.patch.object(type(commands), "look_for_files", side_effect=OSError("unavailable")),
                self.assertRaises(OSError),
            ):
                wired()
            self.assertEqual(ran, ["files", "pairs", "pairs"])

        def broken() -> None:
            """A preparation that fails."""
            raise OSError("unavailable")

        (ps.APP.C.pins_md).unlink()
        PinMaintenance(ps.APP.pin_store, 30, before_lock=broken).run()
        self.assertTrue(ps.APP.C.pins_md.exists())

    def test_a_pass_that_is_held_back_does_nothing(self) -> None:
        """No pin and no list is written then; the pass after it does the work."""
        held = [True]
        steps: list[int] = []
        upkeep = PinMaintenance(ps.APP.pin_store, 30, before_lock=lambda: steps.append(1), held_back=lambda: held[0])
        ps.APP.C.pins_md.unlink(missing_ok=True)
        upkeep.run()
        self.assertEqual((steps, ps.APP.C.pins_md.exists()), ([], False))
        held[0] = False
        upkeep.run()
        self.assertEqual((steps, ps.APP.C.pins_md.exists()), ([1], True))

    def test_the_upkeep_of_a_homes_paper_is_held_back_while_its_manuscript_leads_elsewhere(self) -> None:
        """A server of its own follows the link as it always did."""
        assembled = ps.APP.assembly.pins
        held_back, commands = assembled.startup.maintain.__self__.held_back, assembled.commands
        for home, strays in ((None, True), (object(), False), (object(), True)):
            documents = [mock.Mock(strays=lambda strays=strays: strays)]
            with (
                mock.patch.object(commands, "settings", lambda home=home: mock.Mock(home=home)),
                mock.patch.object(commands, "docs", documents),
            ):
                self.assertEqual(held_back(), home is not None and strays)

    def test_due_makes_the_watch_run(self) -> None:
        """With no file changed, the watch runs a pass at its next check once work held back is due (due); the app
        wires due to the pair service's lag_due."""
        runs: list[int] = []
        due = [False]
        upkeep = PinMaintenance(ps.APP.pin_store, 30, before_lock=lambda: runs.append(1), due=lambda: due[0])
        upkeep.run()
        stop = threading.Event()
        with mock.patch.object(maintenance, "CHECK_INTERVAL", 0.01):
            watcher = threading.Thread(target=upkeep.watch, args=(stop, 3600.0))
            watcher.start()
            try:
                time.sleep(0.2)
                self.assertEqual(len(runs), 1)
                due[0] = True
                deadline = time.monotonic() + 5
                while len(runs) < 2 and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertGreaterEqual(len(runs), 2)
            finally:
                stop.set()
                watcher.join(5)
        assembled = ps.APP.assembly.pins
        self.assertEqual(assembled.startup.maintain.__self__.due, assembled.commands.pairs.lag_due)

    def test_a_source_changed_while_before_lock_runs_is_seen_by_the_next_check(self) -> None:
        """A manuscript file edited while before_lock aligns (after it was read, before the pin lock) keeps the stamp
        it had before before_lock, so the next two-second check sees the change and runs a pass - on the first pass
        for the files before_lock reads (before_lock_files), and on later ones for every file the last pass watched."""
        source = self.src / "watched.tex"
        source.write_text("one\n", encoding="utf-8")

        def edit() -> None:
            """The edit lands while before_lock runs."""
            stamp = source.stat().st_mtime + 2
            source.write_text(source.read_text(encoding="utf-8") + "more\n", encoding="utf-8")
            os.utime(source, (stamp, stamp))

        def changed(upkeep: PinMaintenance) -> bool:
            """Whether the watch's next check would run a pass."""
            return any(signature(path) != stamp for path, stamp in upkeep._observed.items())

        later = PinMaintenance(ps.APP.pin_store, 30, lambda: [source])
        later.run()
        self.assertFalse(changed(later))
        later.before_lock = edit
        later.run()
        self.assertTrue(changed(later))
        first = PinMaintenance(
            ps.APP.pin_store, 30, lambda: [source], before_lock=edit, before_lock_files=lambda: [source]
        )
        first.run()
        self.assertTrue(changed(first))

    def test_a_file_before_lock_first_reaches_while_it_runs_is_checked_again(self) -> None:
        """A file before_lock reads for the first time in this pass (a new \\input its alignment reached), and that
        is edited while it reads, was not stamped before before_lock: it gets no baseline, so the next two-second
        check runs a pass and stamps it then."""
        source = self.src / "reached.tex"
        source.write_text("one\n", encoding="utf-8")
        reached: list[Path] = []

        def edit() -> None:
            """before_lock reaches the file, and an edit lands while it reads it."""
            reached.append(source)
            stamp = source.stat().st_mtime + 2
            source.write_text(source.read_text(encoding="utf-8") + "more\n", encoding="utf-8")
            os.utime(source, (stamp, stamp))

        upkeep = PinMaintenance(
            ps.APP.pin_store, 30, lambda: [source], before_lock=edit, before_lock_files=lambda: list(reached)
        )
        upkeep.run()
        self.assertTrue(any(signature(path) != stamp for path, stamp in upkeep._observed.items()))
        upkeep.before_lock = lambda: None
        upkeep.run()
        self.assertFalse(any(signature(path) != stamp for path, stamp in upkeep._observed.items()))

    def test_a_file_before_lock_first_reaches_and_that_is_deleted_while_it_runs_is_checked_again(self) -> None:
        """A file before_lock reads for the first time in this pass, deleted while it reads: its stat now says the
        same as a file never there, yet the alignment read it, so the next two-second check still runs a pass; the
        pass after that stamps it as gone and the checks go quiet."""
        source = self.src / "gone.tex"
        source.write_text("one\n", encoding="utf-8")
        reached: list[Path] = []

        def delete() -> None:
            """before_lock reaches the file, and the file is deleted while it reads."""
            reached.append(source)
            source.unlink()

        upkeep = PinMaintenance(
            ps.APP.pin_store, 30, lambda: [source], before_lock=delete, before_lock_files=lambda: list(reached)
        )
        upkeep.run()
        self.assertTrue(any(signature(path) != stamp for path, stamp in upkeep._observed.items()))
        upkeep.before_lock = lambda: None
        upkeep.run()
        self.assertFalse(any(signature(path) != stamp for path, stamp in upkeep._observed.items()))
