"""Shared pin location plus the PDF selection feature, driven by their arguments (coding rule R5).

Re-sync, estimation and overlaps are pinned through server.py at the end of this file (Anchor, Estimate,
ServerOverlaps); picking and the overlap routes through the handler in test_server.py (OverlapRoutes) and
test_moved_paths.py. The classes above call the
module directly, with no server and no run arguments: it must not read them, and its re-sync and token weights work
on the files and cache they are handed.

Run: uv run pytest -q src/limn/pins/tests/test_locate.py
"""

import ast
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from limn.builds import (
    build_history_store,
    built_source,
    document_store,
    pin_build_queries,
    run as build_run,
    source_mtime_store,
    source_scan_queries,
)
from limn.builds.answer import build_failure_log
from limn.builds.values import BuildFailed, BuildOk, BuildOkWithErrors, BuildUnchanged
from limn.pins.location import (
    estimation,
    http as location_http,
    input as location_input,
    line_diff,
    lookup as locate,
    range as source_range,
    range_choice,
    resolve as pick_resolve,
    source as pick_source,
    synctex_lines,
    tex_words,
)
from limn.pins.location.copies_store import SyncedCopies
from limn.pins.location.line_anchors import anchor_of
from limn.pins.model import parse_pin
from limn.platform.files import ManuscriptFile, ManuscriptReadError
from limn.security.access import LOCAL_ACTOR

from helpers import TEX, Base, add_pin, edit_pin, needs_tex, ps, records, req, write_records
from helpers_folder_names import another_name

LOCATION_MODULES = (
    Path(locate.__file__),
    Path(pick_source.__file__),
    Path(pick_resolve.__file__),
    Path(source_range.__file__),
)
SERVER_GLOBALS = {
    "C",
    "cur_doc",
    "using_doc",
    "DOCS",
    "LEGACY_DOC",
    "BUILD_STATE",
    "BUILD_LOCK",
    "PIN_LOCK",
    "doc_by_key",
    "snapshot_pins",
}


class NoServerState(unittest.TestCase):
    """The location services must not reach the server's run arguments, document list or pins (coding rule R5)."""

    def test_reads_no_server_global(self):
        """No name the server keeps as hidden state appears in the module."""
        for path in LOCATION_MODULES:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
            self.assertEqual(names & SERVER_GLOBALS, set(), path)
            self.assertNotIn("C.", path.read_text(encoding="utf-8"), path)

    def test_never_imports_the_server_or_the_http_layer(self):
        """The server is the composition root and the HTTP layer sits above the services: neither is imported."""
        for path in LOCATION_MODULES:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            modules = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
            modules |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
            self.assertFalse({m for m in modules if m in ("server", "limn.server") or m.startswith("limn.web")}, path)


class SynctexSampling(unittest.TestCase):
    """The subprocess-facing sampler delegates its observed file and line hits to the pure range choice."""

    def test_sampled_box_returns_the_majority_files_range(self):
        """The smallest grid samples four points and ignores one point mapped to another file."""
        pdf = Path("/ms/pages.pdf")
        with mock.patch.object(
            pick_source,
            "synctex_edit",
            side_effect=[("main.tex", 10), ("other.tex", 30), ("main.tex", 12), ("main.tex", 11)],
        ):
            self.assertEqual(pick_source.by_synctex(pdf, 2, 0, 0, 10, 10), ("main.tex", 10, 12))


class SyncAll(unittest.TestCase):
    """sync_all re-matches the open line pins against the files the given locator finds."""

    def setUp(self):
        """A manuscript file whose first line is later pushed down by an insertion."""
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.tex = self.root / "main.tex"
        self.lines = ["alpha one", "beta two", "gamma three"]
        self.tex.write_text("\n".join(self.lines) + "\n", encoding="utf-8")

    def tearDown(self):
        """Removes the manuscript."""
        self.tmp.cleanup()

    def locator(self, r):
        """Places every line pin at main.tex under the root."""
        return locate.locate_file(str(self.tex), None, self.root, self.root / "state", None)

    def test_changed_pins_are_replaced_and_others_kept(self):
        """After an insertion, the open pin follows its anchor (a new pin in its place); done, view-only and
        unlocatable pins are the same objects as before; the result says something changed."""
        rec = {"id": 1, "file": str(self.tex), "lo": 2, "hi": 2, "anchor": anchor_of(self.lines, 2, 2), "synced_at": 0}
        pin = parse_pin(rec)
        done = parse_pin(dict(rec, id=2, done=True))
        region = parse_pin({"id": 3, "pdf": "/ms/figure.pdf", "page": 1, "frac": [0, 0, 0.5, 0.5]})
        pins = [pin, done, region]
        self.tex.write_text("inserted\n" + "\n".join(self.lines) + "\n", encoding="utf-8")
        self.assertTrue(locate.sync_all(pins, self.locator))
        moved = pins[0].record
        self.assertEqual((moved["lo"], moved["sync"], moved["rev"]), (3, "moved +1", 1))
        self.assertIs(pins[1], done)
        self.assertIs(pins[2], region)
        self.assertEqual(pin.record["lo"], 2)  # the old pin is not changed

    def test_nothing_changes_when_the_file_is_not_newer_or_not_found(self):
        """synced_at at the file's mtime: no change; a pin the locator cannot place: skipped."""
        mtime = os.stat(self.tex).st_mtime
        pin = {
            "id": 1,
            "file": str(self.tex),
            "lo": 2,
            "hi": 2,
            "anchor": anchor_of(self.lines, 2, 2),
            "synced_at": mtime,
        }
        pins = [parse_pin(pin)]
        kept = pins[0]
        self.assertFalse(locate.sync_all(pins, self.locator))
        self.assertFalse(locate.sync_all([parse_pin(dict(pin, synced_at=0))], lambda r: None))
        self.assertIs(pins[0], kept)

    def calls_for_an_unchanged_file(self, lines):
        """How many functions run when a pin on the second of that many lines is matched on the file it was synced at."""
        text = ["word %d" % n for n in range(lines)]
        self.tex.write_text("\n".join(text) + "\n", encoding="utf-8")
        mtime = os.stat(self.tex).st_mtime
        place = {"file": str(self.tex), "lo": 2, "hi": 2, "anchor": anchor_of(text, 2, 2), "synced_at": mtime}
        pins, calls = [parse_pin({"id": 1, **place})], []
        sys.setprofile(lambda frame, event, arg: calls.append(event) if event in ("call", "c_call") else None)
        try:
            changed = locate.sync_all(pins, self.locator)
        finally:
            sys.setprofile(None)
        self.assertFalse(changed)
        return len(calls)

    def test_the_lines_of_an_unchanged_file_are_not_taken_one_by_one(self):
        """Every write reads every pinned file again under the pin lock: for a file that is as it was, a hundred times
        the lines are no more work than their reading, so one large file does not hold up every write."""
        few = self.calls_for_an_unchanged_file(50)
        self.assertLess(self.calls_for_an_unchanged_file(5000), few + 50)


def figure(tag):
    """A float figure whose head and tail lines repeat in every figure (the default --float-envs anchor)."""
    return [
        "\\begin{figure}[t]",
        "\\centering",
        "\\includegraphics{figs/%s}" % tag,
        "\\caption{%s.}" % tag,
        "\\end{figure}",
    ]


class SyncAllCopies(unittest.TestCase):
    """sync_all keeps each file's version in the run's copies and follows a pin by a line diff against the version
    it was synced at (ADR-0064 D1); without that version it searches by the anchor (D4)."""

    def setUp(self):
        """Two figures with the same head and tail lines; a pin on the second, synced at the file as written."""
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.tex = self.root / "main.tex"
        # 1 paragraph, 3-7 alpha figure, 9 paragraph, 11-15 beta figure, 17 paragraph
        self.lines = ["Intro."] + [""] + figure("alpha") + ["", "Middle."] + [""] + figure("beta") + ["", "End."]
        self.write(self.lines, 1_000_000.0)
        self.rec = {"id": 1, "file": str(self.tex), "lo": 11, "hi": 15, "anchor": anchor_of(self.lines, 11, 15)}
        self.rec["synced_at"] = os.stat(self.tex).st_mtime

    def tearDown(self):
        """Removes the manuscript."""
        self.tmp.cleanup()

    def write(self, lines, mtime):
        """Writes lines as the manuscript, its mtime set to mtime."""
        self.tex.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.utime(self.tex, (mtime, mtime))

    def locator(self, r):
        """Places every line pin at main.tex under the root."""
        return locate.locate_file(str(self.tex), None, self.root, self.root / "state", None)

    def test_sync_all_follows_by_diff_with_the_run_copies(self):
        """A call at the version the pin was synced at keeps that version; 25 lines inserted above both figures,
        the next call carries the pin onto beta's new lines, though both figures share its anchor."""
        copies = SyncedCopies()
        pins = [parse_pin(self.rec)]
        self.assertFalse(locate.sync_all(pins, self.locator, copies=copies))
        self.write(["Inserted line %d." % i for i in range(25)] + self.lines, 1_000_010.0)
        self.assertTrue(locate.sync_all(pins, self.locator, copies=copies))
        r = pins[0].record
        self.assertEqual((r["lo"], r["hi"], r["sync"], r.get("stale")), (36, 40, "moved +25", None))
        self.assertIsNotNone(copies.get(str(self.tex), 1_000_010.0))

    def test_sync_all_without_copies_searches(self):
        """The same edit with no version kept (a restarted run): two figures fit the anchor and nothing tells them
        apart, so the pin is lost at its old lines rather than put on either."""
        pins = [parse_pin(self.rec)]
        self.assertFalse(locate.sync_all(pins, self.locator, copies=SyncedCopies()))
        self.write(["Inserted line %d." % i for i in range(25)] + self.lines, 1_000_010.0)
        self.assertTrue(locate.sync_all(pins, self.locator, copies=SyncedCopies()))
        r = pins[0].record
        self.assertEqual((r["lo"], r["hi"], r["sync"], r["stale"]), (11, 15, "lost", True))

    def test_the_version_a_dropped_batch_synced_at_is_still_kept(self):
        """A transaction that fails after its re-sync stores nothing: its pins keep the version they were synced at.
        After one more edit that version is the older of the two kept, and the pin still follows by the diff."""
        copies = SyncedCopies()
        stored = [parse_pin(self.rec)]
        locate.sync_all(list(stored), self.locator, copies=copies)
        self.write(["First added line."] + self.lines, 1_000_010.0)
        locate.sync_all(list(stored), self.locator, copies=copies)  # its re-matched pins are dropped
        self.write(["Second added line.", "First added line."] + self.lines, 1_000_020.0)
        self.assertTrue(locate.sync_all(stored, self.locator, copies=copies))
        r = stored[0].record
        self.assertEqual((r["lo"], r["hi"], r["sync"]), (13, 17, "moved +2"))

    def test_the_diff_is_counted_once_per_version(self):
        """Two pins synced at the same version of one file: one line diff serves both."""
        copies = SyncedCopies()
        alpha = dict(self.rec, id=2, lo=3, hi=7, anchor=anchor_of(self.lines, 3, 7))
        pins = [parse_pin(self.rec), parse_pin(alpha)]
        locate.sync_all(pins, self.locator, copies=copies)
        self.write(["Inserted line."] + self.lines, 1_000_010.0)
        with mock.patch.object(line_diff, "paired_lines", wraps=synctex_lines.paired_lines) as diff:
            self.assertTrue(locate.sync_all(pins, self.locator, copies=copies))
        self.assertEqual(diff.call_count, 1)
        self.assertEqual([(p.record["lo"], p.record["hi"]) for p in pins], [(12, 16), (4, 8)])

    def test_a_failed_read_keeps_no_copy(self):
        """A located file that cannot be read discards the call: no version is kept for any file."""
        copies = SyncedCopies()
        pins = [parse_pin(dict(self.rec, synced_at=0))]
        unreadable = mock.patch.object(
            ManuscriptFile, "snapshot_checked", side_effect=ManuscriptReadError("unreadable")
        )
        with unreadable, self.assertRaises(ManuscriptReadError):
            locate.sync_all(pins, self.locator, copies=copies)
        self.assertIsNone(copies.get(str(self.tex), os.stat(self.tex).st_mtime))


