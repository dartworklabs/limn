"""The pure rules of a stored pin's position: estimation, overlap, following an edit and anchor re-sync (PURE_MODULES).

These tests call the modules directly with values: no server, files, clock or subprocess. The same rules are also
pinned through the server in test_locate.py (GET /api/pins's est, re-sync after an edit of the manuscript) and
test_server.py (rel); here each rule's own contract is checked, and that the modules stay pure.

Run: uv run pytest -q src/limn/pins/tests/test_position.py
"""

import ast
import itertools
import random
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

from hypothesis import given, settings, strategies as st

from limn.builds.queries import position_basis
from limn.pins.location import (
    anchor_resync,
    anchor_search,
    estimation,
    followed_lines,
    likeness,
    line_diff,
    overlaps,
    rewordings,
)
from limn.pins.location.anchor_search import Found
from limn.pins.location.line_anchors import anchor_of, anchor_stands
from limn.pins.location.source import TokenCache
from limn.pins.location.tex_lines import norm
from limn.pins.model import LineSpan, OpenPin, parse_pin

from helpers_cpu import cpu_budget

PURE_MODULES = (estimation, overlaps, likeness, line_diff, rewordings, followed_lines, anchor_search, anchor_resync)
PURE_IMPORTS = {
    "__future__",
    "bisect",
    "collections.abc",
    "dataclasses",
    "datetime",
    "functools",
    "re",
    "itertools",
    "typing",
    "limn.pins.location.tex_lines",
    "limn.pins.location.tex_math",
    "limn.pins.location.tex_words",
    "limn.pins.location.tex_blocks",
    "limn.pins.location.drag_edges",
    "limn.pins.location.tex_macros",
    "limn.pins.location.range_choice",
    "limn.pins.location.other_files",
    "limn.pins.location.synctex_lines",
    "limn.pins.location.mark_boxes",
    "limn.pins.location.line_anchors",
    "limn.pins.location.pick_values",
    "limn.pins.thread",
    "limn.pins.model",
    "limn.pins.suggestion",
    "limn.pins.location.rows_rules",
    "limn.platform.script_words",  # the words of a line in any script; test_lifecycle holds it to the same rule
    "limn.pins.location.words_rules",
    "limn.platform.paragraph_parts",  # which files have paragraphs for lines; test_lifecycle holds it to the same rule
    "limn.platform.tex_code",  # how a manuscript writes an option
    "limn.platform.text",
    "limn.platform.values",
}

LINES = ["\\section{Intro}", "alpha line one", "beta line two", "", "gamma line four", "delta line five"]


def ctx(cur="pages-2", by=None, built_at=None, bsm=None):
    """An EstContext for the current build cur with the given history entries."""
    facts = position_basis(cur, by or {}, bsm, built_at)
    return estimation.EstContext(facts.cur, facts.exact_builds, facts.built_at, facts.built_src_mtime)


def parsed(rows):
    """The pins stored records parse to (limn.pins.model.parse_pin), in order."""
    return [parse_pin(r) for r in rows]


def stored_file(pin):
    """A line pin's stored file (its LineSpan's), the file_of the overlap rules count it in when nothing moved."""
    return pin.core.place.file


def resync_record(r, lines, nlines, mtime, path, prev=None, weigh=anchor_search.no_weights):
    """resync of the open line pin record r parses to, as the record it writes (None when nothing changes)."""
    pin = parse_pin(r)
    kept = None if prev is None else line_diff.Previous(prev, lines)
    new = anchor_resync.resync(pin, pin.core.place, lines, nlines, mtime, path, kept, weigh)
    return None if new is None else new.record


class Purity(unittest.TestCase):
    """The modules must not reach files, processes, the clock or the network (architecture.md stop signal)."""

    def test_imports_only_pure_modules(self):
        """Only pure standard modules and the pure limn modules (the readers of LaTeX, the pin lifecycle, model and
        shapes) are imported, and the modules one another."""
        own = {module.__name__ for module in PURE_MODULES}
        for module in PURE_MODULES:
            with self.subTest(module=module.__name__):
                imported = set()
                for node in ast.walk(ast.parse(Path(module.__file__).read_text(encoding="utf-8"))):
                    if isinstance(node, ast.Import):
                        imported |= {a.name for a in node.names}
                    elif isinstance(node, ast.ImportFrom):
                        imported.add(node.module or "")
                self.assertLessEqual(imported, PURE_IMPORTS | own)

    def test_reads_no_server_configuration(self):
        """No run setting (C.) or current document appears: every fact arrives as an argument."""
        for module in PURE_MODULES:
            source = Path(module.__file__).read_text(encoding="utf-8")
            self.assertNotIn("C.", source, module.__name__)
            self.assertNotIn("cur_doc(", source, module.__name__)


class Estimation(unittest.TestCase):
    """pin_est: build identity first, anchors before that, the placement time only for a pin without a build."""

    def test_moved_or_lost_anchor_is_estimated_whatever_the_build(self):
        """A stale pin, or one whose sync is not "ok", is dashed even on the build it was placed on."""
        c = ctx()
        self.assertTrue(estimation.pin_est({"pdf_build": "pages-2", "stale": True}, c))
        self.assertTrue(estimation.pin_est({"pdf_build": "pages-2", "sync": "moved +3"}, c))
        self.assertFalse(estimation.pin_est({"pdf_build": "pages-2", "sync": "ok"}, c))

    def test_other_build_is_estimated_only_when_its_source_differs(self):
        """A pin placed on another build is exact when both builds came from the same manuscript hash."""
        by = {"pages-1": {"src_hash": "h1"}, "pages-2": {"src_hash": "h1"}, "pages-0": {"src_hash": "h0"}}
        self.assertFalse(estimation.pin_est({"pdf_build": "pages-1"}, ctx(by=by)))
        self.assertTrue(estimation.pin_est({"pdf_build": "pages-0"}, ctx(by=by)))
        self.assertTrue(estimation.pin_est({"pdf_build": "pages-9"}, ctx(by=by)))  # unknown build: unsure = dashed

    def test_legacy_frac_build_field_takes_the_identity_path(self):
        """frac_build means pdf_build (83b91a5); an empty pdf_build falls through to it."""
        self.assertEqual(estimation.pin_build({"pdf_build": "", "frac_build": "pages-1"}), "pages-1")
        self.assertIsNone(estimation.pin_build({"pdf_build": 3}))

    def test_pin_without_build_uses_placement_time_against_the_build(self):
        """Estimated only if placed before the current build finished and the manuscript changed after placing."""
        at = "2026-09-22T09:00:00+09:00"
        placed = estimation.epoch(at)
        c = ctx(built_at=placed + 3600, bsm=placed + 600)
        self.assertTrue(estimation.pin_est({"at": at}, c))
        self.assertFalse(estimation.pin_est({"at": at}, ctx(built_at=placed + 3600, bsm=placed - 600)))
        self.assertFalse(estimation.pin_est({"at": at}, ctx(built_at=placed - 1, bsm=placed + 600)))
        self.assertFalse(estimation.pin_est({"at": "not a time"}, c))
        for unchanged in (None, placed):  # nothing says that the manuscript was saved after the pin
            self.assertFalse(estimation.pin_est({"at": at}, ctx(built_at=placed + 3600, bsm=unchanged)))

    def test_epoch_reads_local_and_offset_times(self):
        """A local 'YYYY-MM-DD HH:MM:SS' is local time; an offset string is absolute; anything else is None."""
        self.assertEqual(estimation.epoch("2026-09-22 10:00:00"), time.mktime((2026, 9, 22, 10, 0, 0, 0, 0, -1)))
        self.assertEqual(estimation.epoch("2026-09-22T09:00:00+09:00"), estimation.epoch("2026-09-22T00:00:00+00:00"))
        for bad in (None, "", "  ", "yesterday", 17):
            self.assertIsNone(estimation.epoch(bad), repr(bad))


class Overlap(unittest.TestCase):
    """overlaps_by_id and overlaps_for_range: open line pins of one file, by where the caller counts each pin."""

    def test_pairs_relate_inside_contains_partial_and_equal_ranges_by_id(self):
        """Nested, overlapping and equal ranges get their relationship on both sides; equal ranges: smaller id outer."""
        rows = [
            {"id": 1, "file": "a", "lo": 1, "hi": 10},
            {"id": 2, "file": "a", "lo": 3, "hi": 4},
            {"id": 3, "file": "a", "lo": 9, "hi": 12},
            {"id": 5, "file": "a", "lo": 3, "hi": 4},
        ]
        rel = overlaps.overlaps_by_id(parsed(rows), stored_file)
        self.assertEqual(
            rel[1], [{"id": 2, "rel": "contains"}, {"id": 3, "rel": "partial"}, {"id": 5, "rel": "contains"}]
        )
        self.assertEqual(rel[2], [{"id": 1, "rel": "inside"}, {"id": 5, "rel": "contains"}])
        self.assertEqual(rel[5], [{"id": 1, "rel": "inside"}, {"id": 2, "rel": "inside"}])

    def test_counts_pins_in_the_file_the_caller_locates(self):
        """Two pins whose stored paths differ (before and after a moved checkout) overlap when file_of says one file;
        done pins and view-only pins are left out, a view-only open pin still gets an (empty) entry."""
        rows = [
            {"id": 1, "file": "/old/x.tex", "lo": 1, "hi": 5},
            {"id": 2, "file": "/new/x.tex", "lo": 2, "hi": 3},
            {"id": 3, "file": "/new/x.tex", "lo": 1, "hi": 5, "done": True},
            {"id": 4, "pdf": "/ms/figure.pdf", "page": 1, "frac": [0, 0, 0.5, 0.5]},
        ]
        rel = overlaps.overlaps_by_id(parsed(rows), lambda pin: "x.tex")
        self.assertEqual(rel, {1: [{"id": 2, "rel": "contains"}], 2: [{"id": 1, "rel": "inside"}], 4: []})
        self.assertEqual(overlaps.overlaps_by_id(parsed(rows), stored_file), {1: [], 2: [], 4: []})

    def test_equal_ranges_keep_pair_order_when_ids_are_out_of_order(self):
        """A smaller id is the outer range even when it appears later, and each list follows input pair order."""
        rows = [
            {"id": 9, "file": "a", "lo": 2, "hi": 4},
            {"id": 2, "file": "a", "lo": 2, "hi": 4},
            {"id": 6, "file": "a", "lo": 2, "hi": 4},
        ]
        self.assertEqual(
            overlaps.overlaps_by_id(parsed(rows), stored_file),
            {
                9: [{"id": 2, "rel": "inside"}, {"id": 6, "rel": "inside"}],
                2: [{"id": 9, "rel": "contains"}, {"id": 6, "rel": "contains"}],
                6: [{"id": 9, "rel": "contains"}, {"id": 2, "rel": "inside"}],
            },
        )

    @given(
        st.lists(
            st.tuples(st.integers(1, 30), st.integers(1, 12), st.integers(0, 9), st.sampled_from("ab")), max_size=25
        )
    )
    def test_every_pair_is_judged_as_if_each_were_compared_with_each(self, drawn):
        """For any pins - ids in any order and even repeated (a hand-edited file), nested, touching and equal ranges,
        two files - the answer is what comparing all pairs gives, file by file and in the pins' order, entry order
        included."""
        pins = parsed({"id": pid, "file": f, "lo": lo, "hi": lo + more} for pid, lo, more, f in drawn)
        expected = {pin.core.pid: [] for pin in pins}
        files = dict.fromkeys(stored_file(pin) for pin in pins)
        for a, b in (
            pair for f in files for pair in itertools.combinations(pins, 2) if {*map(stored_file, pair)} == {f}
        ):
            (x, p), (y, q) = ((pin.core.pid, pin.core.place) for pin in (a, b))
            rel = overlaps.range_rel(p.lo, p.hi, q.lo, q.hi)
            if rel is None:
                continue
            if (p.lo, p.hi) == (q.lo, q.hi):
                rel = "contains" if x < y else "inside"
            expected[x].append({"id": y, "rel": rel})
            expected[y].append({"id": x, "rel": {"inside": "contains", "contains": "inside"}.get(rel, rel)})
        self.assertEqual(overlaps.overlaps_by_id(pins, stored_file), expected)

    def test_many_pins_apart_are_judged_in_time_in_proportion_to_their_number(self):
        """10,000 open pins of one file, each on lines of its own, are fifty million pairs: a pin is compared only with
        the pins that start before it ends, not with every other."""
        pins = parsed({"id": i, "file": "a", "lo": 3 * i, "hi": 3 * i + 1} for i in range(1, 10_001))
        started = time.process_time()  # a busy machine lengthens the wait, not the work
        rel = overlaps.overlaps_by_id(pins, stored_file)
        self.assertLess(time.process_time() - started, cpu_budget(0.6))
        self.assertEqual(sum(map(len, rel.values())), 0)

    def test_selection_relation_names_equal_separately(self):
        """A new selection has no id, so an identical range is "equal"; the others are as between pins."""
        self.assertEqual(
            [overlaps.selection_rel(*c) for c in ((4, 9, 4, 9), (5, 6, 4, 9), (3, 10, 4, 9), (8, 12, 4, 9))],
            ["equal", "inside", "contains", "partial"],
        )
        self.assertIsNone(overlaps.selection_rel(10, 12, 4, 9))

    def test_overlaps_for_range_lists_open_pins_of_that_file(self):
        """Only open line pins counted in the same file and overlapping the range, with their range and relation."""
        rows = [
            {"id": 1, "file": "a", "lo": 4, "hi": 9},
            {"id": 2, "file": "b", "lo": 4, "hi": 9},
            {"id": 3, "file": "a", "lo": 4, "hi": 9, "done": True},
            {"id": 4, "file": "a", "lo": 20, "hi": 21},
        ]
        self.assertEqual(
            overlaps.overlaps_for_range("a", 4, 9, parsed(rows), stored_file),
            [{"id": 1, "lo": 4, "hi": 9, "rel": "equal"}],
        )


class AnchorResync(unittest.TestCase):
    """follow_anchor and resync: lines follow the anchor; the record says how, and only changes when it must."""

    def pin(self, lo=2, hi=3, **extra):
        """An open pin on LINES lo..hi with its anchor, synced at mtime 100."""
        return dict(
            {
                "id": 1,
                "file": "/ms/main.tex",
                "lo": lo,
                "hi": hi,
                "anchor": anchor_of(LINES, lo, hi),
                "synced_at": 100.0,
                "rev": 2,
            },
            **extra,
        )

    def test_resync_leaves_a_pin_alone_when_the_file_is_not_newer(self):
        """synced_at is the time of the stored file: nothing to do (None)."""
        self.assertIsNone(resync_record(self.pin(), LINES, [norm(t) for t in LINES], 100.0, "/ms/main.tex"))

    def test_resync_follows_a_file_whose_time_went_back(self):
        """An older version is copied over the file with its time: another time is another text."""
        edited = ["inserted"] + LINES
        new = resync_record(self.pin(), edited, [norm(t) for t in edited], 50.0, "/ms/main.tex")
        self.assertEqual((new["lo"], new["hi"], new["synced_at"]), (3, 4, 50.0))

    def test_resync_moves_lines_bumps_rev_and_keeps_key_order(self):
        """A newer file with lines moved: lo/hi follow, sync "moved +1", rev+1, synced_at; the input is not changed and
        the copy keeps the stored key order (pins.jsonl bytes)."""
        r = self.pin(stale=True)
        edited = ["inserted"] + LINES
        new = resync_record(r, edited, [norm(t) for t in edited], 200.0, "/ms/main.tex")
        self.assertEqual(
            (new["lo"], new["hi"], new["sync"], new["rev"], new["synced_at"]), (3, 4, "moved +1", 3, 200.0)
        )
        self.assertNotIn("stale", new)
        self.assertEqual(list(new), ["id", "file", "lo", "hi", "anchor", "synced_at", "rev", "sync"])
        self.assertEqual(r["lo"], 2)

    def test_resync_unmoved_lines_keep_rev(self):
        """A newer file whose pinned lines did not move: sync "ok", synced_at updated, rev unchanged."""
        new = resync_record(self.pin(), LINES, [norm(t) for t in LINES], 200.0, "/ms/main.tex")
        self.assertEqual((new["lo"], new["hi"], new["sync"], new["rev"], new["synced_at"]), (2, 3, "ok", 2, 200.0))

    def test_resync_lost_anchor_marks_stale(self):
        """The anchor's lines are gone: stale, sync "lost", rev+1, the old numbers kept."""
        edited = [t for t in LINES if t not in ("alpha line one", "beta line two")]
        new = resync_record(self.pin(), edited, [norm(t) for t in edited], 200.0, "/ms/main.tex")
        self.assertEqual((new["lo"], new["hi"], new["stale"], new["sync"], new["rev"]), (2, 3, True, "lost", 3))

    def test_resync_backfills_a_legacy_anchor_only_from_its_own_file(self):
        """A pin without an anchor gets one from its stored file, never from a located file it does not name."""
        legacy = {"id": 1, "file": "/ms/main.tex", "lo": 2, "hi": 3}
        new = resync_record(legacy, LINES, [norm(t) for t in LINES], 50.0, "/ms/main.tex")
        self.assertEqual((new["anchor"], new["synced_at"]), (anchor_of(LINES, 2, 3), 50.0))
        self.assertIsNone(resync_record(legacy, LINES, [norm(t) for t in LINES], 50.0, "/new/main.tex"))

    def test_resync_counts_a_null_synced_at_as_never_synced(self):
        """A record the check accepts may store synced_at: null; it reads as 0, so a newer file re-matches the pin
        (the raw read compared None with the mtime and raised on every request)."""
        new = resync_record(self.pin(synced_at=None), LINES, [norm(t) for t in LINES], 200.0, "/ms/main.tex")
        self.assertEqual((new["sync"], new["synced_at"], new["rev"]), ("ok", 200.0, 2))

    def test_resync_blank_anchor_has_nothing_to_follow(self):
        """A pin that selected only blank lines (empty anchor) is never re-matched."""
        self.assertIsNone(resync_record(self.pin(anchor={}), LINES, [norm(t) for t in LINES], 999.0, "/ms/main.tex"))

    def test_resync_moved_record_rematches_when_anchor_no_longer_holds_and_records_the_file(self):
        """Located elsewhere (moved checkout) with synced_at not older: kept while the anchor holds at lo; re-matched,
        with `file` set to the located path, once it does not."""
        nlines = [norm(t) for t in LINES]
        self.assertIsNone(resync_record(self.pin(), LINES, nlines, 50.0, "/new/main.tex"))
        shifted = ["x"] + LINES
        new = resync_record(self.pin(), shifted, [norm(t) for t in shifted], 50.0, "/new/main.tex")
        self.assertEqual((new["lo"], new["file"], new["synced_at"]), (3, "/new/main.tex", 50.0))
        self.assertNotIn("file_rel", new)