class TokenWeights(unittest.TestCase):
    """The token-weight cache weighs rare words and keeps one file's frequencies."""

    def test_rare_tokens_weigh_more_and_common_ones_drop(self):
        """A word on more than 5% of the lines is dropped; a rarer word weighs 1 / (1 + its line count)."""
        lines = ["common word here"] * 30 + ["rareword once"]
        got = dict(pick_source.TokenCache().weights("common rareword", lines, ("f", 1, 1)))
        self.assertEqual(got, {"rareword": 0.5})

    def test_single_line_words_in_a_short_file_keep_their_weight(self):
        """At either side of twenty lines a word on one line survives, and one on two lines still drops."""
        for size in (2, 19, 20):
            with self.subTest(size=size):
                lines = ["common rareword rareword", "common"] + [""] * (size - 2)
                got = dict(pick_source.TokenCache().weights("common rareword", lines, ("f", 1, 1)))
                self.assertEqual(got, {"rareword": 0.5})

    def test_hidden_lines_do_not_change_token_frequencies(self):
        """Skipped text contributes no frequencies, though a decimal anywhere in the original file is present."""
        lines = [
            "common saffron",
            "common",
            r"\iffalse",
            "saffron",
            r"\fi",
            r"\begin{comment}",
            "saffron",
            r"\end{comment}",
            r"\endinput",
            *(["saffron 2.5"] * 40),
        ]
        got = dict(pick_source.TokenCache().weights("common saffron 2.5", lines, ("f", 1, 1)))
        self.assertEqual(got, {"saffron": 0.5, "2.5": 0.5})

    def test_numbers_in_original_comments_remain_eligible_for_synctex(self):
        """A decimal written beside a figure counts as present even if only SyncTeX can use that comment."""
        lines = [r"\caption{Model} % 3.14"]
        got = dict(pick_source.TokenCache().weights("3.14 2.71", lines, ("f", 1, 1)))
        self.assertEqual(got, {"3.14": 1.0})

    def test_cache_is_keyed_by_file_version(self):
        """The same key reuses the first lines' frequencies even when handed other lines; a new key recounts."""
        cache = pick_source.TokenCache()
        first, other = ["alpha beta"] + ["filler"] * 39, ["alpha one", "alpha two"] + ["filler"] * 38
        self.assertEqual(dict(cache.weights("alpha", first, ("f", 1, 1))), {"alpha": 0.5})
        self.assertEqual(dict(cache.weights("alpha", other, ("f", 1, 1))), {"alpha": 0.5})
        self.assertAlmostEqual(dict(cache.weights("alpha", other, ("f", 2, 1)))["alpha"], 1 / 3)


class PrintedInCapitals(unittest.TestCase):
    """A class may print a word in capitals the manuscript writes otherwise (acmart's author names and headings, a
    running head). Such a word the file lacks as printed is weighed as the file writes it."""

    LINES = [r"\title{Quartz Kestrel}", r"\author{Amber Vole}", r"\section{Introduction}"] + ["filler"] * 37

    def weights(self, text, lines=None):
        """TokenCache's weights of text against lines (the fixture by default)."""
        return dict(pick_source.TokenCache().weights(text, self.LINES if lines is None else lines, ("f", 1, 1)))

    def test_a_capitalized_word_the_file_lacks_weighs_as_the_file_writes_it(self):
        """AMBER VOLE printed for \\author{Amber Vole}: each word weighs as the file's spelling, by its own line count."""
        self.assertEqual(self.weights("AMBER VOLE"), {"Amber": 0.5, "Vole": 0.5})

    def test_a_capitalized_word_the_file_holds_as_printed_stays(self):
        """An acronym the file writes in capitals is that word, and its lower-case look-alike elsewhere is not."""
        lines = ["HVAC plant", "the hvac loop"] + ["filler"] * 38
        self.assertEqual(self.weights("HVAC", lines), {"HVAC": 0.5})

    def test_only_a_word_printed_wholly_in_capitals_is_refolded(self):
        """A word printed in mixed case that the file lacks keeps its full weight, as a word of another file would."""
        lines = ["amber light"] + ["filler"] * 39
        self.assertEqual(self.weights("Amber", lines), {"Amber": 1.0})

    def test_a_word_written_in_two_cases_stays_as_printed(self):
        """INTRODUCTION AND OUTLOOK for a heading the file writes Introduction and Outlook and prose that writes them in
        lower case, or SENSOR ARRAY for a heading written in lower case and a sentence that capitalizes it: either
        spelling may be what was printed, and weighed as the wrong one the sentence takes the heading's pin with a full
        score, so the words stay as printed and SyncTeX's line keeps its warning."""
        lines = [r"\section{Introduction and Outlook}", r"\section{Methods}", "This introduction.", "The outlook."]
        lines += ["filler"] * 36
        self.assertEqual(self.weights("INTRODUCTION AND OUTLOOK", lines), {"INTRODUCTION": 1.0, "OUTLOOK": 1.0})
        lines = [r"\section{sensor array}", "", "", "Sensor Array readings were logged."] + ["filler"] * 36
        self.assertEqual(self.weights("SENSOR ARRAY", lines), {"SENSOR": 1.0, "ARRAY": 1.0})

    def test_a_capitalized_word_common_in_any_case_stays_as_printed(self):
        """A word whose spellings are on more than 5% of the lines is left as printed, a word the file lacks: dropped,
        it would leave the drag nothing to weigh and SyncTeX's line no 0% to warn with. The same holds in a short file
        for a name on two lines."""
        lines = ["Energy here", "energy there", "Energy again"] + ["filler"] * 37
        self.assertEqual(self.weights("ENERGY GRID", lines), {"ENERGY": 1.0, "GRID": 1.0})
        short = [r"\author{Amber Vole}", r"\maketitle", "", "By Amber Vole.", r"\end{document}"]
        self.assertEqual(self.weights("AMBER VOLE", short), {"AMBER": 1.0, "VOLE": 1.0})


class Overlaps(unittest.TestCase):
    """Overlaps count each open line pin in the file the locator finds for it now, else its stored file."""

    NEW = Path("/ms/new/main.tex")

    def locator(self, pin):
        """Places pins stored under /old/ at NEW (a moved checkout); every other file cannot be placed."""
        return (
            locate.locate_file(str(self.NEW), None, self.NEW.parent, self.NEW.parent / "state", None)
            if pin.core.place.file.startswith("/old/")
            else None
        )

    def setUp(self):
        """Pin 1 from before the move, pin 2 after it (same lines inside), a done pin and one in another file."""
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.NEW = Path(self.tmp.name) / "main.tex"
        self.NEW.write_text("text", encoding="utf-8")
        self.rows = [
            parse_pin(r)
            for r in (
                {"id": 1, "file": "/old/main.tex", "lo": 3, "hi": 9},
                {"id": 2, "file": str(self.NEW), "lo": 4, "hi": 5},
                {"id": 3, "file": str(self.NEW), "lo": 4, "hi": 5, "done": True},
                {"id": 4, "file": "/elsewhere.tex", "lo": 4, "hi": 5},
            )
        ]

    def test_pins_before_and_after_a_move_are_one_file(self):
        """The moved pin and the new one relate; the done pin has no entry; the other file relates to nothing."""
        self.assertEqual(
            locate.overlaps_by_id(self.rows, self.locator),
            {1: [{"id": 2, "rel": "contains"}], 2: [{"id": 1, "rel": "inside"}], 4: []},
        )

    def test_a_range_is_compared_in_the_located_file(self):
        """A new selection of NEW meets the moved pin and the new one, not the done pin."""
        self.assertEqual(
            locate.overlaps_for_range(str(self.NEW), 4, 5, self.rows, self.locator),
            [{"id": 1, "lo": 3, "hi": 9, "rel": "inside"}, {"id": 2, "lo": 4, "hi": 5, "rel": "equal"}],
        )

    def test_overlaps_api_asks_the_contexts_overlaps(self):
        """GET /api/overlaps' body is {"overlaps": ctx.overlaps(file, lo, hi)} for the parsed range."""
        asked = []

        def overlaps(file, lo, hi):
            """Records the question and answers one overlap."""
            asked.append((file, lo, hi))
            return [{"id": 7, "lo": lo, "hi": hi, "rel": "equal"}]

        rng = type("Range", (), {"file": self.NEW, "lines": ["a"] * 9, "lo": 2, "hi": 3})()
        self.assertEqual(
            source_range.overlaps_api(rng, overlaps), {"overlaps": [{"id": 7, "lo": 2, "hi": 3, "rel": "equal"}]}
        )
        self.assertEqual(asked, [(str(self.NEW), 2, 3)])


class DotPaths(unittest.TestCase):
    """locate_file keeps the tree rule of limn.platform.files.file_in_tree: a path under a dot-named part is not in the tree."""

    def test_a_recorded_path_under_a_dot_folder_is_not_located(self):
        """A stored pin or change path into .git - as recorded, through file_rel, or by the tail guess of a moved
        checkout - is not located, so its lines are never read into a re-sync or a comparison; main.tex still is."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / ".git").mkdir()
            (root / ".git" / "config").write_text("[remote]\n", encoding="utf-8")
            (root / "main.tex").write_text("x\n", encoding="utf-8")
            self.assertIsNone(
                locate.locate_file(str(root / ".git" / "config"), None, root, root.parent / "state", None)
            )
            self.assertIsNone(
                locate.locate_file("/old/place/.git/config", ".git/config", root, root.parent / "state", None)
            )
            self.assertIsNone(locate.locate_file("/old/place/.git/config", None, root, root.parent / "state", None))
            self.assertEqual(
                locate.locate_file("/old/place/main.tex", None, root, root.parent / "state", None).rel, "main.tex"
            )


class StateFolderPaths(unittest.TestCase):
    """locate_file keeps the state-folder part of the tree rule: with --state-dir inside the manuscript, a stored path
    into it is not in the tree."""

    def test_a_recorded_path_in_the_state_folder_is_not_located(self):
        """A pin recorded on audit.jsonl before the rule - as stored, through file_rel, by the tail guess of a moved
        checkout, or through a normal-looking link - is not located, so its lines never reach a re-sync, pins.md or
        a comparison; main.tex still is."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            state = root / "limn-state"
            state.mkdir()
            (state / "audit.jsonl").write_text('{"action": "token_created"}\n', encoding="utf-8")
            (root / "main.tex").write_text("x\n", encoding="utf-8")
            (root / "notes.tex").symlink_to(state / "audit.jsonl")
            self.assertIsNone(locate.locate_file(str(state / "audit.jsonl"), None, root, state, None))
            self.assertIsNone(
                locate.locate_file("/old/place/limn-state/audit.jsonl", "limn-state/audit.jsonl", root, state, None)
            )
            self.assertIsNone(locate.locate_file("/old/place/limn-state/audit.jsonl", None, root, state, None))
            self.assertIsNone(locate.locate_file(str(root / "notes.tex"), None, root, state, None))
            self.assertEqual(locate.locate_file("/old/place/main.tex", None, root, state, None).rel, "main.tex")

    def test_a_recorded_path_that_names_the_state_folder_otherwise_is_not_located(self):
        """The folder under the second name the disk opens it by: neither the pin's file nor its place in the history is
        in the tree."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            state = root / "limn-state"
            state.mkdir()
            (state / "audit.jsonl").write_text('{"action": "token_created"}\n', encoding="utf-8")
            with another_name(state, "Limn-State") as other:
                record = {"file": str(other / "audit.jsonl"), "file_rel": "Limn-State/audit.jsonl"}
                self.assertIsNone(locate.locate_file(record["file"], record["file_rel"], root, state, None))
                self.assertIsNone(locate.recorded_place(record["file"], record, root, state))


# ---------------------------------------------------------------- through server.py's wiring
#
# Anchor re-sync on read and the est judgment of GET /api/pins. These classes load server.py (helpers.ps) and drive
# the module through its bindings; the tests above call the module on its own.


class Anchor(Base):
    """Stored anchors preserve adjacent comments and upgrade older offset-free records."""

    def _shift(self, n):
        """Move the manuscript, then persist the anchor match through independent upkeep."""
        lines = TEX.splitlines()
        lines[3:3] = ["inserted %d" % i for i in range(n)]  # n lines before L4
        time.sleep(0.01)
        self.main.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.utime(self.main, (time.time() + 5, time.time() + 5))
        ps.APP.assembly.pins.startup.maintain()

    def test_trailing_comment_kept(self):
        pid = self.add(8, 10)  # two body lines + a trailing comment
        self._shift(3)
        p = self.pin(pid)
        self.assertEqual((p["lo"], p["hi"], p["sync"]), (11, 13, "moved +3"))

    def test_leading_comment_kept(self):
        pid = self.add(7, 10)  # leading comment + body + trailing comment
        self._shift(3)
        p = self.pin(pid)
        self.assertEqual((p["lo"], p["hi"], p["sync"]), (10, 13, "moved +3"))

    def test_old_anchor_without_offsets(self):
        """An anchor stored without offsets (an older writer's) still follows its lines. The records are hand-edited
        from a writer's read (pin_store()): the edit changes a nested value in place, and a read-only reader's pins
        are shared with every later reader."""
        pid = self.add(8, 9)
        rows = records(ps.APP.pin_store().read_pins()[0])
        for r in rows:
            r["anchor"].pop("head_off")
            r["anchor"].pop("tail_off")
        write_records(rows)
        self._shift(2)
        p = self.pin(pid)
        self.assertEqual((p["lo"], p["hi"]), (10, 11))


class PickOutcomes(Base):
    """pick_resolve.pick returns one value per outcome: a refusal type for each way a selection is not traced, else Picked.
    SyncTeX and pdftotext are stubbed at the module's two subprocess functions; the rest is the server's context."""

    def pick(self, synctex, text):
        """pick on the first document for a box on page 1, SyncTeX answering synctex and pdftotext printing text."""
        D = ps.APP.docs[0]
        request = location_input.PickRequest(D.dir / "pages", 1, (10.0, 20.0, 150.0, 60.0), (600.0, 800.0), None)
        with (
            mock.patch.object(pick_source, "by_synctex", return_value=synctex),
            mock.patch.object(pick_source, "region_text", return_value=text),
        ):
            return pick_resolve.pick(D, request, ps.APP.location_service.context())

    def test_each_refusal_is_its_own_type_with_its_detail(self):
        """A .bbl/.bib, a file outside the tree, an unreadable file and nothing traced are four refusal values."""
        D = ps.APP.docs[0]
        (self.src / "bin.tex").write_bytes(b"\xff\xfe")
        self.assertEqual(self.pick((str(D.build / "refs.bbl"), 1, 1), "x"), pick_resolve.GeneratedFile(".bbl"))
        self.assertEqual(
            self.pick(("/elsewhere/x.tex", 3, 3), "x"), pick_resolve.SynctexOutside(Path("/elsewhere/x.tex"))
        )
        self.assertEqual(
            self.pick((str(D.build / "bin.tex"), 1, 1), "x"), pick_resolve.SourceUnreadable(self.src / "bin.tex")
        )
        self.assertEqual(self.pick(None, ""), pick_resolve.NoSourceHere())

    def test_a_refusal_synctex_decides_alone_runs_no_pdftotext(self):
        """A SyncTeX answer in a generated file or in a file outside the tree is refused on that answer alone: the
        region's printed text is not read (#612 - GET /api/pair-place asks up to nine points, and a point over the
        bibliography ran pdftotext twice at each of them)."""
        D = ps.APP.docs[0]
        request = location_input.PickRequest(D.dir / "pages", 1, (10.0, 20.0, 10.0, 20.0), (600.0, 800.0), None)
        for synctex, refusal in (
            ((str(D.build / "refs.bbl"), 1, 1), pick_resolve.GeneratedFile(".bbl")),
            ((str(D.build / "paper.ind"), 1, 1), pick_resolve.GeneratedIndex()),
            (("/elsewhere/x.tex", 3, 3), pick_resolve.SynctexOutside(Path("/elsewhere/x.tex"))),
        ):
            with (
                self.subTest(refusal=refusal),
                mock.patch.object(pick_source, "by_synctex", return_value=synctex),
                mock.patch.object(pick_source, "region_text", side_effect=AssertionError("pdftotext must not run")),
            ):
                self.assertEqual(pick_resolve.pick(D, request, ps.APP.location_service.context()), refusal)

    def test_a_file_saved_while_the_region_is_read_is_weighed_as_saved(self):
        """The region's printed text is read before the file's lines: a manuscript saved while pdftotext runs is
        weighed as saved, its lines and the identity the token cache keeps their weights under both read after the
        save. Read the other way round, the lines from before the save were weighed - and kept under the saved file's
        identity for the drags after it."""
        D = ps.APP.docs[0]
        phrase = "zygomorphic quartzite lanterns"

        def saved(*_args):
            """pdftotext's run, during which the file is saved with one more line holding phrase."""
            D.main.write_text(D.main.read_text(encoding="utf-8") + phrase + "\n", encoding="utf-8")
            return phrase

        request = location_input.PickRequest(D.dir / "pages", 1, (10.0, 20.0, 150.0, 60.0), (600.0, 800.0), None)
        with (
            mock.patch.object(pick_source, "by_synctex", return_value=None),
            mock.patch.object(pick_source, "region_text", side_effect=saved),
        ):
            picked = pick_resolve.pick(D, request, ps.APP.location_service.context())
        line = D.main.read_text(encoding="utf-8").splitlines().index(phrase) + 1
        self.assertIsInstance(picked, pick_resolve.Picked)
        assert isinstance(picked, pick_resolve.Picked)
        self.assertEqual((picked.file, picked.traced.raw_lo, picked.traced.raw_hi), (D.main, line, line))

    def test_known_build_outputs_point_to_their_editable_inputs(self):
        """The same suffix outside the build, under a relative SyncTeX name or in an editable source file has different
        provenance."""
        build = ps.APP.docs[0].build
        for name, hint in (
            (str(build / "paper.ind"), r"\index"),
            (str(build / ".aux" / "paper.ind"), r"\index"),
            (str(build / "paper.gls"), "용어"),
            (str(build / "paper.acr"), "용어"),
            (str(build / "paper.nls"), "용어"),
            (str(build / "_minted" / "hash.highlight.minted"), "코드"),
            (str(build / "_minted-paper" / "hash.pygtex"), "코드"),
            (str(build / "_minted" / "listing.tex"), "코드"),
        ):
            with self.subTest(name=name):
                body = location_http.pick_answer(self.pick((name, 1, 1), "x"))
                self.assertEqual(body.get("reason"), "generated_file")
                self.assertIn(hint, body["error"])
        self.assertIsInstance(self.pick(("/elsewhere/paper.ind", 1, 1), "x"), pick_resolve.SynctexOutside)
        self.assertIsInstance(self.pick(("./aux/paper.ind", 1, 1), "x"), pick_resolve.SynctexOutside)
        (self.src / "paper.ind").write_text("Editable entry.\n")
        (self.src / "_minted").mkdir()
        (self.src / "_minted" / "listing.tex").write_text("Editable listing.\n")
        self.assertIsInstance(self.pick((str(build / "paper.ind"), 1, 1), "Editable entry."), pick_resolve.Picked)
        self.assertIsInstance(
            self.pick((str(build / "_minted" / "listing.tex"), 1, 1), "Editable listing."), pick_resolve.Picked
        )

    def test_a_bibtex_file_is_refused_by_its_suffix_wherever_synctex_names_it(self):
        """A .bbl or .bib is refused before the tree is asked: a moved state folder, a relative name or a dot folder
        of the build copy still answers generated_file, not synctex_outside."""
        build = ps.APP.docs[0].build
        for name, suffix in (
            ("/old/state/build/book.bbl", ".bbl"),
            ("./book.bib", ".bib"),
            (str(build / ".aux" / "book.bbl"), ".bbl"),
            (str(build / "aux" / "book.bbl"), ".bbl"),
        ):
            with self.subTest(name=name):
                self.assertEqual(self.pick((name, 1, 1), "x"), pick_resolve.GeneratedFile(suffix))

    def keep_built(self):
        """The build on screen read main.tex as it is now (its source record), so SyncTeX's numbers are today's."""
        pages = ps.APP.docs[0].dir / "pages"
        pages.mkdir(parents=True, exist_ok=True)
        record = {"main.tex": self.main.read_text(encoding="utf-8").splitlines()}
        (pages / built_source.SOURCE_NAME).write_text(built_source.encode(record), encoding="utf-8")

    def test_biblatex_entries_are_pinned_to_their_print_command(self):
        """biblatex leaves no .bbl in SyncTeX: its entries are numbered with the print command, or with the line TeX read
        while the command looked for its option. Either way the entry is answered as the print command's line, with or
        without the build's source record, so a reviewer can still leave a note on an entry; the pin's quote names the
        entry. A different command on the next line (\\printindex) prints, and is its own line."""
        name = str(ps.APP.docs[0].build / "main.tex")
        for command, after, at_after in (
            (r"\printbibliography", r"\end{document}", 2),
            (r"\printbibliography[heading=none]", r"\printindex", 3),
            (r"\bibbysection", r"\end{refsection}", 2),
        ):
            with self.subTest(command=command, after=after):
                self.main.write_text("Copper marmot spectra.\n" + command + "\n" + after + "\n")
                self.keep_built()
                for kept in (True, False):
                    if not kept:
                        (ps.APP.docs[0].dir / "pages" / built_source.SOURCE_NAME).unlink()
                    for line, want in ((2, 2), (3, at_after)):
                        got = self.pick((name, line, line), "Sherman tracer gas techniques for measuring ventilation")
                        assert isinstance(got, pick_resolve.Picked), (kept, line, got)
                        self.assertEqual((got.traced.raw_lo, got.traced.raw_hi), (want, want), (kept, line))

    def test_prose_repeating_an_entry_does_not_take_its_pin(self):
        """A sentence that repeats an entry's words does not take the pin from the print command or the textless lines
        after it, nor lend it a score from its paragraph or the line next to it: the pin is the command's line, which
        holds none of the words, and the answer says so."""
        name = str(ps.APP.docs[0].build / "main.tex")
        for gap in ("\n", ""):
            for command in (
                r"\printbibliography",
                r"  \printbibliography [heading=none, title={Works [cited]}] % References",
                "\\printbibliography\n  [heading=none]",
                "\\printbibliography\n% Options below.\n[heading=none]",
                r"\printshorthands",
                r"\bibbysection",
            ):
                self.main.write_text(
                    "Copper marmot spectra.\n" + gap + command + "\n\n% Close later.\n\\end{document}\n"
                )
                top = 2 + len(gap)
                bottom = top + command.count("\n")
                end = bottom + 3
                for lo, hi in ((top, top), (bottom, bottom), (end, end), (top, end)):
                    with self.subTest(gap=gap, command=command, lo=lo, hi=hi):
                        got = self.pick((name, lo, hi), "marmot spectra")
                        assert isinstance(got, pick_resolve.Picked), got
                        traced = got.traced
                        self.assertEqual((traced.via, traced.raw_lo, traced.lo, traced.hi), ("synctex", top, top, top))
                        self.assertEqual((traced.score, traced.weak), (0.0, True))

    def test_an_entry_in_a_refcontext_is_pinned_to_its_print_command(self):
        """biblatex's refcontext environment prints nothing when it closes, so SyncTeX naming its \\end line still
        means the print command above it, not a sentence that repeats the entry."""
        name = str(ps.APP.docs[0].build / "main.tex")
        self.main.write_text(
            "Copper marmot spectra.\n\n\\begin{refcontext}[sorting=nyt]\n\\printbibliography\n\\end{refcontext}\n"
        )
        got = self.pick((name, 5, 5), "marmot spectra")
        assert isinstance(got, pick_resolve.Picked), got
        self.assertEqual((got.traced.via, got.traced.raw_lo, got.traced.lo, got.traced.hi), ("synctex", 4, 4, 4))

    def test_a_label_left_between_deleted_print_commands_is_no_source(self):
        """A drag across entries of two print commands keeps both; once the checkout deletes both, the \\label that sat
        between them survives the carry but prints no entry."""
        name = str(ps.APP.docs[0].build / "main.tex")
        self.main.write_text(
            "Copper marmot spectra.\n\n\\printbibliography[keyword=a]\n\\label{middle}\n"
            "\\printbibliography[keyword=b]\n\\end{document}\n"
        )
        self.keep_built()
        got = self.pick((name, 3, 5), "marmot spectra")
        assert isinstance(got, pick_resolve.Picked), got
        self.assertEqual((got.traced.via, got.traced.raw_lo), ("synctex", 3))
        self.main.write_text("Copper marmot spectra.\n\n\\label{middle}\n\\end{document}\n")
        self.assertEqual(self.pick((name, 3, 5), "marmot spectra"), pick_resolve.NoSourceHere())

    def test_a_print_command_that_outlives_its_neighbour_keeps_the_pick(self):
        """Deleting one of two print commands a drag spans leaves the other as the answer, alone; a command above the
        carried lines, or one inserted since the build even between the two and even as a copy of one of them, printed
        other entries and does not take them. A \\label inserted between the two prints nothing and changes nothing."""
        name = str(ps.APP.docs[0].build / "main.tex")
        first, second = "\\printbibliography[keyword=a]\n", "\\printbibliography[keyword=b]\n"
        self.main.write_text("Copper marmot spectra.\n\n" + first + "\\label{middle}\n" + second + "\\end{document}\n")
        self.keep_built()
        unchanged = self.pick((name, 3, 5), "marmot spectra")
        assert isinstance(unchanged, pick_resolve.Picked), unchanged
        for kept, line in ((first + "\\label{middle}\n", 3), ("\\label{middle}\n" + second, 4)):
            with self.subTest(line=line):
                self.main.write_text("Copper marmot spectra.\n\n" + kept + "\\end{document}\n")
                got = self.pick((name, 3, 5), "marmot spectra")
                assert isinstance(got, pick_resolve.Picked), got
                self.assertEqual((got.traced.via, got.traced.raw_lo, got.traced.raw_hi), ("synctex", line, line))
        inserted = "\\printbibliography[keyword=c]\n"
        for now in (
            "Copper marmot spectra.\n" + inserted + "\n\\label{middle}\n",
            "Copper marmot spectra.\n" + second + "\n\\label{middle}\n",
            "Copper marmot spectra.\n\n\\label{middle}\n" + inserted + second,
            "Copper marmot spectra.\n\n" + first + inserted + "\\label{middle}\n",
            "Copper marmot spectra.\n\n" + first + inserted + second,
            "Copper marmot spectra.\n\n" + first + "\\label{middle}\n" + first + second,
            "Copper marmot spectra.\n\n" + first + first + "\\label{middle}\n",
        ):
            with self.subTest(now=now):
                self.main.write_text(now + "\\end{document}\n")
                self.assertEqual(self.pick((name, 3, 5), "marmot spectra"), pick_resolve.NoSourceHere())
        self.main.write_text(
            "Copper marmot spectra.\n\n" + first + "\\label{middle}\n\\label{more}\n" + second + "\\end{document}\n"
        )
        got = self.pick((name, 3, 5), "marmot spectra")
        assert isinstance(got, pick_resolve.Picked), got
        self.assertEqual((got.traced.via, got.traced.raw_lo), ("synctex", 3))
        self.assertEqual(
            (got.traced.raw_hi, got.traced.lo, got.traced.hi), (unchanged.traced.raw_hi, 3, unchanged.traced.hi)
        )

    def test_edited_comments_around_a_repeated_option_keep_the_pick(self):
        """The print command's lines are recognized by their code, not by the line diff: the diff can miss an option
        line repeated all over a long file, and edited comments around it change nothing printed."""
        name = str(ps.APP.docs[0].build / "main.tex")
        option = "[heading=none]\n"
        commands = (
            "\\printbibliography[keyword=a]\n\\printbibliography\n% before option\n"
            + option
            + "% after option\n\\printbibliography[keyword=b]\n"
        )
        appendix = "".join(f"% Bibliography {i}\n\\printbibliography\n{option}\n" for i in range(5))
        filler = "".join(f"% Manuscript line {i}\n" for i in range(200))
        built = (
            "% original introduction\nCopper marmot spectra.\n\n" + commands + filler + appendix + "% original ending\n"
        )
        self.main.write_text(built)
        self.keep_built()
        now = built.replace("% original", "% revised").replace("% before", "% edited before")
        now = now.replace("% after", "% edited after")
        self.main.write_text(now)
        got = self.pick((name, 4, 9), "marmot spectra")
        assert isinstance(got, pick_resolve.Picked), got
        self.assertEqual((got.traced.via, got.traced.raw_lo), ("synctex", 7))

    def test_an_option_that_moved_to_another_print_command_takes_no_pin(self):
        """Each print command is matched whole, with the option TeX reads from its next line: one whose option now
        belongs to another command, whose next-line option below the drag's lines changed, or an unfiltered one inserted
        where the build's had its option on the next line, prints other entries."""
        name = str(ps.APP.docs[0].build / "main.tex")
        self.main.write_text(
            "Copper marmot spectra.\n\n\\printshorthands\n[keyword=a]\n\\label{middle}\n\\printbibliography\n\n"
            "\\end{document}\n"
        )
        self.keep_built()
        self.main.write_text(
            "Copper marmot spectra.\n\n\\label{middle}\n\\printbibliography\n[keyword=a]\n\\end{document}\n"
        )
        self.assertEqual(self.pick((name, 3, 6), "marmot spectra"), pick_resolve.NoSourceHere())
        self.main.write_text(
            "Copper marmot spectra.\n\n\\printbibliography[keyword=a]\n\\label{middle}\n\\printbibliography\n"
            "% option\n[keyword=b]\n\\end{document}\n"
        )
        self.keep_built()
        for option, picked in (("[keyword=b]", True), ("[keyword=b]\\relax", True), ("[keyword=c]", False)):
            with self.subTest(option=option):
                self.main.write_text(
                    "Copper marmot spectra.\n\n\\label{middle}\n\\printbibliography\n% option, edited\n"
                    + option
                    + "\n\\end{document}\n"
                )
                got = self.pick((name, 3, 5), "marmot spectra")
                if picked:
                    assert isinstance(got, pick_resolve.Picked), got
                    self.assertEqual((got.traced.via, got.traced.raw_lo), ("synctex", 4))
                else:
                    self.assertEqual(got, pick_resolve.NoSourceHere())
        filtered = "Copper marmot spectra.\n\n\\printbibliography\n[keyword=a]\n"
        self.main.write_text(filtered + "\\printbibliography[keyword=b]\n\\end{document}\n")
        self.keep_built()
        for inserted in ("\\printbibliography\n", "\\printbibliography % unfiltered\n"):
            with self.subTest(inserted=inserted):
                self.main.write_text(filtered + inserted + "\\printbibliography[keyword=b]\n\\end{document}\n")
                self.assertEqual(self.pick((name, 3, 5), "marmot spectra"), pick_resolve.NoSourceHere())

    def test_an_entry_whose_print_command_was_since_removed_has_no_source(self):
        """The print command is recognized in the lines the viewed PDF was built from: once the checkout drops it, the
        entry has no line to go to - not the prose that repeats its words, nor the line TeX read after the command -
        and a kept command is followed to where it moved."""
        name = str(ps.APP.docs[0].build / "main.tex")
        self.main.write_text("Copper marmot spectra.\n\n\\printbibliography\n\n\\end{document}\n")
        self.keep_built()
        self.main.write_text("Inserted paragraph.\n\nCopper marmot spectra.\n\n\\end{document}\n")
        for line in (3, 4, 5):
            with self.subTest(line=line):
                self.assertEqual(self.pick((name, line, line), "marmot spectra"), pick_resolve.NoSourceHere())
        self.main.write_text("Inserted paragraph.\n\nCopper marmot spectra.\n\n\\printbibliography\n\\end{document}\n")
        for line in (3, 4, 5):
            with self.subTest(kept=line):
                got = self.pick((name, line, line), "marmot spectra")
                assert isinstance(got, pick_resolve.Picked), got
                self.assertEqual((got.traced.via, got.traced.raw_lo, got.traced.raw_hi), ("synctex", 5, 5))

    def test_prose_and_other_commands_are_picked_around_a_bibliography(self):
        """An appendix, headings, an environment's end and a different print command end the bibliography's textless
        lines: there the text path competes as anywhere else."""
        name = str(ps.APP.docs[0].build / "main.tex")
        self.main.write_text(
            "Copper marmot spectra.\n"
            "\\printbibliography\n"
            "\\appendix\n"
            "\\section{Copper marmot spectra}\n"
            "Copper marmot spectra again.\n"
            "\\end{document}\n"
        )
        for lo, hi, via, raw in (
            (1, 1, "synctex", 1),
            (4, 4, "synctex", 4),
            (5, 5, "synctex", 5),
            (2, 4, "synctex", 4),
        ):
            with self.subTest(lo=lo, hi=hi):
                got = self.pick((name, lo, hi), "marmot spectra")
                assert isinstance(got, pick_resolve.Picked), got
                self.assertEqual((got.traced.via, got.traced.raw_lo), (via, raw))
        for command in (
            r"% \printbibliography",
            r"\printbibliographyname",
            "\\printbibliography\n\\printindex",
            "\\printbibliography[heading=none]\n\\end{lastheading}",
            "\\printbibliography[heading=none]\n[heading=none]",
            "\\printbibliography\n\n[heading=none]",
        ):
            with self.subTest(command=command):
                self.main.write_text("Copper marmot spectra.\n\n" + command + "\n")
                line = 3 + command.count("\n")
                got = self.pick((name, line, line), "marmot spectra")
                assert isinstance(got, pick_resolve.Picked), got
                self.assertEqual((got.traced.via, got.traced.raw_lo), ("text", 1))
        for command in (
            r"\printbibheading[title={Copper marmot spectra}]",
            r"\printbibliography Copper marmot spectra.",
        ):
            with self.subTest(command=command):
                self.main.write_text("Copper marmot spectra.\n" + command + "\n")
                got = self.pick((name, 2, 2), "marmot spectra")
                assert isinstance(got, pick_resolve.Picked), got
                self.assertEqual((got.traced.via, got.traced.raw_lo, got.traced.weak), ("synctex", 2, False))

    def test_a_traced_selection_carries_its_range_and_build_facts(self):
        """SyncTeX's line in the build copy is traced back to the checkout; the facts the answer needs are values."""
        got = self.pick((str(ps.APP.docs[0].build / "main.tex"), 8, 8), "Body line seven betaunique.")
        self.assertIsInstance(got, pick_resolve.Picked)
        self.assertEqual(
            (got.file, got.page, got.traced.via, got.traced.lo, got.traced.hi), (self.main, 1, "synctex", 8, 9)
        )
        self.assertEqual(
            (got.n_lines, got.quote, got.pdf_build, got.building), (20, "Body line seven betaunique.", "pages", False)
        )

    def test_a_long_selection_is_quoted_to_160_characters_with_an_ellipsis(self):
        """The dragged text is quoted whitespace-normalized up to 160 characters, a view-only region's length, so the
        composer's one ellipsized line and its tooltip have the whole of a long drag (issue #185); longer is cut with …."""
        text = "Body  line seven\nbetaunique " * 20
        got = self.pick((str(ps.APP.docs[0].build / "main.tex"), 8, 8), text)
        self.assertIsInstance(got, pick_resolve.Picked)
        self.assertEqual(got.quote, " ".join(text.split())[:159] + "…")
        short = self.pick((str(ps.APP.docs[0].build / "main.tex"), 8, 8), "x" * 160)
        self.assertEqual(short.quote, "x" * 160)

    ACMART = (
        "\\documentclass[manuscript,nonacm]{acmart}\n"
        "\\settopmatter{printacmref=false}\n"
        "\\title{Quartz Kestrel}\n"
        "\\author{Amber Vole}\n"
        "\\affiliation{\\institution{Sable Gecko}\\city{Elmwood}\\country{Canada}}\n"
        "\\begin{document}\n"
        "\\begin{abstract}\n"
        "Indigo marmot spectra.\n"
        "\\end{abstract}\n"
        "\\maketitle\n"
        "\n"
        "Magenta otter body.\n"
        "\\end{document}\n"
    )

    def test_an_author_printed_in_capitals_is_picked_at_its_line(self):
        """acmart prints \\author{Amber Vole} as AMBER VOLE, which SyncTeX names by \\maketitle: the author's line is the
        answer, with the drag's words all there, and the quote keeps what was printed."""
        self.main.write_text(self.ACMART)
        got = self.pick((str(ps.APP.docs[0].build / "main.tex"), 10, 10), "AMBER VOLE")
        assert isinstance(got, pick_resolve.Picked), got
        traced = got.traced
        self.assertEqual((traced.via, traced.raw_lo, traced.raw_hi, traced.score), ("text", 4, 4, 1.0))
        self.assertEqual((traced.weak, traced.split, got.quote), (False, None, "AMBER VOLE"))

    def test_an_author_repeated_in_prose_is_picked_at_its_line(self):
        """The same name in a sentence below, which TeX had not read when it printed the title: \\maketitle printed what
        stands above it, and there the name is written once. It is no weak match, however common the name is."""
        prose = self.ACMART.replace("Magenta otter body.", "Magenta otter body by Amber Vole.")
        filler = "\n" + "".join(f"Filler line {n} about walruses.\n" for n in range(40))
        for text in (prose, prose.replace("\\end{document}\n", filler + "\\end{document}\n")):
            self.main.write_text(text)
            self.picked_as_the_author("AMBER VOLE")

    def picked_as_the_author(self, printed):
        """A drag that SyncTeX names by \\maketitle (line 10) and that printed these words is on the author's line."""
        got = self.pick((str(ps.APP.docs[0].build / "main.tex"), 10, 10), printed)
        assert isinstance(got, pick_resolve.Picked), got
        traced = got.traced
        self.assertEqual((traced.via, traced.raw_lo, traced.raw_hi, traced.score), ("text", 4, 4, 1.0))
        self.assertEqual((traced.weak, traced.split), (False, None))

    def acmart_with(self, body):
        """The acmart manuscript with body in place of its blank line after \\maketitle, and 40 filler lines to weigh by."""
        filler = "\n" + "".join(f"Filler line {n} about walruses.\n" for n in range(40))
        text = self.ACMART.replace("\\maketitle\n\n", "\\maketitle\n" + body + "\n")
        self.main.write_text(text.replace("\\end{document}\n", filler + "\\end{document}\n"))

    def test_a_name_also_written_in_lower_case_is_picked_at_its_line(self):
        """A sentence below writes the name in both cases: neither is what the title printed, for the name and for one
        word of it."""
        self.acmart_with("\nAmber Vole used the words amber and vole.")
        for text in ("AMBER VOLE", "AMBER"):
            with self.subTest(text=text):
                self.picked_as_the_author(text)

    def test_a_name_repeated_next_to_maketitle_is_picked_at_its_line(self):
        """The sentence right after \\maketitle repeats the author's name and lends SyncTeX's line its score, but that
        line holds none of the words and TeX read the sentence later."""
        self.acmart_with("As Amber Vole showed, otters swim.")
        self.picked_as_the_author("AMBER VOLE")

    def test_a_name_written_twice_above_maketitle_is_no_sure_pick(self):
        """The author's name in the title too: either may be what was dragged, so SyncTeX's line keeps its warning."""
        self.main.write_text(self.ACMART.replace("Quartz Kestrel", "Quartz of Amber Vole"))
        got = self.pick((str(ps.APP.docs[0].build / "main.tex"), 10, 10), "AMBER VOLE")
        assert isinstance(got, pick_resolve.Picked), got
        self.assertEqual((got.traced.via, got.traced.weak), ("synctex", True))

    PREAMBLE_MAIN = (
        "\\documentclass{article}\n"
        "\\input{metadata}\n"
        "\\begin{document}\n"
        "\\maketitle\n"
        "\n"
        "\\begin{abstract}\n"
        "\\abstractbody\n"
        "\\end{abstract}\n"
        "\n"
        "Garnet zebra methods.\n"
        "\\end{document}\n"
    )
    METADATA = (
        "\\title{Sapphire Jackal}\n"
        "\\author{Copper Meerkat}\n"
        "\\date{}\n"
        "\\newcommand{\\abstractbody}{Bronze raccoon spectra.}\n"
    )

    def write_preamble_input(self, main=PREAMBLE_MAIN, metadata=METADATA):
        """main.tex that \\inputs metadata.tex in its preamble, where the title, author and abstract are defined."""
        self.main.write_text(main)
        (self.src / "metadata.tex").write_text(metadata)

    def picked_at(self, got):
        """A Picked's file name, via, raw lines, score, weak flag and split, to compare in one assertion."""
        assert isinstance(got, pick_resolve.Picked), got
        traced = got.traced
        return got.file.name, traced.via, traced.raw_lo, traced.raw_hi, traced.score, traced.weak, traced.split

    def test_words_defined_in_a_preamble_input_are_picked_at_their_line(self):
        """SyncTeX names a title, an author and an abstract macro by the lines of main.tex that print them, which hold
        none of their words; the file main.tex \\inputs in its preamble defines them, and the defining line is the
        answer. One word is too little to leave SyncTeX's file on."""
        self.write_preamble_input()
        name = str(ps.APP.docs[0].build / "main.tex")
        for synctex, text, line in (
            ((name, 4, 4), "Sapphire Jackal", 1),
            ((name, 4, 4), "Copper Meerkat", 2),
            ((name, 6, 6), "Bronze raccoon spectra.", 4),
        ):
            with self.subTest(text=text):
                got = self.pick(synctex, text)
                self.assertEqual(self.picked_at(got), ("metadata.tex", "text", line, line, 1.0, False, None))
                self.assertEqual(got.n_lines, 4)
        self.assertEqual(
            self.picked_at(self.pick((name, 4, 4), "Sapphire")), ("main.tex", "synctex", 4, 4, 0.0, True, None)
        )

    def test_an_externalized_picture_label_is_picked_in_its_input(self):
        """An externalized TikZ picture prints from its own PDF, and SyncTeX names it by the environment's \\end line;
        the label's words are in the file \\input inside that environment."""
        self.main.write_text(
            "\\documentclass{article}\n"
            "\\usepackage{tikz}\n"
            "\\begin{document}\n"
            "The silver quokka measures rainfall.\n"
            "\n"
            "\\begin{tikzpicture}\n"
            "\\input{diagram.tex}\n"
            "\\end{tikzpicture}\n"
            "\\end{document}\n"
        )
        (self.src / "diagram.tex").write_text("\\node {copper marmot};\n")
        got = self.pick((str(ps.APP.docs[0].build / "main.tex"), 8, 8), "copper marmot")
        self.assertEqual(self.picked_at(got), ("diagram.tex", "text", 1, 1, 1.0, False, None))

    def test_words_in_two_input_files_stay_a_weak_pick(self):
        """Two preamble inputs both hold the title: the words name no one place, so SyncTeX's line keeps its 0% and the
        warning."""
        self.write_preamble_input(
            main=self.PREAMBLE_MAIN.replace("\\input{metadata}\n", "\\input{metadata}\n\\input{draft}\n")
        )
        (self.src / "draft.tex").write_text("\\newcommand{\\oldtitle}{Sapphire Jackal}\n")
        got = self.pick((str(ps.APP.docs[0].build / "main.tex"), 5, 5), "Sapphire Jackal")
        self.assertEqual(self.picked_at(got), ("main.tex", "synctex", 5, 5, 0.0, True, None))

    def test_an_input_away_from_the_drag_is_not_searched(self):
        """A chapter \\input in the body that repeats the title is no candidate: the title's pin goes to its definition,
        and with no definition elsewhere the pick stays weak in main.tex. A commented or \\iffalse'd \\input reads
        nothing either."""
        body = self.PREAMBLE_MAIN.replace("Garnet zebra methods.\n", "\\input{intro}\n")
        (self.src / "intro.tex").write_text("The Sapphire Jackal study begins here.\n")
        self.write_preamble_input(main=body)
        name = str(ps.APP.docs[0].build / "main.tex")
        self.assertEqual(
            self.picked_at(self.pick((name, 4, 4), "Sapphire Jackal")), ("metadata.tex", "text", 1, 1, 1.0, False, None)
        )
        for hidden in ("% \\input{metadata}\n", "\\iffalse\n\\input{metadata}\n\\fi\n"):
            with self.subTest(hidden=hidden):
                self.main.write_text(body.replace("\\input{metadata}\n", hidden))
                synctex = (name, 4 + hidden.count("\n") - 1, 4 + hidden.count("\n") - 1)
                got = self.pick(synctex, "Sapphire Jackal")
                self.assertEqual(self.picked_at(got)[:2] + self.picked_at(got)[4:6], ("main.tex", "synctex", 0.0, True))

    def test_a_pick_weighs_at_most_eight_input_files(self):
        """A preamble that reads many files costs a bounded number of reads: of eight files, the eighth is weighed; of
        nine, none is, as a file left unread may hold the words as well, and SyncTeX's line keeps its warning."""
        for n in range(9):
            (self.src / f"part{n}.tex").write_text(f"\\newcommand{{\\part{n}}}{{Filler {n}}}\n")
        for count, title, found in ((8, 7, "part7.tex"), (9, 0, "main.tex")):
            with self.subTest(count=count):
                reads = "".join(f"\\input{{part{n}}}\n" for n in range(count))
                self.write_preamble_input(main=self.PREAMBLE_MAIN.replace("\\input{metadata}\n", reads))
                (self.src / f"part{title}.tex").write_text("\\title{Sapphire Jackal}\n")
                synctex = (str(ps.APP.docs[0].build / "main.tex"), count + 3, count + 3)
                self.assertEqual(self.picked_at(self.pick(synctex, "Sapphire Jackal"))[0], found)
                (self.src / f"part{title}.tex").write_text(f"\\newcommand{{\\part{title}}}{{Filler {title}}}\n")

    def test_a_file_named_outside_the_tree_leaves_the_pick(self):
        """A preamble input outside the manuscript tree is not read and may hold the words: the pick stays weak at
        SyncTeX's line though metadata.tex defines the title."""
        self.write_preamble_input(
            main=self.PREAMBLE_MAIN.replace("\\input{metadata}\n", "\\input{metadata}\n\\input{../shared/titles}\n")
        )
        got = self.pick((str(ps.APP.docs[0].build / "main.tex"), 5, 5), "Sapphire Jackal")
        self.assertEqual(self.picked_at(got), ("main.tex", "synctex", 5, 5, 0.0, True, None))

    def test_an_unreadable_input_leaves_the_pick(self):
        """metadata.tex is not UTF-8 and cannot be read, though it may define the title; another input holds the words in
        an unused macro. That file is no sure place, and the pick stays weak at SyncTeX's line."""
        self.write_preamble_input(
            main=self.PREAMBLE_MAIN.replace("\\input{metadata}\n", "\\input{metadata}\n\\input{draft}\n")
        )
        (self.src / "metadata.tex").write_bytes(b"\\title{Sapphire Jackal}\n% caf\xe9\n")
        (self.src / "draft.tex").write_text("\\newcommand{\\oldtitle}{Sapphire Jackal}\n")
        got = self.pick((str(ps.APP.docs[0].build / "main.tex"), 5, 5), "Sapphire Jackal")
        self.assertEqual(self.picked_at(got), ("main.tex", "synctex", 5, 5, 0.0, True, None))

    def test_an_image_line_keeps_its_pick(self):
        """SyncTeX names the \\includegraphics line of a logo whose PDF prints the title's words: the words are the
        image's, and the preamble input that defines the title does not take its pin."""
        self.write_preamble_input(
            main=self.PREAMBLE_MAIN.replace("Garnet zebra methods.\n", "\\includegraphics{logo.pdf}\n")
        )
        got = self.pick((str(ps.APP.docs[0].build / "main.tex"), 10, 10), "Sapphire Jackal")
        self.assertEqual(self.picked_at(got)[:4], ("main.tex", "synctex", 10, 10))

    def test_a_title_written_twice_in_its_file_is_no_sure_pick(self):
        """metadata.tex writes the title twice, so it weighs the words as common and answers nothing, while another
        input writes them once: that file holds them no better than metadata.tex, and the pick stays weak."""
        self.write_preamble_input(
            main=self.PREAMBLE_MAIN.replace("\\input{metadata}\n", "\\input{metadata}\n\\input{glossary}\n"),
            metadata="\\title{Sapphire Jackal}\n\\newcommand{\\runningtitle}{Sapphire Jackal}\n",
        )
        (self.src / "glossary.tex").write_text("\\newcommand{\\projectname}{Sapphire Jackal}\n")
        got = self.pick((str(ps.APP.docs[0].build / "main.tex"), 5, 5), "Sapphire Jackal")
        self.assertEqual(self.picked_at(got), ("main.tex", "synctex", 5, 5, 0.0, True, None))

    def test_a_lower_case_title_printed_in_capitals_is_a_place(self):
        """amsart prints the title in capitals: metadata.tex writes it in lower case twice, so it answers nothing, and
        another input writes it in capitals or capitalized, which that file's weights take as the printed spelling. The
        lower-case title is a place for the capitals all the same, and the pick stays weak."""
        name = str(ps.APP.docs[0].build / "main.tex")
        for written in ("AMBER VOLE", "Amber Vole"):
            with self.subTest(written=written):
                self.write_preamble_input(
                    main=self.PREAMBLE_MAIN.replace("\\input{metadata}\n", "\\input{metadata}\n\\input{glossary}\n"),
                    metadata="\\title{amber vole}\n\\newcommand{\\runningtitle}{amber vole}\n",
                )
                (self.src / "glossary.tex").write_text("\\newcommand{\\projectname}{" + written + "}\n")
                self.assertEqual(
                    self.picked_at(self.pick((name, 5, 5), "AMBER VOLE"))[:4], ("main.tex", "synctex", 5, 5)
                )

    def test_command_names_are_no_place(self):
        """A title of the words input and include: the \\input and \\include lines of the body print neither word, so
        the title's definition is the one place."""
        main = self.PREAMBLE_MAIN.replace("Garnet zebra methods.\n", "\\input{intro}\n\\include{chapter}\n")
        self.write_preamble_input(
            main=main, metadata="\\title{\\texttt{input} and \\texttt{include}}\n\\author{Alice Example}\n"
        )
        for name in ("intro.tex", "chapter.tex"):
            (self.src / name).write_text("Ordinary prose.\n")
        got = self.pick((str(ps.APP.docs[0].build / "main.tex"), 4, 4), "input and include")
        self.assertEqual(self.picked_at(got), ("metadata.tex", "text", 1, 1, 1.0, False, None))

    def test_a_title_with_a_slash_is_a_place(self):
        """metadata.tex writes a title holding a slash twice, so it answers nothing; its text is still a place for the
        words another input writes once, and the pick stays weak."""
        self.write_preamble_input(
            main=self.PREAMBLE_MAIN.replace("\\input{metadata}\n", "\\input{metadata}\n\\input{glossary}\n"),
            metadata="\\title{Precision/Recall}\n\\newcommand{\\runningtitle}{Precision/Recall}\n",
        )
        (self.src / "glossary.tex").write_text("\\newcommand{\\metricpair}{Precision and Recall}\n")
        got = self.pick((str(ps.APP.docs[0].build / "main.tex"), 5, 5), "Precision/Recall")
        self.assertEqual(self.picked_at(got)[:4], ("main.tex", "synctex", 5, 5))

    def test_keys_and_written_out_commands_leave_the_title_its_pick(self):
        """A label or reference key that spells the title, a log message that writes \\string \\input{example} with a
        space, and one that writes out \\includegraphics on the \\maketitle line print none of the words: the title's
        definition is still the one place."""
        labels = "\\newcommand{\\markproject}{\\label{Sapphire-Jackal}}\n\\newcommand{\\seeproject}{\\ref{Sapphire-Jackal}}\n"
        (self.src / "example.tex").write_text("\\newcommand{\\ExampleTitle}{Sapphire Jackal}\n")
        for label, main, line in (
            ("keys", self.PREAMBLE_MAIN.replace("\\input{metadata}\n", "\\input{metadata}\n\\input{labels}\n"), 5),
            (
                "logged input",
                self.PREAMBLE_MAIN.replace(
                    "\\begin{document}\n", "\\typeout{\\string \\input{example}}\n\\begin{document}\n"
                ),
                5,
            ),
            (
                "logged image",
                self.PREAMBLE_MAIN.replace(
                    "\\maketitle\n", "\\typeout{\\string\\includegraphics{logo.pdf}}\\maketitle\n"
                ),
                4,
            ),
        ):
            with self.subTest(label=label):
                self.write_preamble_input(main=main)
                (self.src / "labels.tex").write_text(labels)
                got = self.pick((str(ps.APP.docs[0].build / "main.tex"), line, line), "Sapphire Jackal")
                self.assertEqual(self.picked_at(got), ("metadata.tex", "text", 1, 1, 1.0, False, None))

    def test_a_logged_input_name_reads_no_file(self):
        """A log message that writes \\string\\input{example} opens no file: example.tex, which holds the words, is no
        candidate, and the pick stays weak at SyncTeX's line."""
        self.write_preamble_input(
            main=self.PREAMBLE_MAIN.replace("\\input{metadata}\n", "\\typeout{Example: \\string\\input{example}}\n"),
        )
        (self.src / "example.tex").write_text("\\title{Sapphire Jackal}\n")
        got = self.pick((str(ps.APP.docs[0].build / "main.tex"), 4, 4), "Sapphire Jackal")
        self.assertEqual(self.picked_at(got), ("main.tex", "synctex", 4, 4, 0.0, True, None))

    def test_another_file_holding_nearly_all_the_words_keeps_the_pick(self):
        """Two inputs hold a sixteen-word title, one all of it and one its first fifteen words, less than SPLIT_MARGIN
        apart: no one place, and SyncTeX's line keeps its warning. With only twelve of them in the other file the gap
        is wider, and the file with all of them is the answer."""
        words = [
            "Sapphire",
            "Jackal",
            "Copper",
            "Meerkat",
            "Bronze",
            "Raccoon",
            "Garnet",
            "Zebra",
            "Silver",
            "Quokka",
            "Umber",
            "Walrus",
            "Amber",
            "Vole",
            "Topaz",
            "Heron",
        ]
        main = self.PREAMBLE_MAIN.replace("\\input{metadata}\n", "\\input{metadata}\n\\input{draft}\n")
        name = str(ps.APP.docs[0].build / "main.tex")
        for kept, found in ((15, "main.tex"), (12, "metadata.tex")):
            with self.subTest(kept=kept):
                self.write_preamble_input(main=main, metadata="\\title{" + " ".join(words) + "}\n")
                (self.src / "draft.tex").write_text("\\newcommand{\\oldtitle}{" + " ".join(words[:kept]) + "}\n")
                self.assertEqual(self.picked_at(self.pick((name, 5, 5), " ".join(words)))[0], found)

    def test_prose_repeating_a_preamble_title_is_no_sure_pick(self):
        """main.tex repeats the title in a sentence and its preamble input defines it: the sentence is the text path's
        answer, but the definition holds the words as well, so the answer names the sentence and SyncTeX's line."""
        self.write_preamble_input(main=self.PREAMBLE_MAIN.replace("Garnet zebra methods.", "Sapphire Jackal methods."))
        got = self.pick((str(ps.APP.docs[0].build / "main.tex"), 4, 4), "Sapphire Jackal")
        self.assertEqual(self.picked_at(got), ("main.tex", "text", 10, 10, 1.0, False, (10, 4)))

    def test_prose_repeating_a_title_twice_keeps_the_pick(self):
        """main.tex repeats the title in two sentences, so it weighs the words as common and its text path answers
        nothing; the sentences still hold them as well as the definition in metadata.tex, and the pick stays at
        SyncTeX's line, unmeasured as main.tex weighs no word of the drag."""
        self.write_preamble_input(
            main=self.PREAMBLE_MAIN.replace(
                "Garnet zebra methods.\n", "Sapphire Jackal methods.\n\nSapphire Jackal data.\n"
            )
        )
        got = self.pick((str(ps.APP.docs[0].build / "main.tex"), 4, 4), "Sapphire Jackal")
        self.assertEqual(self.picked_at(got), ("main.tex", "synctex", 4, 4, None, False, None))

    def test_a_line_with_words_of_its_own_keeps_its_file(self):
        """SyncTeX names a line of prose that holds none of the drag's words: the drag may be on another document's
        page, so the pick keeps that line, its 0% and the warning, though a preamble input holds the words."""
        self.write_preamble_input()
        got = self.pick((str(ps.APP.docs[0].build / "main.tex"), 10, 10), "Sapphire Jackal")
        self.assertEqual(self.picked_at(got), ("main.tex", "synctex", 10, 10, 0.0, True, None))

    def test_a_bibliography_print_command_searches_no_other_file(self):
        """A biblatex entry is answered as its print command: a preamble input that repeats the entry's title does not
        take its pin."""
        self.write_preamble_input(
            main=self.PREAMBLE_MAIN.replace("Garnet zebra methods.\n", "\\printbibliography\n"),
            metadata=self.METADATA + "\\newcommand{\\cited}{Umber Walrus Atlas}\n",
        )
        got = self.pick((str(ps.APP.docs[0].build / "main.tex"), 10, 10), "Umber Walrus Atlas")
        self.assertEqual(self.picked_at(got)[:4], ("main.tex", "synctex", 10, 10))