def figure(tag, caption):
    """A float figure whose structure lines repeat in every figure and whose image and caption name it."""
    return [
        "\\begin{figure}[t]",
        "\\centering",
        "\\includegraphics[width=\\linewidth]{figs/%s}" % tag,
        "\\caption{%s}" % caption,
        "\\end{figure}",
    ]


FILLER = ["Filler sentence number %d keeps the lines apart." % i for i in range(25)]
ALPHA = figure("alpha-1", "Measured coefficient of performance over the winter season.")
BETA = figure("beta-2", "Defrost cycles counted per night during the cold spell.")
MIDDLE = "The second figure shows the defrost cycles recorded at night."
# Four table rows, and four list items, that keep half of each other's words, between two lines of their own.
ROWS = [
    "The buildings under study.",
    *(
        "| %s office tower | air source heat pump | %s |" % row
        for row in (("Seoul", "1420 | 34.1"), ("Busan", "1450 | 41.0"), ("Daegu", "940 | 47.5"), ("Jeju", "480 | 24.9"))
    ),
    "The table ends here.",
]
ITEMS = [
    "The buildings under study.",
    *(
        "- The %s building uses a heat pump with a supply temperature of %d degrees." % item
        for item in (("office", 34), ("school", 40), ("hotel", 45), ("clinic", 48))
    ),
    "The list ends here.",
]
# 1-2 paragraph, 4-8 alpha, 10 middle paragraph, 12-16 beta, 18 closing paragraph.
DOC = (
    ["Heat pumps move heat from a cold source to a warm sink.", "Their efficiency depends on the lift between them."]
    + [""]
    + ALPHA
    + ["", MIDDLE, ""]
    + BETA
    + ["", "We close with the limits of the measurement campaign."]
)


# The sentences of one paragraph, no word of one in another.
PARAGRAPH = [
    "Heating demand measured in Seoul follows outdoor temperature closely.",
    "Occupants override thermostats during cold mornings.",
    "Ventilation losses dominate older apartment blocks.",
    "Retrofitted windows cut infiltration by nearly half.",
]


def align(rows, first):
    """An align environment of rows numbered from first, each row its own line."""
    return (
        ["\\begin{align}"]
        + ["a_{%d} &= b_{%d} + c \\\\" % (k, k) for k in range(first, first + rows)]
        + ["\\end{align}"]
    )


# Lines of which a small file soon holds several alike: blank, a comment, a structure, one word apart.
FEW_LINES = st.sampled_from(
    ["", "a", "b c", "% a", r"\begin{x}", r"\end{x}", "a b c d", "a b x d", "  a", "one two three", "one two six"]
)