# ---------------------------------------------------------------- location estimation (.est) — server-side judgment


class Estimate(Base):
    """Design 1: est = (pin.pdf_build != current build) AND (the two builds' source fingerprints differ), or sync moved/lost.
    The judgment is made by the server and carried as est in GET /api/pins — it never uses the wall clock (browser timezone/edited_at)."""

    def _fake_build(self, name, src_hash, src_mtime=None):
        (ps.APP.C.state / name).mkdir(exist_ok=True)
        (ps.APP.C.state / "pages.cur").write_text(name)
        build_run.finish_build(
            ps.APP.docs[0],
            BuildOk("", 0.1, None, None, src_hash, "-", name, 1),
            src_mtime if src_mtime is not None else time.time(),
            build_failure_log,
        )
        return name

    def est_of(self, pid):
        out = self.talk(req("GET", "/api/pins?all=1"))
        rows = json.loads(out.split(b"\r\n\r\n", 1)[1])
        return {r["id"]: r["est"] for r in rows}[pid]

    def test_same_build_is_not_estimated(self):
        self._fake_build("pages-20260101000000", "h1")
        pid = self.add()
        self.assertIs(self.est_of(pid), False)

    def test_rebuild_with_same_source_is_not_estimated(self):
        self._fake_build("pages-20260101000000", "h1")
        pid = self.add()
        self._fake_build("pages-20260101000100", "h1")
        self.assertIs(self.est_of(pid), False)

    def test_rebuild_with_changed_source_is_estimated_and_survives_note_edit(self):
        self._fake_build("pages-20260101000000", "h1")
        pid = self.add()
        self._fake_build("pages-20260101000100", "h2")
        self.assertIs(self.est_of(pid), True)
        edit_pin(pid, {"note": "메모만", "base_rev": 0}, dict(LOCAL_ACTOR))  # must-2(a)
        self.assertIs(self.est_of(pid), True)
        edit_pin(pid, {"note_append": "덧붙임"}, dict(LOCAL_ACTOR))
        self.assertIs(self.est_of(pid), True)

    def test_relocating_on_current_build_clears_estimate(self):
        self._fake_build("pages-20260101000000", "h1")
        pid = self.add()
        self._fake_build("pages-20260101000100", "h2")
        p = self.pin(pid)
        edit_pin(
            pid,
            {"loc": {"file": str(self.main), "lo": 4, "hi": 5, "frac": [0, 0, 0.5, 0.5]}, "base_rev": p["rev"]},
            dict(LOCAL_ACTOR),
        )
        self.assertIs(self.est_of(pid), False)

    def test_pin_on_stale_pdf_is_estimated_after_rebuild(self):
        # must-2(b): a pin placed on the old PDF after the manuscript was edited. Even if it was placed
        # later than the next build, it's caught by build identity.
        self._fake_build("pages-20260101000000", "h1")
        pid = self.add()  # the screen shows the h1 build (the manuscript has already changed)
        self._fake_build("pages-20260101000100", "h2")
        self.assertIs(self.est_of(pid), True)

    def test_unknown_pin_build_is_estimated(self):
        self._fake_build("pages-20260101000000", "h1")
        pid = add_pin(
            {"file": str(self.main), "lo": 4, "hi": 5, "page": 1, "pdf_build": "pages"}, dict(LOCAL_ACTOR)
        ).record["id"]  # a build not in history — treat unknown as estimated (conservative)
        self.assertIs(self.est_of(pid), True)

    def test_sync_moved_or_lost_is_estimated(self):
        self._fake_build("pages-20260101000000", "h1")
        pid = self.add(8, 8)
        self.assertIs(self.est_of(pid), False)
        time.sleep(0.02)
        self.main.write_text("new first line\n" + TEX, encoding="utf-8")
        os.utime(self.main, (time.time() + 5, time.time() + 5))
        ps.APP.assembly.pins.startup.maintain()
        self.assertIs(self.est_of(pid), True)  # moved +1
        self.assertEqual(self.pin(pid)["sync"], "moved +1")

    def test_legacy_pin_uses_epoch_heuristic_on_server(self):
        # a legacy pin without pdf_build: the server resolves at (server local-time string) to epoch and compares against built_at / the build-start src_mtime.
        (ps.APP.C.state / "built_at.txt").write_text("2026-09-22T10:00:00+09:00")
        source_mtime_store.write_built_src_mtime(
            ps.APP.docs[0], ps.APP.C.state, estimation.epoch("2026-09-22T09:30:00+09:00")
        )
        ctx = locate.est_context(ps.APP.docs[0], pin_build_queries())
        old = {"at": "2026-09-22T09:00:00+09:00", "sync": "ok"}
        self.assertTrue(estimation.pin_est(old, ctx))
        # editing just the note pushes edited_at past the build, but estimated stays true (must-2 a) — the only criterion is at
        self.assertTrue(estimation.pin_est(dict(old, edited_at="2026-09-22T11:00:00+09:00"), ctx))
        # the manuscript hasn't changed since
        self.assertFalse(estimation.pin_est({"at": "2026-09-22T09:45:00+09:00"}, ctx))
        self.assertFalse(estimation.pin_est({"at": "2026-09-22T10:30:00+09:00"}, ctx))  # placed after the build
        # the legacy field name also takes the identity path
        self.assertTrue(estimation.pin_est({"frac_build": "pages-x", "at": "2026-09-22T10:30:00+09:00"}, ctx))

    def test_legacy_epoch_ignores_process_timezone_for_offset_strings(self):
        with mock.patch.dict(os.environ, {"TZ": "America/New_York"}):
            time.tzset()
            try:
                ny = estimation.epoch("2026-09-22T09:00:00+09:00")
            finally:
                pass
        with mock.patch.dict(os.environ, {"TZ": "Asia/Seoul"}):
            time.tzset()
            seoul = estimation.epoch("2026-09-22T09:00:00+09:00")
        time.tzset()
        self.assertEqual(ny, seoul)

    def test_fingerprint_ignores_diff_dirs_and_tracks_content(self):
        h0 = source_scan_queries.source_fingerprint(ps.APP.docs[0], self.src, ps.APP.C.state)
        for d in ("diff", "diff_temporary"):
            (self.src / d).mkdir()
            (self.src / d / "x.tex").write_text("latexdiff", encoding="utf-8")
            (self.src / d / "y.pdf").write_bytes(b"%PDF")
        self.assertEqual(source_scan_queries.source_fingerprint(ps.APP.docs[0], self.src, ps.APP.C.state), h0)
        os.utime(self.main, (time.time() + 10, time.time() + 10))  # only the timestamp changed
        self.assertEqual(source_scan_queries.source_fingerprint(ps.APP.docs[0], self.src, ps.APP.C.state), h0)
        self.main.write_text(TEX + "% x\n", encoding="utf-8")
        self.assertNotEqual(source_scan_queries.source_fingerprint(ps.APP.docs[0], self.src, ps.APP.C.state), h0)

    def test_build_history_and_seq_in_meta(self):
        m0 = ps.APP.document_views.meta(ps.APP.docs[0], dict(LOCAL_ACTOR), light=True)
        self.assertEqual(m0["build_seq"], 0)
        self._fake_build("pages-20260101000000", "h1")
        build_run.finish_build(
            ps.APP.docs[0],
            BuildFailed("no_pdf", "", "boom", [{"line": 3, "msg": "x"}], 0.1, None, 1.0, None),
            None,
            build_failure_log,
        )
        m = ps.APP.document_views.meta(ps.APP.docs[0], dict(LOCAL_ACTOR), light=True)
        self.assertEqual(m["build_seq"], 2)
        self.assertEqual(m["last_build"]["state"], "fail")
        self.assertEqual(m["last_build"]["errors"], [{"line": 3, "msg": "x"}])
        self.assertTrue(m["last_build"]["finished_at"])
        h = build_history_store.load_builds(ps.APP.docs[0])
        self.assertEqual(h["seq"], 2)
        # a failure doesn't leave a build in history
        self.assertEqual([b["build"] for b in h["builds"]], ["pages-20260101000000"])
        self.assertEqual(h["by"]["pages-20260101000000"]["src_hash"], "h1")

    def test_seed_builds_restores_last_state_and_seq_after_restart(self):
        self._fake_build("pages-20260101000000", "h1")
        build_run.finish_build(
            ps.APP.docs[0],
            BuildOkWithErrors([{"line": 1, "msg": "m"}], "L", 0.1, None, 1.0, None, "-", "", 1),
            None,
            build_failure_log,
        )
        ps.APP.docs[0].bstate.update(state="idle", seq=0, last=None, errors=[], log_tail="")  # simulate a restart
        build_history_store.seed_builds(ps.APP.docs[0], ps.APP.C.state)
        st = document_store.state_snapshot(ps.APP.docs[0])
        self.assertEqual((st["state"], st["seq"]), ("ok_errors", 2))
        self.assertEqual(st["errors"], [{"line": 1, "msg": "m"}])
        self.assertEqual(st["log_tail"], "L")

    def test_seed_builds_fingerprints_current_build_when_source_unchanged(self):
        d = ps.APP.C.state / "pages"
        d.mkdir()
        (d / "page-1.png").write_bytes(b"x")
        source_mtime_store.write_built_src_mtime(
            ps.APP.docs[0], ps.APP.C.state, source_mtime_store.src_mtime(ps.APP.docs[0], ps.APP.C.state, force=True) + 1
        )
        build_history_store.seed_builds(ps.APP.docs[0], ps.APP.C.state)
        ent = build_history_store.load_builds(ps.APP.docs[0])["by"]["pages"]
        self.assertEqual(
            ent["src_hash"], source_scan_queries.source_fingerprint(ps.APP.docs[0], self.src, ps.APP.C.state)
        )
        # first pin after startup -> no false positive from a rebuild that didn't change the manuscript
        pid = self.add()
        self._fake_build(
            "pages-20260101000100", source_scan_queries.source_fingerprint(ps.APP.docs[0], self.src, ps.APP.C.state)
        )
        self.assertIs(self.est_of(pid), False)

    def test_seed_builds_leaves_hash_empty_when_source_is_newer(self):
        d = ps.APP.C.state / "pages"
        d.mkdir()
        (d / "page-1.png").write_bytes(b"x")
        source_mtime_store.write_built_src_mtime(
            ps.APP.docs[0],
            ps.APP.C.state,
            source_mtime_store.src_mtime(ps.APP.docs[0], ps.APP.C.state, force=True) - 100,
        )
        build_history_store.seed_builds(ps.APP.docs[0], ps.APP.C.state)
        self.assertIsNone(build_history_store.load_builds(ps.APP.docs[0])["by"]["pages"]["src_hash"])

    def test_light_meta_does_not_write_builds_file(self):
        self._fake_build("pages-20260101000000", "h1")
        st = (ps.APP.C.state / "builds.json").stat()
        for _ in range(3):
            self.talk(req("GET", "/api/meta?light=1"))
        st2 = (ps.APP.C.state / "builds.json").stat()
        self.assertEqual((st.st_mtime_ns, st.st_size), (st2.st_mtime_ns, st2.st_size))

    @needs_tex("latexmk", "pdftoppm")
    def test_real_build_est_end_to_end(self):
        """With the real latexmk: an unchanged rebuild -> no est, a rebuild after editing the manuscript -> est, and it stays after editing the note."""
        self.assertEqual(type(ps.APP.build_requests.build_all(ps.APP.docs[0])), BuildOk)
        b1 = document_store.cur_pages(ps.APP.docs[0]).name
        pid = self.add()
        self.assertEqual(self.pin(pid)["pdf_build"], b1)
        # an unchanged rebuild keeps build 1 on screen; a forced one within the same second still gets a page
        # directory of its own (test_build.Outcomes) with the same fingerprint
        self.assertEqual(type(ps.APP.build_requests.build_all(ps.APP.docs[0])), BuildUnchanged)
        self.assertEqual(document_store.cur_pages(ps.APP.docs[0]).name, b1)
        self.assertEqual(type(ps.APP.build_requests.build_all(ps.APP.docs[0], force=True)), BuildOk)
        self.assertNotEqual(document_store.cur_pages(ps.APP.docs[0]).name, b1)
        self.assertIs(self.est_of(pid), False)
        self.main.write_text(
            TEX.replace("After table epsilonunique.", "After table epsilonunique longer."), encoding="utf-8"
        )
        self.assertEqual(type(ps.APP.build_requests.build_all(ps.APP.docs[0])), BuildOk)
        self.assertIs(self.est_of(pid), True)
        edit_pin(pid, {"note": "메모만", "base_rev": self.pin(pid)["rev"]}, dict(LOCAL_ACTOR))
        self.assertIs(self.est_of(pid), True)


BBOX = """<page width="595" height="842">
    <word xMin="100.000000" yMin="83.500000" xMax="130.000000" yMax="92.800000">첫째</word>
    <word xMin="133.000000" yMin="83.500000" xMax="170.000000" yMax="92.800000">A&amp;B</word>
    <word xMin="100.000000" yMin="98.000000" xMax="130.000000" yMax="107.300000">아래줄</word>
</page>"""


class NumbersTheSourceLacks(unittest.TestCase):
    """A number a \\ref printed is in no line, so it is not weighed. A word the file lacks stays: it may be on another file."""

    LINES = ("타겟 데이터의 한계는 \\ref{sec:limits}에 적는다", "transfer gain shrinks here", "순서 2.5배") + (
        "다른 문단의 글자",
    ) * 40

    def weights(self, text):
        return dict(pick_source.TokenCache().weights(text, self.LINES, ("f", 1, 1)))

    def test_a_printed_number_is_left_out(self):
        """Section 5.5 is what \\ref printed; the source says sec:limits. The words stay, held or not."""
        self.assertEqual(set(self.weights("한계는 Section 5.5에 shrinks")), {"한계는", "Section", "shrinks"})

    def test_a_drag_of_numbers_has_the_ones_the_file_holds(self):
        self.assertEqual(self.weights("2.5 9.9"), {"2.5": 0.5})

    def test_a_number_weighs_no_more_than_the_lightest_word(self):
        """A printed 2.5 that matches an unrelated 2.5 must not outvote the words around it."""
        lines = self.LINES + ("common word",) * 9 + ("filler",) * 400
        got = dict(pick_source.TokenCache().weights("common 2.5배 shrinks", lines, ("f", 1, 1)))
        self.assertEqual(got["2.5"], got["common"])
        self.assertEqual(got["common"], 0.1)
        self.assertEqual(self.weights("2.5 2.5"), {"2.5": 0.5})
        self.assertEqual(got["shrinks"], 0.5)

    def test_numbers_together_do_not_outvote_a_word(self):
        """Two printed numbers that both match another line stay under the word that only the right line has."""
        lines = ("Frozen encoder (\\ref{a}, \\ref{b}).", "encoder 3.2 4.5") + ("filler",) * 98
        tw = pick_source.TokenCache().weights("Frozen encoder 3.2 4.5", lines, ("f", 1, 1))
        self.assertEqual(range_choice.trace_range(tw, lines, (1, 1), ("table",)).raw_lo, 1)

    def test_numbers_tell_two_rows_of_one_label_apart(self):
        """Two tables with the same row label: the numbers are what picks the row SyncTeX did not name."""
        lines = (
            "Frozen encoder & 0.12 & 0.34",
            "\\end{tabular}",
            "",
            "Frozen encoder & 0.56 & 0.78",
            "\\end{tabular}",
        ) + ("filler words",) * 40
        tw = pick_source.TokenCache().weights("Frozen encoder 0.12 0.34", lines, ("f", 1, 1))
        t = range_choice.trace_range(tw, lines, (4, 4), ("table",))
        self.assertEqual((t.via, t.raw_lo), ("text", 1))

    def test_a_word_of_another_file_still_counts_against_the_place(self):
        """The drag is on a file SyncTeX did not name: its words are absent here, and they must weigh, or a wrong file looks
        sure. One held word of three keeps the score at a third of the weight."""
        tw = pick_source.TokenCache().weights("transfer unrelated absentwords", self.LINES, ("f", 1, 1))
        self.assertLess(tex_words.score_range(tw, self.LINES, 2, 2), 0.5)