class DiffFollow(unittest.TestCase):
    """follow_by_diff: a range of the previous copy carried to the file now, only when the diff can vouch for it."""

    def test_indented_lines_are_the_same_lines(self):
        """An equation is put into an environment, every line of it indented, and one line is edited: the others say what
        they said, though each says too little for its words to vouch for the range."""
        prev = [FILLER[0], "\\begin{align}", "a &= b \\\\", "c &= d", "\\end{align}", FILLER[1]]
        block = ["  \\begin{align}", "    a &= b \\\\", "    c &= d + e", "  \\end{align}"]
        now = [FILLER[0], "\\begin{proof}", *block, "\\end{proof}", FILLER[1]]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 2, 5), (3, 6))

    def test_a_whole_file_indented_is_the_same_file(self):
        """A long file put into an environment by a formatter, one line of the pinned block edited in the same save: the
        run of changed lines is too long to be compared line by line, and the lines are still known."""
        prev = [line for k in range(300) for line in ("Item %d is." % k, "x = %d" % k, "y = 0")]
        now = ["  " + line for line in prev]
        now[401] = "  z = 7"
        self.assertEqual(followed_lines.follow_by_diff(prev, ["Opening.", *now], 400, 402), (401, 403))

    def test_many_pins_of_a_rewritten_file_do_not_read_it_anew_each(self):
        """Every line of a long file is replaced by another text: five hundred pins are lost by one reading of the file
        that they share, not by one each."""
        n = 30_000
        prev = ["Sentence %d tells one more thing." % k for k in range(n)]
        now = ["%d other words stand here now." % k for k in range(n)]
        diff = line_diff.line_diff(prev, now)
        self.assertIsNone(followed_lines.follow_by_diff(prev, now, 1, 1, diff))
        started = time.process_time()
        for lo in range(2, n, n // 500):
            self.assertIsNone(followed_lines.follow_by_diff(prev, now, lo, lo, diff))
        self.assertLess(time.process_time() - started, cpu_budget(1.0))

    def test_a_long_range_of_one_repeated_line_is_not_sought_at_every_line(self):
        """A lost pin on thousands of lines alike, in a file of nothing else: whether its text is back is not compared
        at each of the file's lines under the pin lock, and the pin stays lost."""
        lines = ["\\\\"] * 30_000
        started = time.process_time()
        self.assertFalse(line_diff.Previous(lines, lines).as_often(lines[:6_000]))
        self.assertLess(time.process_time() - started, cpu_budget(0.5))

    def test_a_long_line_of_brackets_is_compared_in_the_time_its_length_takes(self):
        """Data pasted into one line of the manuscript, every other sign of it a bracket that nothing closes, gets one
        sign more: the lines are compared under the pin lock."""
        line = "a[" * 50_000
        started = time.process_time()
        followed_lines.follow_by_diff(["x", line, "y"], ["x", line + "b", "y"], 2, 2)
        self.assertLess(time.process_time() - started, cpu_budget(1.5))

    def test_a_paragraph_of_one_long_line_is_followed_among_others_edited_with_it(self):
        """A manuscript that writes a paragraph on one line, as those edited in a browser do: three neighbours of six
        hundred words each are edited in one save and another arrives among them, so only their words tell which is the
        pinned one."""
        rng = random.Random(4)
        words = ["".join(rng.choices("abcdefghijklmnop", k=rng.randint(2, 9))) for _ in range(900)]
        prev = [" ".join(rng.choices(words, k=600)) + "." for _ in range(7)]
        now = [
            " ".join(word if rng.random() > 0.1 else "other" for word in line.split()) if 2 <= n <= 4 else line
            for n, line in enumerate(prev)
        ]
        now.insert(3, " ".join(rng.choices(words, k=600)))
        self.assertEqual([followed_lines.follow_by_diff(prev, now, k, k) for k in (3, 4, 5)], [(3, 3), (5, 5), (6, 6)])

    def test_blank_lines_with_nothing_kept_around_them_are_lost(self):
        """A range that says nothing, in a file of which no line is left, is on no line - whatever is there now."""
        for prev, now, line in (([""], [], 1), (["", ""], ["b"], 1), (["a", "", "c"], ["x", "y"], 2)):
            with self.subTest(prev=prev, now=now):
                self.assertIsNone(followed_lines.follow_by_diff(prev, now, line, line))

    def test_a_range_that_begins_with_a_blank_line_is_not_followed_past_the_top(self):
        """The blank line went from the top of the file: the range begins at the first line now."""
        prev = ["", "one two six four five", "one two six four five", "a b x d", "b c"]
        self.assertEqual(followed_lines.follow_by_diff(prev, prev[1:], 1, 3), (1, 2))

    @given(st.lists(FEW_LINES, min_size=1, max_size=9), st.lists(FEW_LINES, max_size=9), st.booleans(), st.data())
    @settings(max_examples=1500, deadline=None)
    def test_a_range_goes_to_lines_the_file_has(self, prev, other, rewritten, data):
        """Whatever a file of few and repeated lines became, a range is on lines of it or lost."""
        now = other if rewritten else [line for line in prev if data.draw(st.integers(0, 4))]
        lo = data.draw(st.integers(1, len(prev)))
        found = followed_lines.follow_by_diff(prev, now, lo, data.draw(st.integers(lo, len(prev))))
        if found is not None:
            self.assertTrue(1 <= found[0] <= found[1] <= len(now), found)

    def test_a_long_range_is_followed_by_its_ends(self):
        """A chapter of many reworded paragraphs is pinned, and its last two lines become four, of which the last is the
        old last one reworded: the chapter is too long to be compared as a whole, and the lines after its last unchanged
        one are not. So it is with the chapter at the end of the file and before a neighbour that was reworded too."""
        body = [
            "Paragraph %d says that %s." % (k, " ".join("w%d" % (k * j % 97) for j in range(40))) for k in range(60)
        ]
        end = ["One line of heat pumps here.", "Two lines of cold water there."]
        end_now = ["Something else.", "More of it.", "And more.", "Two lines of cold water now there."]
        prev = ["Opening line.", "\\section{Heat}", *body, *end]
        now = ["Opening line.", "", "\\section{Heat pumps}"]
        now += [line if k % 3 else line.replace("says", "tells") for k, line in enumerate(body)] + end_now
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 2, 64), (3, 67))
        beside, beside_now = ["Boilers burn gas.", FILLER[0]], ["Boilers burn oil.", FILLER[0]]
        self.assertEqual(followed_lines.follow_by_diff([*prev, *beside], [*now, *beside_now], 2, 64), (3, 67))

    def test_an_edited_line_of_any_script_is_followed_beside_an_edited_neighbour(self):
        """One word changes in a line and in the one above it, in scripts other than Latin and Hangul, in accented words
        and in a formula: the line is lost in none of them."""
        for name, (above, line), (above_now, line_now) in (
            (
                "Russian",
                ("Котлы сжигают природный газ.", "Насосы переносят тепло из холодного источника."),
                ("Котлы сжигают только газ.", "Насосы переносят тепло из ледяного источника."),
            ),
            (
                "Chinese",
                ("锅炉燃烧天然气。", "热泵从低温热源吸收热量。"),
                ("锅炉燃烧煤气。", "热泵从低温空气吸收热量。"),
            ),
            (
                "Portuguese",
                ("O gás é caro.", "A água é fria e o chão não é."),
                ("O óleo é caro.", "A água é fria e o pé não é."),
            ),
            ("formula", ("a = b + c", "E = m c^2 + k T"), ("a = b - c", "E = m c^2 + h T")),
        ):
            with self.subTest(name):
                prev = [FILLER[0], above, line, FILLER[1]]
                now = [FILLER[0], "", above_now, line_now, FILLER[1]]
                self.assertEqual(followed_lines.follow_by_diff(prev, now, 3, 3), (4, 4))

    def test_a_heading_moved_a_level_down_is_followed(self):
        """\\section becomes \\subsection and the label below it changes: the title's two words are still there."""
        prev = [FILLER[0], "\\section{Heat pumps}", "\\label{sec:hp}", FILLER[1]]
        now = [FILLER[0], "\\subsection{Heat pumps}", "\\label{sub:hp}", FILLER[1]]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 2, 2), (2, 2))

    def test_the_end_of_a_proof_is_followed_below_a_reworded_line(self):
        """A line that every proof has stays where it is while the lines around it are edited: the reworded line above it
        vouches for it."""
        prev = [FILLER[0], "Hence the bound holds for all n.", "\\end{proof}", "Next we show the converse.", FILLER[1]]
        now = [FILLER[0], "Hence the bound holds for every n.", "\\end{proof}", "We now show the converse.", FILLER[1]]
        self.assertEqual(followed_lines.follow_by_diff([*prev, "\\end{proof}"], [*now, "\\end{proof}"], 3, 3), (3, 3))

    def test_lines_inserted_above_move_the_range(self):
        """Twenty-five lines above two figures with the same structure lines: beta's pin goes to beta, not alpha."""
        self.assertEqual(followed_lines.follow_by_diff(DOC, FILLER + DOC, 12, 16), (37, 41))

    def test_a_deleted_figure_is_lost(self):
        """Beta and its blank line are gone: no line of the range survives, and alpha is not taken for it."""
        now = DOC[:11] + DOC[17:]
        self.assertIsNone(followed_lines.follow_by_diff(DOC, now, 12, 16))

    def test_an_edited_one_line_paragraph_is_followed(self):
        """The only line of a pinned paragraph is reworded keeping most of its words: the pin stays on it."""
        now = list(DOC)
        now[9] = "The second figure now shows the defrost cycles recorded at night and noon."
        self.assertEqual(followed_lines.follow_by_diff(DOC, now, 10, 10), (10, 10))

    def test_an_in_place_replacement_is_lost(self):
        """Beta replaced by another figure in its place: its structure lines pair, but no line only beta held does,
        and the new image path is not likeness - the pin does not follow onto the new figure."""
        gamma = figure("gamma-7", "Something entirely different about the compressor sound.")
        now = DOC[:11] + gamma + DOC[16:]
        self.assertIsNone(followed_lines.follow_by_diff(DOC, now, 12, 16))

    def test_a_one_word_line_pin_follows_through_its_neighbours(self):
        """A pin on beta's \\centering alone, a line every figure holds: the run of paired lines around it reaches
        beta's image line, which occurs once, so lines inserted above carry it."""
        self.assertEqual(followed_lines.follow_by_diff(DOC, FILLER + DOC, 13, 13), (38, 38))

    def test_a_cell_that_reads_as_its_neighbours_follows_between_two_lines_that_stay(self):
        """In a Word or HWP document each cell is a line, and a row of a form reads 0, 0, 0. Nothing between the names
        of two rows changed, so each cell is the one it was, at the end of the document as well."""
        row = ["0"] * 7
        prev = ["Before the table.", "Heating", *row, "Cooling", *row]
        for now in (["New.", *prev], ["Before the table.", "New.", *prev[1:]]):
            got = [followed_lines.follow_by_diff(prev, now, n, n) for n in range(2, len(prev) + 1)]
            self.assertEqual(got, [(n + 1, n + 1) for n in range(2, len(prev) + 1)])
        self.assertEqual(followed_lines.follow_by_diff(prev, [*prev, "New."], 6, 6), (6, 6))
        now = ["New first line.", *prev[1:]]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 5, 7), (5, 7))

    def test_a_cell_at_the_edge_of_the_document_follows_when_that_edge_stays(self):
        """No line before the first cell, or behind the last one, is there to tell it by: the document's own edge is."""
        prev = [*["0"] * 6, "A line", "0", "B line"]
        self.assertEqual(followed_lines.follow_by_diff(prev, [*prev, "New."], 1, 1), (1, 1))
        prev.reverse()
        self.assertEqual(followed_lines.follow_by_diff(prev, ["New.", *prev], 9, 9), (10, 10))

    def test_a_cell_that_reads_as_its_neighbours_is_lost_when_their_number_changes(self):
        """One 0 of the row is gone, or one more is there, and nothing says which: a cell in the middle is lost."""
        prev = ["Before the table.", "Heating", *["0"] * 7, "Cooling", "After."]
        for number in (6, 8):
            now = ["Before the table.", "Heating", *["0"] * number, "Cooling", "After."]
            self.assertIsNone(followed_lines.follow_by_diff(prev, now, 6, 6))
            self.assertIsNone(followed_lines.follow_by_diff(prev[:9], now[: number + 2], 6, 6))
            self.assertIsNone(followed_lines.follow_by_diff(prev[2:], now[2:], 4, 4))

    def test_a_moved_block_is_found_where_it_arrived(self):
        """The middle paragraph cut and pasted after the closing paragraph: found where it arrived."""
        now = DOC[:9] + DOC[11:] + [MIDDLE]
        self.assertEqual(followed_lines.follow_by_diff(DOC, now, 10, 10), (len(now), len(now)))

    def test_a_figure_that_changes_places_with_another_is_followed(self):
        """Alpha and beta change places. The lines every figure holds stay paired where they were, so the diff sees two
        figures replaced in place, but each stands whole in one other place: its pin goes there."""
        now = DOC[:3] + BETA + DOC[8:11] + ALPHA + DOC[16:]
        self.assertEqual(followed_lines.follow_by_diff(DOC, now, 12, 16), (4, 8))
        self.assertEqual(followed_lines.follow_by_diff(DOC, now, 4, 8), (12, 16))

    def test_a_figure_moved_beside_a_copy_of_itself_is_lost(self):
        """Beta moved to two places at once: nothing tells which of the copies is the pin's."""
        now = DOC[:3] + BETA + DOC[8:11] + ALPHA + DOC[16:] + ["", *BETA]
        self.assertIsNone(followed_lines.follow_by_diff(DOC, now, 12, 16))

    def test_a_block_that_already_had_a_twin_is_not_relocated(self):
        """The middle paragraph also stood after the closing one; deleting the pinned one leaves the twin, which is
        paired with its own old self and so is not taken for the pinned one."""
        prev = DOC + [MIDDLE]
        now = DOC[:9] + DOC[11:] + [MIDDLE]
        self.assertIsNone(followed_lines.follow_by_diff(prev, now, 10, 10))

    def test_rows_cut_from_an_align_shrink_the_range(self):
        """Six of eight rows cut from an align followed by another align: the range ends at its own \\end{align}."""
        prev = FILLER[:10] + align(8, 0) + ["Between the two systems."] + align(4, 20)
        now = FILLER[:10] + align(8, 0)[:3] + align(8, 0)[9:] + ["Between the two systems."] + align(4, 20)
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 11, 20), (11, 14))

    def test_a_figure_inserted_right_before_does_not_stretch_the_range(self):
        """Beta inserted just before the pinned alpha: the shared start pairs alpha's first lines with beta's, but
        alpha's own lines stand whole after beta, so the pin stays on alpha alone."""
        prev = [FILLER[0]] + ALPHA + [FILLER[1]]
        now = [FILLER[0]] + BETA + ALPHA + [FILLER[1]]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 2, 6), (7, 11))

    def test_a_line_every_figure_holds_is_not_taken_for_a_moved_block(self):
        """Beta deleted and a table added above alpha with its own \\centering, which no line pairs with: a pin on
        beta's \\centering, a line alpha holds too, is lost rather than moved onto the table's."""
        table = ["\\begin{table}[t]", "\\centering", "\\begin{tabular}{ll}", "a & b \\\\", "\\end{tabular}"]
        now = DOC[:3] + table + ["\\end{table}", ""] + DOC[3:11] + DOC[17:]
        self.assertIsNone(followed_lines.follow_by_diff(DOC, now, 13, 13))

    def test_a_line_moved_away_is_followed_rather_than_its_lookalike(self):
        """The pinned line is moved three lines down and a line of nearly the same words takes its place: the pin
        goes where its own line arrived."""
        prev = ["Monthly heating costs for winter"] + FILLER[:4]
        now = ["Monthly heating costs for summer"] + FILLER[:3] + ["Monthly heating costs for winter"] + FILLER[3:4]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 1, 1), (5, 5))

    def test_a_long_run_of_one_repeated_line_is_checked_in_linear_time(self):
        """Twenty thousand equal lines between two unique ones, one line appended: carried, and each line's run is
        not rescanned for every line of it."""
        n = 20000
        prev = ["Unique first line."] + ["same line"] * n + ["Unique last line."]
        started = time.process_time()
        self.assertEqual(followed_lines.follow_by_diff(prev, prev + ["Appended."], 2, n + 1), (2, n + 1))
        self.assertLess(time.process_time() - started, cpu_budget(2.0))

    def test_a_line_inserted_that_the_range_already_holds_stays_inside_it(self):
        """A second \\midrule added inside a pinned table: the range holds one of its lines twice, which is not two
        copies of the table, so it keeps both ends."""
        table = ["\\begin{tabular}{ll}", "\\toprule", "a & b \\\\", "\\midrule", "c & d \\\\", "\\bottomrule"]
        prev = [FILLER[0]] + table + ["\\end{tabular}", FILLER[1]]
        now = prev[:6] + ["\\midrule"] + prev[6:]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 2, 8), (2, 9))

    def test_a_range_keeps_a_line_of_its_own_across_a_blank_line_alone(self):
        """Two lines of a range change places and a blank line comes between them: all of the range is still there and
        nothing else. A new line behind the blank one belongs to another paragraph, and the range does not reach over it."""
        prev = [FILLER[0], "First line.", "Second line.", "Third line.", FILLER[1]]
        now = [prev[0], prev[2], "", prev[1], prev[3], prev[4]]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 2, 4), (2, 5))
        now[2:3] = ["Another text here.", ""]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 2, 4), (5, 6))

    def test_a_range_starts_at_the_line_that_keeps_its_words_when_lines_arrive_after_it(self):
        """The first line and the neighbour above it are replaced by three: counted in lines the range would start at the
        last of them; its words say that it starts at the first."""
        prev = ["Solar panels made power.", "Heat pumps carry heat from a cold source.", "\\medskip", "\\medskip"]
        now = ["Heat pumps carry heat from a colder source.", "A new sentence arrives.", "One more here.", *prev[2:]]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 2, 3), (1, 4))

    def test_a_neighbour_reworded_alike_does_not_take_the_pin(self):
        """Two sentences that differ in their subject are rewritten as three: the pinned control-group sentence keeps
        no word, while the treatment-group one now shares half of its words. Words cannot tell a rewording from a
        neighbour, so the pin is lost rather than put on the treatment group, even with a line of its own kept
        beside it."""
        prev = [FILLER[0], "Treatment group improved", "Control group showed no improvement", FILLER[1]]
        now = [FILLER[0], "Trial results", "Treatment group showed improvement", "Controls remained stable", FILLER[1]]
        self.assertIsNone(followed_lines.follow_by_diff(prev, now, 3, 3))
        self.assertIsNone(followed_lines.follow_by_diff(prev, now, 3, 4))

    def test_a_deleted_row_does_not_go_to_the_reworded_row_beside_it(self):
        """A row is deleted and the row next to it, which holds half its words, is edited in the same save: the line
        left is the neighbour's, so the deleted row's pin is lost and the neighbour's follows its own row."""
        for rows in (ROWS, ITEMS):
            for gone, kept in ((1, 2), (2, 1), (2, 3), (3, 2)):
                now = [r for n, r in enumerate(rows) if n != gone]
                now[now.index(rows[kept])] = rows[kept].replace("4", "7")
                with self.subTest(row=rows[gone], beside=rows[kept]):
                    self.assertIsNone(followed_lines.follow_by_diff(rows, now, gone + 1, gone + 1))

    def test_rows_that_change_places_and_are_both_reworded_take_their_pins_along(self):
        """Two rows change places and a number changes in each: each pin goes with the name of its row."""
        for rows in (ROWS, ITEMS):
            now = [rows[0], rows[2].replace("4", "7"), rows[1].replace("4", "7"), *rows[3:]]
            self.assert_goes(rows, now, {2: 3, 3: 2})

    def test_a_range_whose_last_row_is_deleted_does_not_take_in_the_row_after_it(self):
        """A range of two rows loses its last one while the row after it is edited: the line where the range would
        end is that row, not the range's, so the pin is on the row that is left; the same above its first row."""
        now = [ROWS[0], ROWS[1], ROWS[3].replace("4", "7"), *ROWS[4:]]
        self.assertEqual(followed_lines.follow_by_diff(ROWS, now, 2, 3), (2, 2))
        now = [ROWS[0], ROWS[1].replace("4", "7"), ROWS[3], *ROWS[4:]]
        self.assertEqual(followed_lines.follow_by_diff(ROWS, now, 3, 4), (3, 3))

    def test_a_neighbour_reworded_into_the_middle_of_a_range_does_not_vouch_for_it(self):
        """The three pinned rows are replaced by other text around the row that followed them, edited: that row holds
        half the words of the pinned one it stands in for, but it is not the range's, so nothing vouches for it."""
        reworded = ROWS[4].replace("4", "7")
        now = [ROWS[0], "Everything here is new.", reworded, "Nothing above remains.", "All of it is gone.", ROWS[5]]
        self.assertIsNone(followed_lines.follow_by_diff(ROWS, now, 2, 4))

    def test_alike_rows_all_reworded_in_place_keep_their_pins(self):
        """A number changes in every row and no row moves: each pin stays on its own row, however alike the rows are
        - also when the rows differ in that number alone and nothing but their place tells them apart."""
        runs = [ROWS[0], *("| heat pump test bench run | %d |" % n for n in (12, 13, 14)), ROWS[5]]
        for rows, now in ((ROWS, [r.replace("4", "7") for r in ROWS]), (runs, [r.replace("1", "2") for r in runs])):
            for lo in range(2, len(rows)):
                with self.subTest(row=rows[lo - 1]):
                    self.assertEqual(followed_lines.follow_by_diff(rows, now, lo, lo), (lo, lo))

    def test_a_table_run_again_keeps_the_pin_of_every_row(self):
        """Every number of a table is redrawn in place, and a row's new ones are its neighbour's old ones: the names of
        the rows did not move, so each pin, of a row or of two, stays on its own."""
        kinds = {
            "decimals": (
                "%s & office & heat pump & cooling & %.1f & %.1f \\\\",
                (3.1, 4.2, 3.6, 4.8, 2.9, 3.7, 3.3, 4.4),
            ),
            "integers": ("| %s | office | heat pump | cooling | %d | %d |", (12, 34, 15, 38, 18, 41, 21, 45)),
            "sentences": (
                "The %s office lost %d kW of heating and %d kW of hot water in all.",
                (29, 5, 72, 7, 40, 6, 33, 9),
            ),
        }
        for kind, (row, values) in kinds.items():
            old, new = values[:6], values[2:]
            table, again = (
                [FILLER[0], *(row % (n, *v[2 * k : 2 * k + 2]) for k, n in enumerate(("Seoul", "Busan", "Daegu")))]
                for v in (old, new)
            )
            for lo, hi in ((2, 2), (3, 3), (4, 4), (2, 3), (3, 4)):
                with self.subTest(kind=kind, lo=lo, hi=hi):
                    self.assertEqual(followed_lines.follow_by_diff(table, again, lo, hi), (lo, hi))

    def test_a_row_whose_kinds_become_its_neighbours_keeps_its_pin_by_its_name(self):
        """The kinds in every row are redrawn and one row now says all its neighbour said but the name. Other rows say
        those kinds too, so together they say less of the row than the name only it had, and its pin stays. A mention
        of the name in a paragraph edited in the same save does not take it away."""
        row = "The %s wall is built of %s, stands in %s air and was measured over one winter."
        kinds = [("steel", "dry"), ("brick", "humid"), ("steel", "dry"), ("brick", "humid")]
        prev, now = (
            [
                first,
                *(row % (city, *kind) for city, kind in zip(("Seoul", "Busan", "Daegu", "Ulsan"), order, strict=True)),
            ]
            for first, order in (
                ("We say first why the Seoul wall was chosen.", kinds),
                ("We say first why the Seoul wall was picked.", kinds[1:] + kinds[:1]),
            )
        )
        self.assert_goes(prev, now, {lo: lo for lo in (2, 3, 4, 5)})

    def test_a_kind_that_other_rows_say_too_is_not_a_name(self):
        """A row is deleted and the next one now says the kind the deleted one said: a third row says it as well, so
        it tells nothing, and the deleted row's pin is lost."""
        row = "The %s wall is built of %s and was measured over one full winter season."
        prev = [FILLER[0], *(row % r for r in (("Seoul", "steel"), ("Busan", "brick"), ("Daegu", "steel")))]
        now = [prev[0], row % ("Busan", "steel"), prev[3]]
        self.assertIsNone(followed_lines.follow_by_diff(prev, now, 2, 2))
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 4, 4), (3, 3))

    def test_rows_named_by_words_other_rows_say_take_their_pins_along(self):
        """Two rows change places and are both edited, and each is named by two words that other rows say as well: no
        word is the name of one row, but the two of them together are."""
        row = "The %s in %s runs an air source heat pump and needs %d kW of heating."
        places = [("school", "Seoul", 33), ("hotel", "Busan", 45), ("hotel", "Seoul", 62), ("school", "Busan", 19)]
        prev = [FILLER[0], *(row % place for place in places), FILLER[1]]
        now = [*prev[:1], prev[2].replace("45", "48"), prev[1].replace("33", "31"), *prev[3:]]
        self.assert_goes(prev, now, {2: 3, 3: 2})

    def assert_goes(self, prev, now, places):
        """Each pinned line of prev goes to the line of now given for it, or is lost where that is None."""
        for lo, place in places.items():
            with self.subTest(row=prev[lo - 1]):
                answer = None if place is None else (place, place)
                self.assertEqual(followed_lines.follow_by_diff(prev, now, lo, lo), answer)

    def nameless(self, rows):
        """A table of rows that say the same words but for two kinds and a value, between two paragraphs that stay."""
        row = "| heat pump test bench run over one winter | %s | %s | %d |"
        return [FILLER[0], *(row % drawn for drawn in rows), FILLER[1]]

    def test_rows_named_by_a_number_take_their_pins_along(self):
        """Two rows that only a number names, one of them with the best value in bold, change places while their other
        numbers are redrawn: the name went with the row, and so does its pin."""
        case = "  Case %d & air source heat pump & %d & %.1f \\\\"
        net = "ResNet-%d & trained on ImageNet from scratch & %s & %d \\\\"
        cases = [case % (1, 1420, 34.1), case % (2, 1450, 41.0)], [case % (2, 1390, 42.6), case % (1, 1475, 35.2)]
        nets = (
            [net % (50, "76.1", 25), net % (101, "\\textbf{77.4}", 44)],
            [net % (101, "77.2", 45), net % (50, "\\textbf{78.0}", 26)],
        )
        for rows, swapped in (cases, nets):
            self.assert_goes([FILLER[0], *rows, FILLER[1]], [FILLER[0], *swapped, FILLER[1]], {2: 3, 3: 2})

    def test_a_table_that_is_run_again_and_sorted_anew_keeps_its_pin(self):
        """Every value is new and the rows stand in the order of the new ones: the pin of all rows is on all of them,
        that of two on those two where they still stand side by side, and lost where another row came between."""
        prev = [
            FILLER[0],
            "Case 1 & 9.1 \\\\",
            "Case 2 & 7.4 \\\\",
            "Case 3 & 5.0 \\\\",
            "Case 4 & 2.2 \\\\",
            FILLER[1],
        ]
        now = [FILLER[0], "Case 3 & 8.7 \\\\", "Case 2 & 6.6 \\\\", "Case 4 & 4.8 \\\\", "Case 1 & 1.9 \\\\", FILLER[1]]
        for pin, place in {(2, 5): (2, 5), (3, 4): (2, 3), (2, 3): None, (4, 5): None}.items():
            with self.subTest(pin=pin):
                self.assertEqual(followed_lines.follow_by_diff(prev, now, *pin), place)

    def test_a_range_keeps_the_rows_that_are_left_of_it(self):
        """Rows leave a table that is run again: a range is on those of its rows that are still there, and lost with the
        last of them. A row that has another name now may be one of them, so nothing is said then."""
        prev = [
            FILLER[0],
            "Case 1 & 9.1 \\\\",
            "Case 2 & 7.4 \\\\",
            "Case 3 & 5.0 \\\\",
            "Case 4 & 2.2 \\\\",
            FILLER[1],
        ]
        now = [FILLER[0], "Case 4 & 4.8 \\\\", "Case 2 & 6.6 \\\\", FILLER[1]]
        for pin, place in {(2, 5): (2, 3), (3, 4): (3, 3), (4, 4): None, (2, 2): None}.items():
            with self.subTest(pin=pin):
                self.assertEqual(followed_lines.follow_by_diff(prev, now, *pin), place)
        renamed = [FILLER[0], "Case 4 & 4.8 \\\\", "Case 2 & 6.6 \\\\", "The third & 1.0 \\\\", FILLER[1]]
        self.assertIsNone(followed_lines.follow_by_diff(prev, renamed, 3, 4))

    def test_a_table_named_by_numbers_keeps_its_pins_when_run_again(self):
        """Every value of a table whose rows only a number names is redrawn in place, and with them which row is in
        bold or of a kind, or has no value: a row now says what its neighbour said, and still holds the number that
        names it."""
        bold = "ResNet-%d & trained on ImageNet from scratch & %s \\\\"
        last = "| Case %d | measured over a full winter season | %s | %d |"
        first = "| %s | Case %d | measured over a full winter season | %d |"
        missing = "| %s | Case %d | measured over a full winter season | %s |"
        tables = {
            "bold": (
                [bold % row for row in ((18, "70.1"), (50, "76.1"), (101, "\\textbf{77.4}"))],
                [bold % row for row in ((18, "71.0"), (50, "\\textbf{78.0}"), (101, "77.2"))],
            ),
            "kind last": (
                [last % row for row in ((1, "steel", 582), (2, "brick", 229), (3, "glass", 21))],
                [last % row for row in ((1, "brick", 209), (2, "glass", 555), (3, "steel", 87))],
            ),
            "kind first": (
                [first % row for row in (("steel", 1, 582), ("brick", 2, 229), ("glass", 3, 21))],
                [first % row for row in (("brick", 1, 209), ("glass", 2, 555), ("steel", 3, 87))],
            ),
            "value missing": (
                [missing % row for row in ((118, 1, "steel"), ("--", 2, "brick"), (127, 3, "glass"))],
                [missing % row for row in ((131, 1, "brick"), (127, 2, "glass"), ("--", 3, "steel"))],
            ),
        }
        for kind, (prev, now) in tables.items():
            with self.subTest(kind=kind):
                self.assert_goes([FILLER[0], *prev], [FILLER[0], *now], {2: 2, 3: 3, 4: 4})

    def test_a_year_changed_in_a_sentence_leaves_the_numbers_that_name_the_rows(self):
        """The save that runs a table again, or lets two of its rows change places, also changes the year in a sentence
        above it. The year is the first number of its line, as the ones that name the rows are of theirs, but it stands
        behind another word: the rows are told by their names as they are without it."""
        row = "| Case %d | measured over a full winter season | %s | %d |"
        year = "The tests of %d were made at two sites."
        before = [row % drawn for drawn in ((1, "steel", 582), (2, "steel", 229), (3, "glass", 21))]
        again = [row % drawn for drawn in ((1, "glass", 209), (2, "steel", 555), (3, "steel", 87))]
        swapped = [row % (2, "steel", 230), row % (1, "steel", 580), before[2]]
        prev = [year % 2019, *before]
        self.assert_goes(prev, [year % 2021, *again], {2: 2, 3: 3, 4: 4})
        self.assert_goes(prev, [year % 2021, *swapped], {2: 3, 3: 2, 4: 4})

    def test_rows_named_by_two_words_take_their_pins_along(self):
        """Rows named by a pair of words that other rows say too change places, or one is deleted, also with a line
        between them that stays, and every value and kind is redrawn: the pair went with its row, and so does its pin;
        that of the deleted row is lost."""
        row = "| %s | %s | air source heat pump | %s | %d |"
        prev = [("Sydney", "hotel", "brick", 582), ("Sydney", "school", "glass", 229), ("Pohang", "hotel", "brick", 21)]
        moved = [
            ("Sydney", "school", "brick", 209),
            ("Pohang", "hotel", "glass", 555),
            ("Sydney", "hotel", "steel", 87),
        ]
        for rule in ([], ["---"]):
            step = 1 + len(rule)
            before, after, less = (
                [FILLER[0], *(line for r in rows for line in (row % r, *rule)), FILLER[1]]
                for rows in (prev, moved, moved[:2])
            )
            with self.subTest(rule=rule):
                self.assert_goes(before, after, {2: 2 + 2 * step, 2 + step: 2, 2 + 2 * step: 2 + step})
                self.assert_goes(before, less, {2: None, 2 + step: 2, 2 + 2 * step: 2 + step})

    def test_a_deleted_row_is_lost_when_the_next_one_takes_its_kind(self):
        """A row that a number names is deleted and the next one now says the deleted one's kind, which no other row
        says: the number tells whose row is left, so the deleted row's pin is lost and the next one's follows."""
        row = "  Case %d & measured over a full winter season & %s & %d \\\\"
        prev = [FILLER[0], row % (1, "stone", 73), row % (2, "steel", 809), row % (3, "brick", 85), FILLER[1]]
        now = [FILLER[0], row % (2, "stone", 809), prev[3], FILLER[1]]
        self.assert_goes(prev, now, {2: None, 3: 2, 4: 3})

    def test_a_row_that_takes_the_kind_of_a_deleted_one_keeps_its_range(self):
        """The row above two pinned ones is deleted and the first of them now says its kind: it says more of what it said
        itself, so the range keeps both of its rows."""
        prev = [
            FILLER[0],
            "[Case 1], [stone], [brick], [118],",
            "[Case 2], [glass], [brick], [718],",
            "[Case 3], [timber], [timber], [619],",
            FILLER[1],
        ]
        now = [FILLER[0], "[Case 2], [stone], [brick], [718],", *prev[3:]]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 3, 4), (2, 3))

    def test_a_short_row_after_a_deleted_one_is_not_taken_into_the_range(self):
        """The last of two pinned rows is deleted and the next one now says the kinds of the deleted one: half of the
        pieces the row holds in its two versions are enough to know it by. A value measured again does not count against
        it, and one that stayed counts for it."""
        edits = {
            "measured again": (
                ["[Rome], [glass], [193],", "[Cusco], [brick], [546],", "[Munich], [steel], [241],"],
                "[Munich], [brick], [250],",
            ),
            "same value": (
                [
                    "[Rome], [hall], [clay], [stone], [193],",
                    "[Cusco], [barn], [brick], [timber], [546],",
                    "[Munich], [inn], [steel], [glass], [241],",
                ],
                "[Munich], [inn], [brick], [timber], [241],",
            ),
        }
        for kind, (rows, edited) in edits.items():
            with self.subTest(edit=kind):
                prev, now = ([FILLER[0], *lines, FILLER[1]] for lines in (rows, [rows[0], edited]))
                self.assertIsNone(followed_lines.follow_by_diff(prev, now, 2, 3))

    def test_a_last_line_without_a_word_follows_when_the_blank_line_below_goes(self):
        """The closing bracket of a pinned table gets a semicolon and the blank line under it is deleted: a blank line
        says nothing, so the new bracket is no rewording of it, and the range keeps its end."""
        table = ["#table(", "  columns: 2,", "  [Seoul], [office],", ")"]
        prev, now = [FILLER[0], *table, "", FILLER[1]], [FILLER[0], *table[:3], ");", FILLER[1]]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 2, 5), (2, 5))

    def test_rows_that_differ_in_numbers_drawn_anew_keep_their_pins(self):
        """List items that differ in small numbers alone are run again in place, and by chance a new line says nearly
        all that another item said: the save drew every column anew, so those numbers do not tell whose line it is."""
        row = "- %d pumps ran for %d hours on %d tanks of water."
        prev, now = (
            [FILLER[0], *(row % numbers for numbers in rows)]
            for rows in (((8, 7, 3), (7, 5, 3), (5, 7, 8)), ((2, 7, 3), (8, 9, 3), (1, 5, 3)))
        )
        self.assert_goes(prev, now, {2: 2, 3: 3, 4: 4})

    def test_rows_renumbered_after_a_swap_take_their_pins_along(self):
        """Two steps change places and are edited while their numbering stays with the place: the number is where it
        was, and the step is where its name is."""
        row = "| %d | %s | trained on ImageNet from scratch | %s | %d |"
        steps = [(1, "Cairo", "glass", 116), (2, "Suwon", "glass", 729), (3, "Nagoya", "brick", 142)]
        prev = [FILLER[0], *(row % step for step in steps)]
        now = [*prev[:2], row % (2, "Nagoya", "glass", 420), row % (3, "Suwon", "steel", 628)]
        self.assert_goes(prev, now, {2: 2, 3: 4, 4: 3})

    def test_rows_whose_values_were_exchanged_keep_their_pins(self):
        """The three values of two rows, entered in the wrong row, are exchanged: numbers beside numbers say nothing, so
        the name each row starts with outweighs what came from the other."""
        row = "  %s & measured over a full winter season & %d & %d & %d \\\\"
        values = [(690, 41, 77), (335, 58, 12)]
        prev, now = (
            [FILLER[0], *(row % (name, *v) for name, v in zip(("Graz", "Porto"), order, strict=True)), FILLER[1]]
            for order in (values, values[::-1])
        )
        self.assert_goes(prev, now, {2: 2, 3: 3})

    def test_a_row_as_near_to_two_others_keeps_its_pin(self):
        """Rows without a name are drawn again in place and one now says what two others said: it is no nearer to one
        than to the other, so nothing says that either came here, and the pin stays."""
        before = [("steel", "dry", 14), ("brick", "humid", 25), ("brick", "humid", 36), ("glass", "mixed", 47)]
        again = [("brick", "humid", 58), ("glass", "dry", 69), ("steel", "mixed", 71), ("glass", "humid", 82)]
        self.assert_goes(self.nameless(before), self.nameless(again), {2: 2})

    def test_a_row_as_near_to_its_own_old_self_as_to_another_keeps_its_pin(self):
        """Two rows that one number alone tells apart are run again in place, with that number drawn anew: the second one
        is as near to the first one's old self as to its own, and it stands where it stood."""
        before = [("brick", "stone", 5), ("timber", "brick", 2), ("timber", "brick", 7)]
        again = [("timber", "glass", 4), ("brick", "brick", 3), ("timber", "brick", 9)]
        self.assert_goes(self.nameless(before), self.nameless(again), {4: 4})

    def test_a_line_as_near_to_a_line_of_another_place_stays_the_ranges(self):
        """The second row of a table is deleted while the values of the first are drawn anew, there and in a second
        table with a row of the same name: that row is as near to the new one, but it is not of the place that lost a
        row, so it does not put in doubt whose the new one is."""
        rows = ["Seoul & retail block with two chillers & %d \\\\", "Busan & office tower on the quay & %d \\\\"]
        prev = [FILLER[0], rows[0] % 12, rows[1] % 15, FILLER[1], rows[0] % 21, rows[1] % 26]
        now = [FILLER[0], rows[0] % 41, FILLER[1], rows[0] % 91, rows[1] % 95]
        self.assert_goes(prev, now, {2: 2, 3: None, 5: 4, 6: 5})

    def test_a_range_is_told_by_the_nearest_of_its_lines(self):
        """The rows of a table are run again and the first of two pinned ones now says what the second said: the new line
        is nearest to a line of the range, though not to the first one, so the range stays."""
        before = [("steel", "glass", 4), ("timber", "clay", 2), ("steel", "timber", 8)]
        again = [("timber", "slate", 7), ("steel", "brick", 9), ("brick", "steel", 1)]
        prev, now = self.nameless(before), self.nameless(again)
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 3, 4), (3, 4))

    def test_a_row_under_a_new_name_is_followed_by_what_only_it_had(self):
        """A table is run again and one of its names is at no row now. Where another stands in its place, the pin stays
        when the row has the kind that only its own had, or a name that reads almost the same, and is lost when nothing
        says that it is the row: it left, and another one came."""
        rows = [("Seoul", "steel"), ("Busan", "brick"), ("Daegu", "steel"), ("Sydney", "steel")]

        def table(second, start):
            """The rows with another second one, their values counted up from a start."""
            named = [rows[0], second, *rows[2:]]
            return [
                FILLER[0],
                *("%s & %s & air source & %d kW \\\\" % (*row, start + n) for n, row in enumerate(named)),
                FILLER[1],
            ]

        for before, after, place in [
            (("Busan", "brick"), ("Ulsan", "brick"), (3, 3)),
            (("Gyeongju", "steel"), ("Gyeong-ju", "steel"), (3, 3)),
            (("Busan", "steel"), ("Cairo", "steel"), None),
        ]:
            with self.subTest(before=before, after=after):
                self.assertEqual(followed_lines.follow_by_diff(table(before, 11), table(after, 31), 3, 3), place)

    def test_a_row_named_between_its_values_takes_its_pin_along(self):
        """Two rows named by a word and a number that stand between values change places and are measured again: the
        number beside its word went with the row, though both of its neighbours were drawn anew."""
        row = "| %d | Case %d | %d | measured with an air source heat pump |"
        prev = [FILLER[0], row % (118, 1, 40), row % (131, 2, 52), FILLER[1]]
        now = [FILLER[0], row % (140, 2, 61), row % (127, 1, 77), FILLER[1]]
        self.assert_goes(prev, now, {2: 3, 3: 2})

    def test_a_row_deleted_above_a_line_that_stays_is_lost(self):
        """The first row is deleted and the row below the rule under it now stands above the rule, edited: nothing stands
        any more where that row stood, so it is the one that came, and the first row's pin is not left on it."""
        row = "| %s | measured over a full winter season | %d |"
        prev = [FILLER[0], row % ("Seoul", 14), "\\hline", row % ("Busan", 25), row % ("Daegu", 36), FILLER[1]]
        now = [FILLER[0], row % ("Busan", 58), "\\hline", row % ("Daegu", 36), FILLER[1]]
        self.assert_goes(prev, now, {2: None, 5: 4})

    def test_a_refilled_line_that_holds_little_of_the_line_above_stays_the_ranges(self):
        """Words of the line above the pinned ones are deleted and the paragraph is filled again, so the pinned text now
        starts on a line that begins as the line above did: the two share less than half of their words, which is not
        enough to be that line, and the pin keeps its text."""
        prev = ["In the library it was warmer and the", "pump ran less. The rooms of the", "school were warm."]
        now = ["In the library the pump ran less.", "The rooms of the school were warm."]
        prev, now = ([FILLER[0], "", *lines, "", FILLER[1]] for lines in (prev, now))
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 4, 5), (3, 4))

    def test_a_row_edited_below_a_deleted_one_follows(self):
        """The row above is deleted and the pinned row's own number changes to one the deleted row held: the pin goes
        up with its row, and the deleted row's is lost."""
        row = "In %s, the seasonal performance factor rose to %.1f after the retrofit."
        prev = [FILLER[0], row % ("Busan", 4.8), row % ("Daegu", 8.9), FILLER[1]]
        now = [FILLER[0], row % ("Daegu", 4.8), FILLER[1]]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 3, 3), (2, 2))
        self.assertIsNone(followed_lines.follow_by_diff(prev, now, 2, 2))

    def test_a_deleted_row_is_lost_when_every_number_of_the_next_one_changes(self):
        """The row left holds no number of its old self, and one of the deleted row's: its name says whose it is."""
        row = "%s & office & heat pump & %d & %d \\\\"
        prev = [FILLER[0], row % ("Seoul", 1420, 34), row % ("Busan", 1450, 41), FILLER[1]]
        now = [FILLER[0], row % ("Busan", 1390, 34), FILLER[1]]
        self.assertIsNone(followed_lines.follow_by_diff(prev, now, 2, 2))

    def test_rows_that_change_places_across_an_unedited_line_take_their_pins_along(self):
        """Two edited rows change places with a line between them that stays: each new line stands in a stretch of its
        own, and is still the row its name says."""
        for between in ("", "\\hline", ROWS[2]):
            one, other = ROWS[1], ROWS[3]
            prev = [ROWS[0], one, between, other, ROWS[5]]
            now = [ROWS[0], other.replace("47", "48"), between, one.replace("34", "35"), ROWS[5]]
            with self.subTest(between=between):
                self.assert_goes(prev, now, {2: 4, 4: 2})

    def test_rows_told_by_numbers_alone_follow_theirs_when_most_of_them_moved(self):
        """Rows that say the same words are told by their numbers as long as those went with the rows: when the first
        numbers of both rows are still there, each in the other's place, the rows changed places. When the save drew a
        column anew its numbers say nothing, also where one falls on the other row's old one."""
        row = "| heat pump test bench run | %d | %d | %d |"
        prev = [FILLER[0], row % (11, 34, 78), "\\hline", row % (12, 45, 81), FILLER[1]]
        moved = [FILLER[0], row % (12, 45, 90), "\\hline", row % (11, 34, 91), FILLER[1]]
        again = [FILLER[0], row % (12, 36, 79), "\\hline", row % (13, 47, 83), FILLER[1]]
        self.assert_goes(prev, moved, {2: None, 4: None})
        self.assert_goes(prev, again, {2: 2, 4: 4})
        prev, now = (
            [
                "| heat pump test bench %s | %d |" % (word, first),
                "\\hline",
                "| heat pump test bench %s | %d |" % (word, first + 1),
            ]
            for word, first in (("run", 11), ("series", 12))
        )
        for lo in (1, 3):
            with self.subTest(numbers=1, lo=lo):
                self.assertEqual(followed_lines.follow_by_diff(prev, now, lo, lo), (lo, lo))

    def test_a_row_left_of_two_that_nothing_tells_apart_takes_no_pin(self):
        """Two rows that differ in one number become one row with a third number: it may be either of them, so the
        pin of each is lost."""
        runs = [ROWS[0], *("| heat pump test bench run | %d |" % n for n in (12, 13)), ROWS[5]]
        now = [ROWS[0], "| heat pump test bench run | 14 |", ROWS[5]]
        self.assertIsNone(followed_lines.follow_by_diff(runs, now, 2, 2))
        self.assertIsNone(followed_lines.follow_by_diff(runs, now, 3, 3))

    def test_two_lines_joined_into_one_keep_the_pin_of_each(self):
        """Two sentences that share some words are joined on one line, which is more like the longer one: the line
        still holds what the shorter one said, so the pins of both go to it."""
        short = "The heat pump starts early in cold winter weeks."
        long = "The heat pump stops early once the cold winter sun is warm enough on the roof."
        prev = [FILLER[0], short, long, FILLER[1]]
        now = [FILLER[0], short + " " + long, FILLER[1]]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 2, 2), (2, 2))
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 3, 3), (2, 2))

    def test_a_row_left_nearer_its_neighbour_keeps_its_pin_when_the_neighbour_has_its_own(self):
        """Two rows are edited in place and the first one now holds more of the second's words than of its own: the
        second row is still more like the line that stands in its own place, so the first keeps its pin."""
        prev = [
            ROWS[0],
            "| Seoul office tower north | heat pump | 14 |",
            "| Busan office tower south | heat pump | 25 |",
        ]
        now = [
            ROWS[0],
            "| Busan office tower north | heat pump | 25 |",
            "| Busan office tower south wing | heat pump | 25 |",
        ]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 2, 2), (2, 2))

    def test_telling_whose_rewording_a_line_is_is_bounded(self):
        """Half of sixteen thousand alike rows are pinned and every line changes, the first and last pinned ones into
        text of their own. Where the rows below only changed in place, each pinned row is told from them in a look and
        the pin follows. Where they moved into the range, telling each would take thousands of comparisons, so past a
        bound the pin is lost at once, without going on to the next row."""
        size, half = 16_000, 8000
        name = ["".join(chr(97 + n // 26**k % 26) for k in range(4)) for n in range(size)]
        first, last = "completely different opening words here", "another closing line unlike all rows"
        pinned = ["| heat pump test bench run | alpha beta gamma | %d |" % n for n in range(1, half - 1)]
        below = ["| heat pump test bench run | %s | %d |" % (name[n], n) for n in range(half, size)]
        prev = [first, *pinned, last, *below]
        opening, closing = "nothing shared whatsoever with it", "finishing text of a new kind"
        reworded = ["| heat pump test bench run | x%d |" % n for n in range(1, half - 1)]
        in_place = [opening, *reworded, closing, *(row.replace("run", "series") for row in below)]
        moved_in = [opening, *(row + " |" for row in below[1:-1]), closing, *("new line %d" % n for n in range(half))]
        for now, follows in ((in_place, (1, half)), (moved_in, None)):
            with self.subTest(follows=follows):
                diff = line_diff.line_diff(prev, now)
                started = time.process_time()  # a busy machine lengthens the wait, not the work
                self.assertEqual(followed_lines.follow_by_diff(prev, now, 1, half, diff), follows)
                self.assertLess(time.process_time() - started, cpu_budget(1.8))

    def test_a_row_edited_above_a_long_table_is_told_from_its_rows_quickly(self):
        """A pinned row takes a word of the rows of a long table below it, in the save that rewrites that table:
        finding where a row of the table stood does not walk the whole table once for each row compared."""

        def table(name):
            """8,000 alike rows of the table name."""
            return ["| heat pump test bench run %s | %d |" % (name, n) for n in range(8000)]

        prev = ["| heat pump test bench run once | 7 |", *FILLER[:2], *table("old")]
        now = ["| heat pump test bench run old | 99999 |", *FILLER[:2], *table("fresh")]
        diff = line_diff.line_diff(prev, now)
        started = time.process_time()
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 1, 1, diff), (1, 1))
        self.assertLess(time.process_time() - started, cpu_budget(0.9))

    def test_a_pin_is_lost_when_the_steps_run_out_before_an_answer(self):
        """A row edited in place among other edited rows is followed; with no steps left to tell it from them, the same
        edit is lost rather than guessed."""
        prev = self.nameless([("brick", "steel", 1420), ("steel", "brick", 1450), ("brick", "steel", 940)])
        now = [r.replace("4", "7") for r in prev]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 2, 2), (2, 2))
        with (
            mock.patch.object(line_diff, "REWORDING_STEPS", 2),
            mock.patch.object(rewordings, "REWORDING_STEPS", 2),
        ):
            self.assertIsNone(followed_lines.follow_by_diff(prev, now, 2, 2))

    def test_a_reworded_edge_keeps_the_range_when_a_line_is_added_inside(self):
        """The first line is reworded and a sentence arrives between it and the \\medskip. The save replaced no line
        beside the range, so the line that keeps the old one's words is no neighbour reworded alike: the range starts
        on it and spans the sentence."""
        prev = ["Heat pumps carry heat from a cold source.", "\\medskip", *FILLER[:2]]
        now = ["Heat pumps carry heat from a colder source.", "Solar panels produce electricity.", *prev[1:]]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 1, 2), (1, 3))

    def test_a_reworded_edge_beside_a_neighbour_replaced_too_starts_at_its_words(self):
        """The same edit when the line above the range was replaced as well: the line that keeps the words shares none
        with that neighbour, so it is the range's first line."""
        prev = ["Solar panels made power.", "Heat pumps carry heat from a cold source.", "\\medskip", *FILLER[:2]]
        now = ["Boilers burn gas.", "Heat pumps carry heat from a colder source.", "Wind drives turbines.", *prev[2:]]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 2, 3), (2, 4))

    def test_an_edge_both_new_lines_keep_the_words_of_is_lost(self):
        """The first line is reworded and a neighbour sentence of mostly its words arrives after it: both keep most
        of its words, so either may be it reworded, and the pin is lost rather than started on the neighbour."""
        prev = ["Winter heating demand rose", "End of section"]
        now = ["Winter heating demand increased", "Summer heating demand rose", "End of section"]
        self.assertIsNone(followed_lines.follow_by_diff(prev, now, 1, 2))

    def test_a_paragraph_split_in_two_is_followed_to_both_parts(self):
        """A paragraph of one line is shortened and the rest of it moved into a new paragraph, behind it or before it,
        next to it or past a blank line: the pin spans the two, which hold its text."""
        kept, rest = [PARAGRAPH[0].replace(" closely", ""), PARAGRAPH[1]], PARAGRAPH[2:]
        prev = [*FILLER[:2], " ".join(PARAGRAPH), *FILLER[2:4]]
        for parts in ([kept, rest], [rest, kept]):
            for between in ([], [""]):
                with self.subTest(first=parts[0][0], between=between):
                    lines = [" ".join(parts[0]), *between, " ".join(parts[1])]
                    now = [*FILLER[:2], *lines, *FILLER[2:4]]
                    self.assertEqual(followed_lines.follow_by_diff(prev, now, 3, 3), (3, 2 + len(lines)))

    def test_a_paragraph_split_in_three_is_followed_to_all_of_it(self):
        """Each part holds a third of the words, too few to be the paragraph reworded; together they are its text."""
        prev = [*FILLER[:2], " ".join(PARAGRAPH), *FILLER[2:4]]
        parts = [PARAGRAPH[0].replace(" closely", ""), " ".join(PARAGRAPH[1:3]), PARAGRAPH[3]]
        now = [*FILLER[:2], *parts, *FILLER[2:4]]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 3, 3), (3, 5))

    def test_a_reworded_paragraph_does_not_take_in_a_new_one_beside_it(self):
        """A paragraph is reworded and new ones arrive before and behind it: the pin stays on the reworded one, also
        when a new one is a sentence of its kind that shares half its words."""
        prev = [*FILLER[:2], PARAGRAPH[0], *FILLER[2:4]]
        reworded = PARAGRAPH[0].replace("measured", "recorded")
        sibling = PARAGRAPH[0].replace("Seoul", "Busan").replace("outdoor", "seawater")
        for beside in ("Solar panels produce electricity on the roof.", sibling):
            with self.subTest(beside=beside):
                now = [*FILLER[:2], beside, reworded, *FILLER[2:4]]
                self.assertEqual(followed_lines.follow_by_diff(prev, now, 3, 3), (4, 4))
                now = [*FILLER[:2], beside, "", reworded, "", "The campaign ended early.", *FILLER[2:4]]
                self.assertEqual(followed_lines.follow_by_diff(prev, now, 3, 3), (5, 5))

    def test_a_paragraph_commented_out_above_its_rewording_is_followed_to_the_rewording(self):
        """The old text is kept as a comment and rewritten below it: the pin goes to the text, not to the comment that
        holds its words exactly."""
        prev = [*FILLER[:2], PARAGRAPH[0], *FILLER[2:4]]
        now = [*FILLER[:2], "% " + PARAGRAPH[0], PARAGRAPH[0].replace("measured", "recorded"), *FILLER[2:4]]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 3, 3), (4, 4))

    def test_the_rewording_below_a_commented_out_line_is_followed_beside_an_edited_neighbour(self):
        """The same, with the line above edited in the same save: the comment holds more of the old words than the text
        that took its place, and is still not it. When that text shares nothing with the old, the pin is lost; when no
        text took its place, the pin stays with its text, now a comment."""
        old = "Heat pumps carry heat from a cold source."
        prev = [FILLER[0], "Boilers burn gas.", old, FILLER[1]]
        for below, place in (
            (["Heat pumps move heat from a cold river."], (4, 4)),
            (["Nothing of it is left here."], None),
            ([], (3, 3)),
        ):
            with self.subTest(below):
                now = [FILLER[0], "Boilers burn oil.", "% " + old, *below, FILLER[1]]
                self.assertEqual(followed_lines.follow_by_diff(prev, now, 3, 3), place)

    def test_a_pinned_comment_parted_in_two_is_followed_to_both(self):
        """The pinned line is a comment itself: the comments that replaced it hold its text."""
        prev = [*FILLER[:2], "% " + " ".join(PARAGRAPH), *FILLER[2:4]]
        parts = ["% " + PARAGRAPH[0].replace(" closely", ""), "% " + " ".join(PARAGRAPH[1:])]
        self.assertEqual(followed_lines.follow_by_diff(prev, [*FILLER[:2], *parts, *FILLER[2:4]], 3, 3), (3, 4))

    def test_a_paragraph_of_wrapped_lines_filled_again_keeps_its_last_line(self):
        """A sentence is put into a paragraph of wrapped lines and all of it is filled again: every line changed and
        one arrived, and the pin still spans the paragraph from its first line to its last."""
        words = " ".join(PARAGRAPH).split()
        prev = [*FILLER[:2], "", *textwrap.wrap(" ".join(words), 60), "", *FILLER[2:4]]
        longer = textwrap.wrap(
            " ".join([*words[:12], *["in", "every", "household", "that", "answered"], *words[12:]]), 60
        )
        now = [*FILLER[:2], "", *longer, "", *FILLER[2:4]]
        old = len(prev) - 6
        self.assertGreater(len(longer), old)
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 4, 3 + old), (4, 3 + len(longer)))

    def test_a_paragraph_cut_short_or_written_out_is_followed(self):
        """A paragraph of four sentences is cut to one and a word of its own, and one sentence is written out to four: the
        shorter text stands in the longer, so it is the same paragraph."""
        cut = PARAGRAPH[0].replace("closely", "tightly")
        for old, new in ((" ".join(PARAGRAPH), cut), (cut, " ".join(PARAGRAPH))):
            with self.subTest(old=old):
                prev = [*FILLER[:2], old, *FILLER[2:4]]
                self.assertEqual(followed_lines.follow_by_diff(prev, [*FILLER[:2], new, *FILLER[2:4]], 3, 3), (3, 3))

    def test_a_few_words_left_of_a_long_paragraph_do_not_take_the_pin(self):
        """A heading of words of the paragraph, less than a fifth of it, or a sentence that shares two words of three
        with it stands in its place: neither is the paragraph cut short."""
        prev = [*FILLER[:2], " ".join(PARAGRAPH), *FILLER[2:4]]
        for new in ("Heating demand measured", "Heating demand measured in Oslo rose during every summer month."):
            with self.subTest(new=new):
                self.assertIsNone(followed_lines.follow_by_diff(prev, [*FILLER[:2], new, *FILLER[2:4]], 3, 3))

    def test_a_paragraph_replaced_by_others_is_lost(self):
        """Two paragraphs on something else stand where the pinned one stood, holding nothing of its text or a few
        words of it: neither is the paragraph."""
        prev = [*FILLER[:2], " ".join(PARAGRAPH), *FILLER[2:4]]
        for first in ("Solar panels produce electricity.", "Retrofitted windows cut infiltration."):
            with self.subTest(first=first):
                now = [*FILLER[:2], first, "Wind drives the turbines offshore.", *FILLER[2:4]]
                self.assertIsNone(followed_lines.follow_by_diff(prev, now, 3, 3))

    def test_a_line_of_another_place_put_where_the_pinned_one_stood_does_not_take_the_pin(self):
        """A pinned list item is deleted, and an item from further down is edited and moved there with a new line
        behind it. The item that moved keeps half the pinned one's words and is nearer to its own old self."""
        prev = [FILLER[0], ITEMS[1], FILLER[1], ITEMS[2], FILLER[2]]
        now = [FILLER[0], ITEMS[2].replace("40", "42"), "Solar panels produce electricity.", FILLER[1], FILLER[2]]
        self.assertIsNone(followed_lines.follow_by_diff(prev, now, 2, 2))

    def test_two_lines_replaced_by_two_keep_the_range_of_two(self):
        """A pinned pair of lines is replaced by a pair, the first reworded and the second on something else: no line
        arrived, so each stands for the one in its place and the range keeps both."""
        long = " ".join(PARAGRAPH[1:])
        prev = [*FILLER[:2], long, PARAGRAPH[0], *FILLER[2:4]]
        now = [*FILLER[:2], long.replace("nearly", "about"), "Wind drives the turbines.", *FILLER[2:4]]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 3, 4), (3, 4))

    def test_a_paragraph_replaced_by_a_great_many_lines_is_not_read_through(self):
        """More lines than GROWN_LINES stand where the pinned one stood, and more words than SURE_CELLS or STRETCHES_CELLS
        lets one stretch or one diff compare: they are not read under the pin lock, and the pin is lost."""
        prev = [*FILLER[:2], " ".join(PARAGRAPH), *FILLER[2:4]]
        now = [*FILLER[:2], PARAGRAPH[0], PARAGRAPH[1], PARAGRAPH[3], *FILLER[2:4]]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 3, 3), (3, 5))
        with mock.patch.object(rewordings, "GROWN_LINES", 3):
            self.assertEqual(followed_lines.follow_by_diff(prev, now, 3, 3), (3, 5))
            for bound in ("SURE_CELLS", "STRETCHES_CELLS"):
                with self.subTest(bound), mock.patch.object(line_diff, bound, 3):
                    self.assertIsNone(followed_lines.follow_by_diff(prev, now, 3, 3))

    def test_a_line_kept_on_the_file_s_first_line_vouches(self):
        """The pinned range starts on the file's first line, which is kept, and loses its last line: its pair is
        line 0 of now, which vouches as any other line does."""
        prev = ["Winter heating demand rose", "End of section"]
        self.assertEqual(followed_lines.follow_by_diff(prev, prev[:1], 1, 2), (1, 1))

    def test_a_figure_is_followed_by_its_caption_past_a_figure_that_arrived(self):
        """A figure arrives before the pinned one, which loses its \\centering and gets its caption reworded: the diff's
        span is over both figures and most of the range's lines match the new one, but the words of the caption are in
        the pinned figure, and the range ends where that figure does."""
        heat = ["\\begin{figure}", "\\centering", "\\caption{Heat pump output over the winter season}", "\\end{figure}"]
        solar = ["\\begin{figure}", "\\centering", "\\caption{Solar panel yield}", "\\end{figure}"]
        prev = [FILLER[0], "\\centering", FILLER[1], *heat, FILLER[2]]
        reworded = "\\caption{Heat pump output over the cold winter season}"
        now = [FILLER[0], "\\centering", FILLER[1], *solar, heat[0], reworded, heat[3], FILLER[2]]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 4, 7), (8, 10))

    def test_a_figure_cut_short_is_told_from_the_one_that_arrived_after_it(self):
        """A pinned figure loses two lines and another figure arrives right after it: the diff pairs the range's
        \\end{figure} with the new figure's, and no whole-block place matches most of the range; the caption's word
        says which figure is the pinned one."""
        brine = ["\\begin{figure}", "\\caption{Brine}", "\\label{fig:brine}", "\\centering", "\\end{figure}"]
        prev = [FILLER[0], *brine, FILLER[1]]
        now = [
            FILLER[0],
            brine[0],
            brine[1],
            brine[4],
            "\\begin{figure}",
            "\\caption{Water}",
            "\\end{figure}",
            FILLER[1],
        ]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 2, 6), (2, 4))

    def test_a_range_holds_all_of_its_lines_after_an_edit_inside_it(self):
        """A pinned table of a Word document, a line for each cell: two rows change places, a row is put in that repeats
        a cell, a copy of a paragraph is put behind it. No line of the range leaves it, so none is left outside."""
        head, rows = ["Before the table.", ""], ["Name", "Amount", "Pump oil", "12 l", "Filter", "3 pcs"]
        tail = ["", "After the table."]
        for name, now in (
            ("swapped", [*rows[2:4], *rows[:2], *rows[4:]]),
            ("last swapped with first", [*rows[4:], *rows[2:4], *rows[:2]]),
            ("row above", [*rows[:4], "Gasket", "12 l", *rows[4:]]),
            ("row above the last cells", [*rows[:4], "Filter", "4 pcs", *rows[4:]]),
            ("copy", [*rows[:5], rows[4], *rows[5:]]),
        ):
            with self.subTest(name=name):
                place = followed_lines.follow_by_diff([*head, *rows, *tail], [*head, *now, *tail], 3, 8)
                self.assertEqual(place, (3, 2 + len(now)))

    def test_a_range_takes_in_no_line_of_another_to_hold_its_own(self):
        """A line of the range that another paragraph stands before now is left where it is, a lost range of which that
        is true stays lost, and a copy of the whole range behind it stays outside."""
        rows, end = ["Pump oil", "12 l", "Filter", "3 pcs"], ["After the table.", "The end."]
        prev = ["Before the table.", *rows, *end]
        for now, place in (
            (["Before the table.", rows[1], end[0], rows[0], *rows[2:], end[1]], (4, 6)),
            (["Before the table.", rows[3], end[0], *rows[:3], end[1]], None),
            (["Before the table.", *rows, *rows, *end], (2, 5)),
        ):
            with self.subTest(now=now):
                self.assertEqual(followed_lines.follow_by_diff(prev, now, 2, 5), place)

    def test_a_line_that_reads_as_its_neighbours_keeps_its_pin_when_another_is_filled_in(self):
        """A form whose fields all read alike: one is filled in, and the others are the ones they were. When one was taken
        out as well, or the filled one changed places with an empty one, nothing tells which is which: the pins far from
        a line known by itself are lost."""
        prev = ["Form", *["xxx"] * 9, "Signed"]
        filled = [*prev[:5], "Alice", *prev[6:]]
        for i in (2, 3, 4, 5, 7, 8, 10):
            with self.subTest(i=i):
                self.assertEqual(followed_lines.follow_by_diff(prev, filled, i, i), (i, i))
        fewer = [*filled[:7], *filled[8:]]
        moved = [*prev[:3], "Alice", *prev[4:]]
        for before, now in ((prev, fewer), (filled, moved)):
            for i in (5, 7):
                with self.subTest(i=i, now=now):
                    self.assertIsNone(followed_lines.follow_by_diff(before, now, i, i))

    def test_a_paragraph_written_anew_in_place_keeps_its_pin(self):
        """One paragraph of a Word document says something else now, and all around it stayed: it is the pinned one. In a
        text file the same line is lost, since a line there may be a piece of a figure that another one replaced."""
        prev = ["Heat pumps", "10", "The plant runs at night.", "10", "Costs", "10"]
        for i, new in ((3, "Betrieb nur tagsüber"), (4, "25"), (1, "Compressors"), (6, "Total")):
            now = [*prev[: i - 1], new, *prev[i:]]
            with self.subTest(i=i):
                self.assertEqual(followed_lines.follow_by_diff(prev, now, i, i, paragraphs=True), (i, i))
                self.assertIsNone(followed_lines.follow_by_diff(prev, now, i, i))

    def test_a_paragraph_replaced_by_one_of_another_place_is_lost(self):
        """What stands between the unchanged neighbours is no new wording of the pinned paragraph: it was moved there, or
        moved and reworded, or the pinned one is found elsewhere, or more than one line came."""
        prev = ["Heat pumps", "The plant runs at night.", "Costs", "Every zone has a valve of its own.", "The end"]
        moved = [prev[0], prev[3], prev[2], prev[4]]
        reworded = [prev[0], "Every zone has a valve and a meter of its own.", prev[2], prev[4]]
        two = [prev[0], "New words.", "And more of them.", *prev[2:]]
        gone = [prev[0], *prev[2:]]
        blank = [prev[0], "", *prev[2:]]
        for now in (moved, reworded, two, gone, blank):
            with self.subTest(now=now):
                self.assertIsNone(followed_lines.follow_by_diff(prev, now, 2, 2, paragraphs=True))
        away = [prev[0], "New words.", *prev[2:], prev[1]]
        self.assertNotEqual(followed_lines.follow_by_diff(prev, away, 2, 2, paragraphs=True), (2, 2))

    def test_a_paragraph_that_was_moved_and_reworded_is_not_the_new_one_in_its_place(self):
        """New words stand where the paragraph stood, and it is found further down with one word changed."""
        prev = ["Heading", "The quick brown fox jumps.", "Costs"]
        now = ["Heading", "Unrelated words stand here.", "Costs", "The quick brown fox leaps."]
        self.assertIsNone(followed_lines.follow_by_diff(prev, now, 2, 2, paragraphs=True))

    def test_a_line_that_reads_as_others_does_not_stay_among_rows_that_changed_places(self):
        """Cells of a sorted table, one to a paragraph, with new values: the empty cell at the old place belongs to another
        row now, which its neighbour tells by its name."""
        prev = ["Head", "Busan: 10", "n/a", "Cairo: 20", "n/a", "Ansan: 30", "n/a", "Foot"]
        now = ["Head", "Ansan: 35", "n/a", "Busan: 15", "n/a", "Cairo: 25", "n/a", "Foot"]
        for i in (3, 5):
            for paragraphs in (True, False):
                with self.subTest(i=i, paragraphs=paragraphs):
                    self.assertNotEqual(followed_lines.follow_by_diff(prev, now, i, i, paragraphs=paragraphs), (i, i))

    def test_a_lost_range_does_not_take_in_what_stands_between_its_scattered_lines(self):
        """The two lines of a paragraph went to two others, with a blank line and new text between them: the pin goes with
        one."""
        prev = ["Head", "First of two lines.", "Second of two lines.", "Middle", "Foot"]
        now = ["Head", "Middle", prev[2], "", "% a note", "New text.", prev[1], "Foot"]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 2, 3), (7, 7))

    def test_a_range_does_not_grow_over_another_paragraph_to_a_line_of_its_own(self):
        """A line of the range was reworded in place and the old text stands in a new paragraph below, or the range was
        copied there without one of its lines: no answer holds the new text between them."""
        prev = ["Head", "The plant runs at night.", "It rests by day.", "Foot"]
        now = ["Head", "The plant runs at night now.", prev[2], "", "New text.", prev[1], "Foot"]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 2, 3), (6, 6))
        prev = ["Head", "One line of three.", "The second line.", "And the third one.", "Foot"]
        now = [*prev[:3], "", "New text.", prev[1], prev[3], "Foot"]
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 2, 4), (2, 4))

    def test_a_range_does_not_grow_over_two_figures_that_share_its_lines(self):
        """The pinned figure was copied, one of the two took another picture and the other another caption: the pin is on
        one of them, not from the middle of the first to the end of the second."""
        block = ["\\begin{figure}", "\\centering", "\\includegraphics{%s}", "\\caption{%s}", "\\end{figure}"]
        one, new, copy = (
            [
                line % name if "%" in line else line
                for line, name in zip(block, ("", "", picture, title, ""), strict=True)
            ]
            for picture, title in (("a", "Old"), ("a", "New"), ("b", "Old"))
        )
        place = followed_lines.follow_by_diff(["Head", *one, "Foot"], ["Head", *new, *copy, "Foot"], 2, 6)
        self.assertIn(place, ((2, 6), (7, 11)))

    def test_a_long_range_of_equal_lines_is_followed_in_the_time_its_length_takes(self):
        """Each text of the range is looked up once, however many lines say it: this runs under the pin lock."""
        n = 40_000
        prev, now = (
            ["Head", *["\\hline"] * n, "Foot"],
            ["New", "Head", *["\\hline"] * (n - 1), "Changed", "Foot", "End"],
        )
        started = time.process_time()
        self.assertEqual(followed_lines.follow_by_diff(prev, now, 1, n + 2), (2, n + 3))
        self.assertLess(time.process_time() - started, cpu_budget(0.5))

    def test_settling_two_copies_is_bounded(self):
        """Every line of a long range but its first now stands twice, each pair at its own shift: settling which copy
        is the range's would compare every shift with every line, so past a bound the pin is lost, quickly."""
        n = 6000
        prev = ["Distinct line number %d." % i for i in range(n)]
        now = prev[:1] + [line for line in prev[1:] for _ in range(2)]
        diff = line_diff.line_diff(prev, now)
        started = time.process_time()
        self.assertIsNone(followed_lines.follow_by_diff(prev, now, 1, n, diff))
        self.assertLess(time.process_time() - started, cpu_budget(0.2))

    def test_looking_for_a_long_deleted_range_as_a_moved_block_is_bounded(self):
        """Thirty thousand pinned lines deleted from a ninety-thousand-line file: no line of the range is paired, so its
        text is looked for as a block moved elsewhere, only where a line the range held once now stands, not by
        comparing the range with the file at every line; the pin is lost, quickly."""
        n = 30000
        prev = ["Line before %d." % i for i in range(n)] + ["Pinned line %d." % i for i in range(n)]
        prev += ["Line after %d." % i for i in range(n)]
        now = prev[:n] + prev[2 * n :]
        diff = line_diff.line_diff(prev, now)
        started = time.process_time()
        self.assertIsNone(followed_lines.follow_by_diff(prev, now, n + 1, 2 * n, diff))
        self.assertLess(time.process_time() - started, cpu_budget(0.5))