class RegionText(unittest.TestCase):
    """What a drag reads. pdftotext's crop, then the words the drag touches when the crop gives nothing."""

    PDF = Path("/nowhere.pdf")

    def text(self, crop: str, box: tuple[float, float, float, float]) -> str:
        """region_text of box, pdftotext answering crop to a crop and BBOX to -bbox."""

        def run(cmd, **_kwargs):
            return subprocess.CompletedProcess(cmd, 0, stdout=BBOX if "-bbox" in cmd else crop, stderr="")

        with mock.patch.object(pick_source.subprocess, "run", side_effect=run):
            return pick_source.region_text(self.PDF, 3, *box, pick_source.PageWordsCache())

    def test_the_crop_stands_when_it_has_text(self):
        """A drag pdftotext reads is read as before, whatever the box touches."""
        self.assertEqual(self.text("잘린 글\n", (100, 80, 500, 110)), "잘린 글")

    def test_a_drag_along_a_line_reads_the_words_it_touches(self):
        """A stroke along the top of a line, under a third of its height, reads the words it crosses and not the next line."""
        self.assertEqual(self.text("\n\x0c", (120, 84, 150, 87)), "첫째 A&B")

    def test_a_point_reads_the_word_under_it_and_not_a_crop(self):
        """A box with no width and no height (GET /api/pair-place asks points, #612) reads the word it lies in.
        pdftotext's crop of a point gives one letter at most - the letter whose foot is in the point's square - so it
        is not asked: here it would answer "h"."""
        self.assertEqual(self.text("h\n", (140.0, 90.0, 140.0, 90.0)), "A&B")
        self.assertEqual(self.text("h\n", (131.0, 90.0, 131.0, 90.0)), "")

    def test_a_drag_touching_nothing_reads_nothing(self):
        """The gap between two lines, and the space beside the text."""
        self.assertEqual(self.text("", (100, 94, 130, 97)), "")
        self.assertEqual(self.text("", (200, 84, 300, 87)), "")

    @needs_tex("pdflatex", "pdftotext")
    def test_the_top_of_a_real_line_is_read(self):
        """On a real PDF, where pdftotext's crop gives nothing for the top of a word."""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "d.tex").write_text(
                "\\documentclass{article}\\begin{document}\\thispagestyle{empty}alphaword betaword gammaword\\end{document}\n",
                encoding="utf-8",
            )
            subprocess.run(
                ["pdflatex", "-no-shell-escape", "-interaction=nonstopmode", "d.tex"],
                cwd=folder,
                check=True,
                capture_output=True,
                timeout=120,
            )
            pdf = folder / "d.pdf"
            boxes = subprocess.run(
                ["pdftotext", "-bbox", "-f", "1", "-l", "1", str(pdf), "-"], capture_output=True, text=True, check=True
            ).stdout
            left, top, right, _bottom, word = pick_source.WORD_BOX_RE.findall(boxes)[0]
            stroke = (float(left), float(top) + 0.2, float(right), float(top) + 1.2)
            self.assertEqual(pick_source.cropped_text(pdf, 1, *stroke).strip(), "")
            self.assertEqual(pick_source.region_text(pdf, 1, *stroke, pick_source.PageWordsCache()), word)