def weigh(text, lines):
    """The drag text's word weights in lines, as a pick weighs them (TokenCache.weights)."""
    return TokenCache().weights(text, lines, ("test", 0, 0))


def nested_list(inner):
    """An itemize holding an itemize of inner items."""
    return (
        ["\\begin{itemize}", "\\item Outer first remark opens the list.", "\\begin{itemize}"]
        + ["\\item Inner aside number %d." % k for k in range(inner)]
        + ["\\end{itemize}", "\\item Outer last remark here.", "\\end{itemize}"]
    )


# 9 a paragraph that starts like the pinned one, 40-41 the pinned paragraph.
SETUP = "We now describe the setup used in the field trial."
TRIAL = FILLER[:8] + [SETUP[:-1] + ", briefly."] + FILLER[8:25] + FILLER[:13] + [SETUP, "The trial lasted two winters."]


class AnchorSearch(unittest.TestCase):
    """find_anchor: the pin's anchor looked up without a copy, taken only where the candidates can be told apart."""

    def find(self, prev, lo, hi, now, weights=(), stale=False):
        """find_anchor of prev's anchor for lo..hi in now."""
        return anchor_search.find_anchor(anchor_of(prev, lo, hi), lo, hi, [norm(t) for t in now], now, weights, stale)

    def test_quote_tells_repeated_figure_heads_apart(self):
        """Beta's caption words choose beta among figures that share every structure line."""
        now = FILLER + DOC
        self.assertEqual(
            self.find(DOC, 12, 16, now, weigh("Defrost cycles counted per night during the cold spell.", now)),
            Found(37, 41, True),
        )

    def test_without_quote_a_weak_head_stays_only_where_it_stands(self):
        """No quote: the figure stays while its anchor stands where it was; once beta is deleted, the one figure left
        is not taken for it."""
        now = DOC[:-1] + ["We close with the limits of the campaign."]
        self.assertEqual(self.find(DOC, 12, 16, now), Found(12, 16, True))
        self.assertIsNone(self.find(DOC, 12, 16, DOC[:11] + DOC[17:]))

    def test_a_byte_order_mark_is_no_part_of_the_first_line(self):
        """A lost pin comes back to its first line when the file has a byte order mark now, when its anchor was stored
        with one by an earlier release and the file has none, and when both have it."""
        marked = ["\ufeff" + DOC[0], *DOC[1:]]
        head = {"head": "\ufeff" + DOC[0], "tail": "\ufeff" + DOC[0], "head_off": 0, "tail_off": 0}
        self.assertEqual(self.find(DOC, 1, 1, marked, stale=True), Found(1, 1, True))
        for now in (DOC, marked):
            with self.subTest(marked=now is marked):
                nlines = [norm(line) for line in now]
                self.assertEqual(anchor_search.find_anchor(head, 1, 1, nlines, now, (), True), Found(1, 1, True))
                self.assertTrue(anchor_stands(head, 1, 1, now))

    def test_an_anchor_is_taken_without_the_byte_order_mark(self):
        """anchor_of a marked first line is the anchor of that line: its text, not a comment, and none for a line that
        holds the mark alone."""
        self.assertEqual(anchor_of(["\ufeffAlpha.", "Beta."], 1, 2), anchor_of(["Alpha.", "Beta."], 1, 2))
        self.assertEqual(anchor_of(["\ufeff% note", "Beta."], 1, 2), anchor_of(["% note", "Beta."], 1, 2))
        self.assertEqual(anchor_of(["\ufeff"], 1, 1), {})

    def test_a_strong_unique_head_is_taken_without_quote(self):
        """A paragraph whose head line occurs once is followed by its head alone."""
        self.assertEqual(self.find(DOC, 1, 2, FILLER[:7] + DOC), Found(8, 9, True))

    def test_the_tail_is_searched_only_in_its_window(self):
        """The pinned paragraph's last line was reworded; the same last line further down is outside the window, so
        the old length is kept instead of stretching the pin to it."""
        para = ["Opening line of the pinned paragraph.", "Its middle line.", "See the table below."]
        prev = para + FILLER
        now = para[:2] + ["See the tables below."] + FILLER + ["See the table below."]
        self.assertEqual(self.find(prev, 1, 3, now), Found(1, 3, False))

    def test_the_window_for_the_tail_grows_with_the_passage(self):
        """Ten lines put into a passage of three are looked past, eleven are not; into one of sixteen lines, fifteen.
        The blank line that the drag took in below its last line stays with it."""
        head, tail = "Opening line of the pinned paragraph.", "See the table below."
        for between, added, found in ((1, 10, True), (1, 11, False), (14, 15, True), (14, 16, False)):
            with self.subTest(between=between, added=added):
                inner = ["inner line %d" % i for i in range(between)]
                prev = [head, *inner, tail, "", FILLER[0]]
                now = [head, *inner, *("new line %d" % i for i in range(added)), tail, "", FILLER[0]]
                size = between + 3
                want = Found(1, size + added, True) if found else Found(1, size, False)
                self.assertEqual(self.find(prev, 1, size, now), want)

    def test_a_last_line_reworded_past_its_first_40_characters_still_ends_the_range(self):
        """A line was put in and the end of the last one changed: the range goes to it, and keeps the anchor it had."""
        head, tail = "Opening line of the pinned paragraph.", "The closing sentence of this paragraph names the room."
        now = [head, "a", "new", tail[:-5] + "building.", FILLER[0]]
        self.assertEqual(self.find([head, "a", tail, FILLER[0]], 1, 3, now), Found(1, 4, False))

    def test_the_nearest_of_several_tails_ends_the_range(self):
        """The last line of the passage recurs: the one nearest to where the head puts it is the range's."""
        head, tail = "Opening line of the pinned paragraph.", "\\end{proof}"
        prev = [head, "a", "b", "c", tail]
        now = [head, tail, "a", "b", "c", "d", tail, "e", "f", tail]
        self.assertEqual(self.find(prev, 1, 5, now), Found(1, 7, True))

    def test_a_range_found_by_its_last_line_keeps_the_blank_lines_at_its_edges(self):
        """The first line is gone. The range is as long as it was around the last line, blank edges included."""
        prev = [FILLER[0], "", "Opening line.", "Its middle line.", "See the table below.", "", FILLER[1]]
        now = [FILLER[0], FILLER[2], *prev[1:2], "Another line.", *prev[3:]]
        self.assertEqual(self.find(prev, 2, 6, now), Found(3, 7, False))

    def test_an_environment_pairs_its_own_end(self):
        """An itemize around another: the outer \\begin pairs with its own \\end, not the nearer inner one."""
        prev = FILLER[:3] + nested_list(1)
        now = FILLER[:8] + nested_list(4)
        lo, hi = 4, 3 + len(nested_list(1))
        self.assertEqual(
            self.find(prev, lo, hi, now, weigh("Outer first remark opens the list.", now)), Found(9, 18, True)
        )

    def test_a_partial_head_match_counts_only_at_the_old_place(self):
        """The pinned head was rewritten; another paragraph starts with its first 40 characters. That paragraph is
        not taken: the pin is found by its own last line."""
        now = TRIAL[:39] + ["Here we describe the apparatus."] + TRIAL[40:]
        self.assertEqual(self.find(TRIAL, 40, 41, now), Found(40, 41, False))

    def test_a_stale_pin_returns_only_on_an_exact_strong_head(self):
        """A lost pin is not found by its last line, only by a head that occurs once and names its place."""
        now = TRIAL[:39] + ["Here we describe the apparatus."] + TRIAL[40:]
        self.assertIsNone(self.find(TRIAL, 40, 41, now, stale=True))
        self.assertEqual(self.find(DOC, 1, 2, FILLER[:7] + DOC, stale=True), Found(8, 9, True))

    def test_a_weak_tail_alone_finds_nothing(self):
        """The figure's head was changed: its \\end{figure} alone, a line every figure holds, finds nothing."""
        prev = DOC[:11] + ["\\begin{figure}[b]"] + DOC[12:]
        now = DOC[:11] + ["\\begin{figure}[h]"] + DOC[12:]
        self.assertIsNone(self.find(prev, 12, 16, now))

    def test_the_old_place_needs_its_own_head_not_a_longer_one(self):
        """A [t] figure inserted where the pinned \\begin{figure} figure stood: its head holds the pinned head's
        text, but the old place rule asks for the head as it was, so the pin is lost rather than kept on it."""
        prev = ["\\begin{figure}"] + BETA[1:] + [FILLER[0]]
        self.assertIsNone(self.find(prev, 1, 5, ALPHA + prev))

    def test_a_commented_end_does_not_close_the_environment(self):
        """A commented-out \\end{figure} inside the pinned figure does not end its range there."""
        prev = [FILLER[0]] + BETA
        now = [FILLER[1], FILLER[0]] + BETA[:3] + ["% \\end{figure}"] + BETA[3:]
        found = self.find(prev, 2, 6, now, weigh("Defrost cycles counted per night during the cold spell.", now))
        self.assertEqual(found, Found(3, 8, True))

    def test_an_exact_tail_wins_over_a_nearer_partial_one(self):
        """A line starting like the pinned paragraph's last line comes nearer than that line itself: the range
        ends at the exact one."""
        tail = "This closing sentence is long enough to have a partial key of forty characters."
        prev = ["Opening line of the pinned paragraph here.", "Middle line.", tail]
        now = prev[:2] + [tail[:40] + " but then says something else.", "Inserted line.", tail]
        self.assertEqual(self.find(prev, 1, 3, now), Found(1, 5, True))

    def test_an_anchor_that_does_not_fit_its_range_cannot_place_it(self):
        """A stored range cut shorter than its anchor - its tail, or even its head, past hi - says nothing about where
        the range is: lost, not placed by the tail alone or off its own head."""
        anchor = {"head": "Alpha", "tail": "Omega", "head_off": 0, "tail_off": 2}
        now = ["Omega", "unrelated", "wrong"]
        self.assertIsNone(anchor_search.find_anchor(anchor, 1, 1, now, now, (), False))
        anchor = {"head": "Alpha", "tail": "Omega", "head_off": 2, "tail_off": 0}
        now = ["wrong", "other", "Alpha"]
        self.assertIsNone(anchor_search.find_anchor(anchor, 1, 1, now, now, (), False))

    def test_a_head_without_words_is_not_matched_by_its_first_40_characters(self):
        """The pinned \\begin{figure} block was replaced by a \\begin{figure}[t] one: the old head is a prefix of the
        new, but it names nothing, so the other figure is not taken for the pin's."""
        prev = ["\\begin{figure}", "\\caption{Brine}", "\\end{figure}"]
        now = ["\\begin{figure}[t]", "\\caption{Water}", "\\end{figure}"]
        self.assertIsNone(self.find(prev, 1, 3, now))
        self.assertIsNone(self.find(prev, 1, 3, now, weigh("Brine", now)))

    def test_quote_words_count_only_as_whole_words(self):
        """The pinned figure's one-word caption is gone; another figure's caption holds it inside a longer word. A lost
        pin does not come back on it."""
        prev = [FILLER[0]] + figure("one", "heat pump") + [FILLER[1]] + figure("two", "wheat pumpkin") + [FILLER[2]]
        now = prev[:1] + prev[6:]
        self.assertIsNone(self.find(prev, 2, 6, now, weigh("heat pump", now), stale=True))

    def test_a_quote_of_one_word_does_not_choose(self):
        """The pinned figure is gone; another figure's caption holds the quote's one word. One word names no place (a
        pick needs two, by_text), so the lost pin does not come back on it."""
        prev = [FILLER[0]] + figure("one", "Brine") + [FILLER[1]] + figure("two", "Glycol brine mixtures") + [FILLER[2]]
        now = prev[:1] + prev[6:]
        self.assertIsNone(self.find(prev, 2, 6, now, weigh("brine", now), stale=True))

    def test_a_lost_pin_needs_its_tail_when_the_quote_does_not_decide(self):
        """The pinned block is gone; another block has the same strong head, and the quote's words are nowhere: the
        head alone does not bring the lost pin back."""
        prev = ["Summary", "Alpha benefits", "Summary", "Beta risks"]
        now = prev[:2] + ["Unrelated appended line."]
        self.assertIsNone(self.find(prev, 3, 4, now, weigh("Beta risks", now), stale=True))
        self.assertIsNone(self.find(prev, 3, 4, now, stale=True))

    def test_a_lost_pin_needs_its_tail_even_with_one_candidate_the_quote_matches(self):
        """The pinned paragraph was copied, then its first line rewritten: the copy is the one line equal to the old
        head and alone holds two of the quote's words, but its last line differs. With no other candidate the quote chose
        nothing, so the lost pin does not come back on the copy."""
        para = ["Heat pumps move heat from cold air.", "Their output falls as the air cools.", "Defrost adds load."]
        prev = [FILLER[0], *para, FILLER[1]]
        copy = [para[0], para[1], "Defrost adds a little load at night."]
        now = [FILLER[0], "Heat pumps draw warmth from colder air.", *para[1:], FILLER[1], *copy, FILLER[2]]
        quote = " ".join(para)
        self.assertIsNone(self.find(prev, 2, 4, now, weigh(quote, now), stale=True))

    def test_a_line_that_names_nothing_stays_where_it_stands_however_often_it_recurs(self):
        """A pinned \\midrule, and a \\midrule with the \\endhead below it, occur twice and stand where they stood."""
        rows = ["\\midrule", "\\endhead", "Air & 3 \\\\", "\\midrule", "\\endhead"]
        self.assertEqual(self.find(rows, 4, 4, rows), Found(4, 4, True))
        self.assertEqual(self.find(rows, 4, 5, rows), Found(4, 5, True))
        self.assertEqual(self.find(rows, 1, 1, rows), Found(1, 1, True))
        self.assertIsNone(self.find(rows, 5, 5, [rows[1], *rows[:4]][:4]))
        self.assertIsNone(self.find(rows, 4, 4, ["Air & 4 \\\\", *rows]))
        spaced = ["\\midrule", "", "\\midrule", "\\hline", "\\endhead", "", ""]
        self.assertEqual(self.find(spaced, 2, 7, spaced), Found(2, 7, True))

    def test_two_lines_whose_second_is_cut_off_with_the_rest_of_the_file(self):
        """The first of two pinned lines ends the file now: the pin keeps it."""
        prev = ["Intro.", "Heat pumps move heat from cold air.", "Their output falls."]
        self.assertEqual(self.find(prev, 2, 3, prev[:2]), Found(2, 2, False))

    # The pinned paragraph, whose last line names no place, with a blank line above it that the drag took in.
    LONG = "Heat pumps move heat from the cold air outside, "
    PINNED = ["", LONG + "as shown.", "a second line", "...."]

    def test_a_head_reworded_past_its_first_40_characters_is_found_at_its_old_place(self):
        """The anchor counts from the first line with text. One line further down the same words may begin another
        paragraph, a lost pin is not found by them, and a file cut shorter has no such line."""
        prev = [FILLER[0], *self.PINNED, FILLER[1]]
        now = [FILLER[0], "", self.LONG + "in Table 2.", *self.PINNED[2:], FILLER[1]]
        self.assertEqual(self.find(prev, 2, 5, now), Found(2, 5, False))
        self.assertIsNone(self.find(prev, 2, 5, now, stale=True))
        self.assertIsNone(self.find(prev, 2, 5, [FILLER[2], *now]))
        self.assertIsNone(self.find(prev, 2, 5, now[1:]))
        self.assertIsNone(self.find(prev, 2, 5, now[:1]))
        first = [self.LONG + "as shown.", "a second line", "...."]
        self.assertEqual(self.find(first, 1, 3, [self.LONG + "in Table 2.", *first[1:]]), Found(1, 3, False))

    def test_a_quote_that_speaks_against_the_only_candidate_leaves_the_pin_lost(self):
        """Half of a head at the old place, or a last line alone, is a guess. The drag's words, none of which stand
        there, are not found by it; one whole head that names its place is taken all the same."""
        words = (("condenser", 1.0), ("frost", 1.0))
        prev = [FILLER[0], *self.PINNED, FILLER[1]]
        now = [FILLER[0], "", self.LONG + "in Table 2.", *self.PINNED[2:], FILLER[1]]
        self.assertIsNone(self.find(prev, 2, 5, now, words))
        by_tail = TRIAL[:39] + ["Here we describe the apparatus."] + TRIAL[40:]
        self.assertIsNone(self.find(TRIAL, 40, 41, by_tail, words))
        self.assertEqual(self.find(DOC, 1, 2, FILLER[:7] + DOC, words), Found(8, 9, True))
        self.assertIsNone(self.find(DOC, 1, 2, FILLER[:7], words))

    def test_a_last_line_that_stands_twice_finds_nothing(self):
        """The head is gone and two places end alike."""
        now = TRIAL[:39] + ["Here we describe the apparatus."] + TRIAL[40:]
        self.assertIsNone(self.find(TRIAL, 40, 41, [*now, "Gap.", TRIAL[40]]))

    def test_a_quote_chooses_by_half_its_words_and_a_clear_lead(self):
        """Among three figures that are alike but for their captions: the one that holds at least half of the words and a
        fifth more of them than any other, wherever it stands, also when its last line was rewritten."""

        def places(*captions, end="\\end{figure}"):
            """Figures with these captions, five lines apart."""
            return [t for c in captions for t in ("\\begin{figure}", "\\centering", c, "\\label{x}", end)]

        words = tuple((w, 1.0) for w in ("alpha", "beta", "gamma", "delta"))
        prev = places("gone", "gone", "gone")
        for captions, chosen in (
            (("alpha beta gamma delta", "alpha beta gamma", "x"), 1),
            (("alpha beta gamma", "alpha beta gamma", "x"), None),
            (("x", "alpha beta", "alpha"), 2),
            (("x", "y", "alpha"), None),
            (("x", "alpha", "alpha beta gamma"), 3),
        ):
            with self.subTest(captions=captions):
                want = None if chosen is None else Found(5 * chosen - 4, 5 * chosen, True)
                self.assertEqual(self.find(prev, 6, 10, places(*captions), words), want)
        for stale in (False, True):
            now = places("x", "y", "alpha beta")
            self.assertEqual(self.find(prev, 6, 10, now, words[:2], stale), Found(11, 15, True))
        plain = ["\\hline", "a", "b", "c", "\\bottomrule"]
        rewritten = ["\\hline", "x", "\\hline", "alpha", "beta", "gamma", "\\toprule"]
        self.assertEqual(self.find(plain, 1, 5, rewritten, words), Found(3, 7, False))
        self.assertIsNone(self.find(plain, 1, 5, rewritten, words, stale=True))


class ResyncPaths(unittest.TestCase):
    """resync: a diff against the copy the pin was last matched on when there is one, the checked search otherwise."""

    def pin(self, lines, lo, hi, **extra):
        """An open pin on lines lo..hi with its anchor, synced at mtime 100."""
        record = {"id": 1, "file": "/ms/main.tex", "lo": lo, "hi": hi, "anchor": anchor_of(lines, lo, hi)}
        return dict(record, synced_at=100.0, rev=2, **extra)

    def sync(self, record, now, prev=None, weigh=anchor_search.no_weights, path="/ms/main.tex"):
        """The record resync writes for the file now at mtime 200."""
        return resync_record(record, now, [norm(t) for t in now], 200.0, path, prev, weigh)

    def test_diff_follows_and_retakes_the_anchor(self):
        """The pinned paragraph's first line is reworded: the pin stays on it and its anchor is the new line; nothing
        moved, so rev stays."""
        now = ["Heat pumps carry heat from a cold source up to a warm sink."] + DOC[1:]
        new = self.sync(self.pin(DOC, 1, 2), now, prev=DOC)
        self.assertEqual((new["lo"], new["hi"], new["sync"], new["rev"]), (1, 2, "ok", 2))
        self.assertEqual(new["anchor"], anchor_of(now, 1, 2))

    def test_diff_gone_is_lost_without_searching(self):
        """Beta is deleted: the diff says its lines are gone, so the pin is lost even though alpha has the same head
        and the drag's words are never weighed."""
        asked = []
        new = self.sync(
            self.pin(DOC, 12, 16, quote="Defrost cycles", via="synctex"),
            DOC[:11] + DOC[17:],
            prev=DOC,
            weigh=lambda quote: asked.append(quote) or (),
        )
        self.assertEqual((new["lo"], new["hi"], new["stale"], new["sync"], new["rev"]), (12, 16, True, "lost", 3))
        self.assertEqual(asked, [])

    def test_without_a_copy_the_search_decides(self):
        """No copy: beta's pin is found among the figures by its caption words, and lost without them."""
        now = FILLER + DOC
        caption = "Defrost cycles counted per night during the cold spell."
        found = self.sync(self.pin(DOC, 12, 16, quote=caption, via="synctex"), now, weigh=lambda q: weigh(q, now))
        self.assertEqual((found["lo"], found["hi"], found["sync"]), (37, 41, "moved +25"))
        lost = self.sync(self.pin(DOC, 12, 16), now)
        self.assertEqual((lost["lo"], lost["stale"], lost["sync"]), (12, True, "lost"))

    def test_quote_is_ignored_without_via(self):
        """A quote on a pin without via may name an older place (an edit of lo/hi drops via and keeps the quote):
        it is never weighed."""
        asked = []
        now = FILLER + DOC
        new = self.sync(
            self.pin(DOC, 12, 16, quote="Defrost cycles"), now, weigh=lambda quote: asked.append(quote) or ()
        )
        self.assertEqual((asked, new["sync"]), ([], "lost"))

    def test_a_copy_where_the_anchor_does_not_stand_is_not_used(self):
        """A copy whose lines at lo..hi are not the pin's (two writes in one mtime tick) is not diffed: the search
        finds the pin."""
        now = FILLER + DOC
        new = self.sync(self.pin(DOC, 1, 2), now, prev=FILLER)
        self.assertEqual((new["lo"], new["hi"]), (26, 27))

    def test_moved_record_takes_the_search_path(self):
        """A record located elsewhere (a moved checkout) is never diffed: without words beta's pin is lost, and the
        file is the located one."""
        new = self.sync(self.pin(DOC, 12, 16), FILLER + DOC, prev=DOC, path="/new/main.tex")
        self.assertEqual((new["sync"], new["file"]), ("lost", "/new/main.tex"))

    def test_a_stale_pin_is_not_followed_by_diff(self):
        """A lost pin is looked up, not diffed: its old place may hold other text. Without words, the figure stays
        lost and its record does not move."""
        new = self.sync(self.pin(DOC, 12, 16, stale=True, sync="lost"), FILLER + DOC, prev=DOC)
        self.assertEqual((new["lo"], new["stale"], new["sync"], new["rev"]), (12, True, "lost", 2))

    def test_retaken_anchor_skips_comment_lines(self):
        """The anchor taken again after a diff skips the comment lines at the range's edge, as anchor_of does."""
        prev = ["% TODO tidy this paragraph", "Alpha sentence of the pin.", "Beta sentence of the pin."]
        now = ["A new opening line."] + prev[:2] + ["Beta sentence of the pin, reworded slightly."]
        new = self.sync(self.pin(prev, 1, 3), now, prev=prev)
        self.assertEqual((new["lo"], new["hi"]), (2, 4))
        self.assertEqual(new["anchor"]["head_off"], 1)
        self.assertEqual(new["anchor"]["tail"], "Beta sentence of the pin, reworded slightly.")