class ServerOverlaps(Base):
    """Overlaps as server.py wires them on the fixture manuscript: overlaps_by_id over the pins, overlaps_for_range for a
    range that is not a pin yet (the pick's banner)."""

    def test_inside_and_contains_pair(self):
        # the first two paragraphs (not blank-line-free — lo/hi adjusted to overlap generously)
        p1 = self.add(4, 9, note="outer")
        p2 = self.add(4, 5, note="inner")
        rel = ps.APP.overlaps_by_id(ps.APP.snapshot_pins())
        self.assertEqual(rel[p2], [{"id": p1, "rel": "inside"}])
        self.assertEqual(rel[p1], [{"id": p2, "rel": "contains"}])

    def test_partial_overlap(self):
        p1 = self.add(4, 5)
        p2 = self.add(5, 6)
        rel = ps.APP.overlaps_by_id(ps.APP.snapshot_pins())
        self.assertEqual(rel[p1], [{"id": p2, "rel": "partial"}])
        self.assertEqual(rel[p2], [{"id": p1, "rel": "partial"}])

    def test_no_overlap_is_empty(self):
        p1 = self.add(4, 5)
        p2 = self.add(8, 9)
        rel = ps.APP.overlaps_by_id(ps.APP.snapshot_pins())
        self.assertEqual(rel[p1], [])
        self.assertEqual(rel[p2], [])

    def test_overlaps_for_range_matches_pick_semantics(self):
        self.add(4, 9, note="outer")
        ov = ps.APP.overlaps_for_range(str(self.main), 4, 5)
        self.assertEqual(len(ov), 1)
        self.assertEqual(ov[0]["rel"], "inside")

    def test_overlaps_for_range_same_range_is_equal(self):
        # design 2: an identical range is reported separately as 'equal' — the viewer states "same range" and shows a banner.
        pid = self.add(4, 9, note="first")
        ov = ps.APP.overlaps_for_range(str(self.main), 4, 9)
        self.assertEqual(ov, [{"id": pid, "lo": 4, "hi": 9, "rel": "equal"}])


if __name__ == "__main__":
    unittest.main()