# A document of one line a paragraph, and an edit of its third line that keeps none of the line's words.
PARAGRAPHS = [
    "The opening paragraph names the building and its site.",
    "",
    "Savings were quite big overall.",
    "",
    "The closing paragraph thanks the operators.",
]
REWRITTEN = "Annual electricity use fell by eighteen percent against the metered baseline."
# A document with a paragraph wrapped over four lines, lines 3 to 6.
WRAPPED = [
    PARAGRAPHS[0],
    "",
    "Savings were measured in twelve buildings",
    "over two winters, with the meters read",
    "every hour by the operators and checked",
    "against the bills of the utility.",
    "",
    PARAGRAPHS[4],
]


class SuggestionApplied(unittest.TestCase):
    """resync of a pin whose own suggested edit was put in as it stands: its text is where the pin's lines are."""

    def after(self, now, text=REWRITTEN, prev=PARAGRAPHS, later=None):
        """(lo, hi, sync) of the pin on the third line of PARAGRAPHS that suggests text, once the file reads now; with
        later, once it reads later in the save after that one."""
        return self.saved(PARAGRAPHS, (3, 3), text, [now] if later is None else [now, later], prev)

    def saved(self, before, span, text, versions, prev):
        """(lo, hi, sync) of the pin on the lines span of before that suggests text, re-synced at each of versions. prev
        is the copy the run holds of before; None for none, then or at a later save."""
        lo, hi = span
        record = {"id": 1, "file": "/ms/main.tex", "lo": lo, "hi": hi, "anchor": anchor_of(before, lo, hi)}
        record.update(synced_at=100.0, rev=2, suggest={"base": "\n".join(before[lo - 1 : hi]), "text": text})
        held = prev
        for at, now in enumerate(versions, start=2):
            new = resync_record(record, now, [norm(line) for line in now], at * 100.0, "/ms/main.tex", held)
            record, held = new or record, None if prev is None else now
        return record["lo"], record["hi"], record["sync"]

    def test_a_suggestion_put_in_as_it_stands_keeps_its_pin(self):
        """The line is replaced by the suggested one, which shares no word with it, below a line that came in the
        same save: the pin goes with it, and stays there at the next save."""
        now = ["A new title", ""] + PARAGRAPHS[:2] + [REWRITTEN] + PARAGRAPHS[3:]
        self.assertEqual(self.after(now), (5, 5, "moved +2"))
        self.assertEqual(self.after(now, later=["% note", *now]), (6, 6, "moved +1"))

    def test_without_the_version_before_a_suggestion_is_not_looked_for(self):
        """After a restart nothing tells a text that was put in from one that always stood there. A pin whose lines are
        as they were stays on them when its suggested text stands elsewhere, is a part of them, or was put in the place
        of an equal paragraph; one whose lines are gone is lost."""
        for name, before, span, text, now, want in (
            ("elsewhere", [*PARAGRAPHS, "", REWRITTEN], (3, 3), REWRITTEN, None, (4, 4, "moved +1")),
            ("a part", WRAPPED, (3, 6), "\n".join(WRAPPED[3:6]), None, (4, 7, "moved +1")),
            (
                "a twin",
                [*PARAGRAPHS, "", PARAGRAPHS[2]],
                (7, 7),
                REWRITTEN,
                [*PARAGRAPHS[:2], REWRITTEN, *PARAGRAPHS[3:], "", PARAGRAPHS[2]],
                (7, 7, "ok"),
            ),
            ("gone", PARAGRAPHS, (3, 3), REWRITTEN, [*PARAGRAPHS[:2], REWRITTEN, *PARAGRAPHS[3:]], (3, 3, "lost")),
        ):
            with self.subTest(name=name):
                versions = [["% note", *before] if now is None else now]
                self.assertEqual(self.saved(before, span, text, versions, None), want)

    def test_a_suggestion_of_several_lines_is_taken_whole(self):
        """The suggested edit parts the paragraph in two with a blank line between: the pin takes all three lines."""
        lines = [REWRITTEN, "", "Peak demand did not change."]
        now = PARAGRAPHS[:2] + lines + PARAGRAPHS[3:]
        self.assertEqual(self.after(now, "\n".join(lines)), (3, 5, "moved +0"))

    def test_a_suggestion_wrapped_anew_keeps_its_pin(self):
        """The suggested line is put in broken over two lines, as an editor that fills paragraphs leaves it."""
        first, second = REWRITTEN[:30], REWRITTEN[31:]
        now = PARAGRAPHS[:2] + [first, second] + PARAGRAPHS[3:]
        self.assertEqual(" ".join([first, second]), REWRITTEN)
        self.assertEqual(self.after(now)[:2], (3, 4))

    def test_another_edit_than_the_suggested_one_is_judged_as_before(self):
        """The line is replaced by other words than the suggested ones: nothing says they are the pin's."""
        now = PARAGRAPHS[:2] + ["Nobody measured anything during that winter."] + PARAGRAPHS[3:]
        self.assertEqual(self.after(now), (3, 3, "lost"))

    def test_a_suggestion_the_file_says_elsewhere_too_keeps_its_pin_where_it_was_put_in(self):
        """A heading renamed to one that another part has, and a value set to what other cells of the table say: only
        what stands between the pin's neighbours is asked, so the copies above and below do not matter - whether they
        were there before or came in with the same save."""
        heading = [*PARAGRAPHS[:2], "## Outcome", "", PARAGRAPHS[2], "", "## Results", "", PARAGRAPHS[4]]
        cells = ["steel", "TBD", "brick", "4.2", "glass", "TBD"]
        for name, before, at, text in (("heading", heading, 3, "## Results"), ("cell", cells, 4, "TBD")):
            with self.subTest(name=name):
                now = [*before[: at - 1], text, *before[at:]]
                self.assertEqual(self.saved(before, (at, at), text, [now], before)[:2], (at, at))
                later = [now, ["% note", *now]]
                self.assertEqual(self.saved(before, (at, at), text, later, before), (at + 1, at + 1, "moved +1"))
        both = [REWRITTEN, ""] + PARAGRAPHS[:2] + [REWRITTEN] + PARAGRAPHS[3:]
        self.assertEqual(self.after(both), (5, 5, "moved +2"))

    def test_text_that_stands_twice_in_its_place_or_stood_before_does_not_take_the_pin(self):
        """The suggested line stands at two places between the pin's neighbours, or stood elsewhere before the edit
        deleted the pinned one: the pin is lost, and no later save puts it there."""
        twice = PARAGRAPHS[:2] + [REWRITTEN, "", REWRITTEN] + PARAGRAPHS[3:]
        self.assertEqual(self.after(twice)[2], "lost")
        before = PARAGRAPHS + ["", REWRITTEN]
        gone = before[:2] + before[4:]
        self.assertEqual(self.after(gone, prev=before)[2], "lost")
        self.assertEqual(self.after(gone, prev=before, later=["% note", *gone])[2], "lost")

    def test_a_suggestion_that_is_a_part_of_the_pins_lines_does_not_shrink_it(self):
        """The suggested text is some of the pin's own lines, as they stand or joined into one. A line added elsewhere
        leaves the pin on all of them, since the text stood there before; once the edit is made the pin has the lines
        that are left."""
        joined = " ".join(WRAPPED[2:4])
        for text in ("\n".join(WRAPPED[3:6]), "\n".join(WRAPPED[2:4]), joined):
            with self.subTest(text=text):
                now = ["% note", *WRAPPED]
                self.assertEqual(self.saved(WRAPPED, (3, 6), text, [now], WRAPPED), (4, 7, "moved +1"))
        cut = [*WRAPPED[:2], *WRAPPED[3:]]
        self.assertEqual(self.saved(WRAPPED, (3, 6), "\n".join(WRAPPED[3:6]), [cut], WRAPPED)[:2], (3, 5))

    def test_a_suggestion_the_pins_own_lines_said_does_not_shrink_it_when_they_are_broken_anew(self):
        """The suggested text is a part of what the pin's lines say, and a save that breaks those lines elsewhere puts it
        on lines of its own: the end of a one-line paragraph parted in two, and two lines filled into one beside a sign
        that starts a comment in LaTeX. Nothing the pin is on has gone, so it spans all of it."""
        said = ["Savings were quite big overall.", "The meters agreed.", "Nobody complained about it."]
        whole, end = " ".join(said), " ".join(said[1:])
        share = [WRAPPED[2], "over two winters, by 18\\% on average, read", *WRAPPED[4:6]]
        for name, lines, text, now, want in (
            ("parted", [whole], end, [said[0], "", end], (3, 5)),
            ("filled", share, " ".join(share[:2]), [" ".join(share[:2]), *share[2:]], (3, 5)),
        ):
            with self.subTest(name=name):
                before, after = ([*PARAGRAPHS[:2], *rows, *PARAGRAPHS[3:]] for rows in (lines, now))
                span = (3, 2 + len(lines))
                self.assertEqual(self.saved(before, span, text, [after], before)[:2], want)
                self.assertEqual(self.saved(before, span, text, [after, ["% note", *after]], before)[:2], (4, 6))

    def test_a_suggestion_put_in_as_it_was_keeps_its_pin_though_the_document_said_its_words_before(self):
        """The edit made as suggested: a one-line paragraph cut to its first sentence, that one with nothing else in the
        file, and a heading given a name that the text below already uses in the middle of a line. All that stands in the
        place of the pin's lines is the suggested text, so the pin is on it, at this save and the next one."""
        first = "Savings were quite big overall."
        rest = (
            " The meters in the cellar agreed with the bills of the utility to within three percent."
            " Two flats on the north side stood empty during the second winter and were left out."
            " Nobody complained about cold rooms, although the set point was lowered by two degrees at night."
            " A longer study would have to follow the same families through more than one mild winter."
        )
        body = ["", "본 연구 방법은 두 단계로 이루어진다.", "", *PARAGRAPHS]
        for name, above, line, text, below in (
            ("cut", PARAGRAPHS[:2], first + rest, first, PARAGRAPHS[3:]),
            ("alone in its file", [], first + rest, first, []),
            ("heading", PARAGRAPHS[:2], "방법", "연구 방법", body),
        ):
            with self.subTest(name=name):
                before, now = ([*above, own, *below] for own in (line, text))
                at = len(above) + 1
                self.assertEqual(self.saved(before, (at, at), text, [now], before)[:2], (at, at))
                later = [now, ["% note", *now]]
                self.assertEqual(self.saved(before, (at, at), text, later, before)[:2], (at + 1, at + 1))

    def test_a_suggestion_written_beside_the_pins_line_does_not_take_it(self):
        """The suggested text was written above the pinned line, which stands as it was: the pin stays on its line, or
        on more, and is not carried to the text alone."""
        now = [*PARAGRAPHS[:2], REWRITTEN, *PARAGRAPHS[2:]]
        self.assertEqual(self.after(now), (4, 4, "moved +1"))

    def test_a_suggestion_put_in_on_another_cell_of_the_same_value_does_not_take_the_pin(self):
        """A table with a cell on each line, in which the pinned value stands in other rows too. The save adds a row and
        gives the suggested value to one of those others, the pin's cell standing as it was: the pin stays on its cell,
        though its line occurs twice in the file."""
        before = ["Material", "Value", "steel", "4.1", "brick", "TBD", "glass", "TBD"]
        now = ["Material", "Value", "timber", "4.3", "steel", "4.1", "brick", "TBD", "4.3", "glass", "TBD"]
        self.assertEqual(self.saved(before, (6, 6), "4.3", [now], before), (8, 8, "moved +2"))

    def test_text_put_in_past_another_paragraph_does_not_take_the_pin(self):
        """The suggested line was written behind the closing paragraph and the pinned one is gone: the text is not
        where the pin's lines were, at this save or a later one."""
        now = PARAGRAPHS[:2] + PARAGRAPHS[4:] + ["", REWRITTEN]
        self.assertEqual(self.after(now)[2], "lost")
        self.assertEqual(self.after(now, later=["% note", *now])[2], "lost")

    def test_a_suggestion_to_delete_leaves_nothing_to_follow(self):
        """An empty suggestion deletes the lines: once they are gone the pin is lost, not on a blank line."""
        self.assertEqual(self.after(PARAGRAPHS[:2] + PARAGRAPHS[3:], "")[2], "lost")

    def test_looking_for_a_long_suggestion_is_bounded(self):
        """A suggestion of thousands of equal lines, wrapped otherwise than the as many that the same save put in, is
        not compared line by line at each of them: the pin is judged as if it had none, and at once."""
        now = PARAGRAPHS[:2] + PARAGRAPHS[3:] + ["x"] * 60_000
        started = time.process_time()
        new = self.after(now, "x\n" * 7_000 + "x x")
        self.assertEqual(new[2], "lost")
        self.assertLess(time.process_time() - started, cpu_budget(5))

    def test_a_text_of_one_word_is_followed_too(self):
        """A suggested line of one word that no line of the version before was is the pin's, however little it says."""
        self.assertEqual(self.after(PARAGRAPHS[:2] + ["}"] + PARAGRAPHS[3:], "}"), (3, 3, "ok"))


class SelectionRelation(unittest.TestCase):
    """selection_rel() names how a selected range relates to a pin's: equal, inside, contains, partial, or None."""

    def test_selection_rel_all_four_relations(self):
        self.assertEqual(overlaps.selection_rel(4, 9, 4, 9), "equal")
        self.assertEqual(overlaps.selection_rel(5, 6, 4, 9), "inside")
        self.assertEqual(overlaps.selection_rel(3, 10, 4, 9), "contains")
        self.assertEqual(overlaps.selection_rel(8, 12, 4, 9), "partial")
        self.assertIsNone(overlaps.selection_rel(10, 12, 4, 9))


class FigureAnchorBackfill(unittest.TestCase):
    """A legacy pin on a Python script gets an anchor that skips # comment lines."""

    def test_a_python_pin_without_an_anchor_is_backfilled_past_its_comment(self):
        """The first line of the range is a # comment: head is the code line after it, head_off 1."""
        lines = ["x = 0", "# July cell", "cell = month(7)"]
        pin = OpenPin.from_record({"id": 1, "file": "/ms/figs/a.py", "lo": 2, "hi": 3})
        out = anchor_resync.resync(
            pin, LineSpan("/ms/figs/a.py", 2, 3), lines, [norm(t) for t in lines], 5.0, "/ms/figs/a.py"
        )
        self.assertEqual(
            out.record["anchor"], {"head": "cell = month(7)", "tail": "cell = month(7)", "head_off": 1, "tail_off": 0}
        )


if __name__ == "__main__":
    unittest.main()
