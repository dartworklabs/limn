"""Re-anchoring bench: generated manuscripts under random edits, every open pin re-synced after every save and
classified against where its text really is (docs/adr/0064-resync-follows-edits-by-line-diff.md,
docs/handbook/verification.md).

A wrong answer said to be right - a pin moved onto other text without being marked lost - is the failure this bench
is for: on a live server, where the run keeps the version each pin was synced at, there is none outside the edits
nothing can tell from a replacement (a block replaced in place, a copied block rewritten, a block copied and changed
in place within one save), counted apart with a ceiling. Rows that keep half of each other's words (a list, a table)
are edited apart from those, one save each: there too no pin lands on the row beside its own, and a table run again
with every value drawn anew keeps each pin on its row, whether a word, a number or two words name the row. Paragraphs
of one line are edited apart as well, each in the save that parts it in two or puts another beside it. After a
restart the re-sync has no copy and searches by the anchor: wrong answers and pins lost while their text is there each
stay under a ceiling. The bounds are this code's measured shares with a margin; a regression shows as a failed bound.
Seeds start at 5000, which no threshold was tuned on.

Run: uv run pytest -q src/limn/pins/location/tests/test_resync_bench.py -s
"""

from collections.abc import Mapping

import pytest

from limn.pins.location.anchor_resync import resync
from limn.pins.location.line_diff import Previous
from limn.pins.location.source import TokenCache
from limn.pins.location.tex_lines import norm
from limn.pins.model import parse_pin

import helpers_resync
from helpers_resync import (
    ALIKE_OPS,
    CELL_OPS,
    PARAGRAPH_OPS,
    PATH,
    SUGGESTIONS,
    TABLE_NAMES,
    TABLE_VALUES,
    Chain,
    Line,
    classify,
    run_alike,
    run_cells,
    run_live,
    run_paragraphs,
    run_restart,
    run_suggestions,
    run_table,
    table,
)

SEED = 5000
LIVE_CHAINS = 30  # 30 saves each
RESTART_CHAINS = 60
ALIKE_BLOCKS = 150
EDITS = 30
# The share (%) of exact answers a live server keeps at least: measured, less two points.
LIVE_EXACT = {(1, "real"): 91, (5, "real"): 89, (1, "stress"): 90, (5, "stress"): 89}
# The same for one save among alike rows, by what it does to a row and the one next to it (helpers_resync.ALIKE_OPS).
ALIKE_EXACT = {
    "change": 98,
    "change_both": 98,
    "delete": 83,
    "delete_change_next": 77,
    "swap": 75,
    "swap_change_both": 48,
    "insert": 98,
}
PARAGRAPH_DOCUMENTS = 150
PARAGRAPH_EXACT = 98  # the same for one save to a paragraph of one line, whatever it brings beside it
SUGGESTED_DOCUMENTS = 200
# What a live server follows without a miss, though the document said all but the first text before, and says the second
# one at two places now.
SUGGESTED_FOLLOWED = (("fresh", "applied"), ("elsewhere", "applied"), ("end", "applied"), ("signed", "broken"))
# What one save of a table of few values may do to the pin of a cell that suggests another value, by what it did with that
# value (run_cells): the greatest share (%) on another line, and the least on its own. What is left of the first are rows
# that nothing tells apart: a copy of the pinned row came in beside it.
SUGGESTED_CELLS = 2_000
SUGGESTED_CELL_WRONG = {"applied": 6, "added": 1, "another": 2}
SUGGESTED_CELL_EXACT = {"applied": 79, "added": 57, "another": 64}
SUGGESTED_BROKEN_EXACT = 84  # % whole; the rest keep all but a few words that were parted from a line
TABLES = {5: 60, 20: 20, 60: 8}  # rows of a results table -> how many such tables
# The share (%) exact when two rows of such a table change places around a third: the rows that did not move.
APART_EXACT = {5: 83, 20: 95, 60: 98}
# The share (%) of pins a moved or deleted row may leave on another row: of three kinds drawn from four, a row that moved
# now and then draws the very ones it had, and a pin on it and its neighbour then spans the row between them.
TABLE_WRONG = {"decimals": 0, "best": 0, "integers": 0, "kinds": 0.2}
AMBIGUOUS_MAX = 0.5  # % of live observations a pin on an ambiguously edited block may be wrong
RESTART_WRONG_MAX = 1.0  # % of restart observations wrong, ambiguous ones included
# The share (%) of pins lost after a restart while their text is there: measured, plus two points.
RESTART_LOST_FALSE = {(1, "real"): 7, (5, "real"): 13, (1, "stress"): 14, (5, "stress"): 29}


def sync_now(
    records: list[dict[str, object]], lines: list[str], version: int, kept: Mapping[int, list[str]]
) -> list[dict[str, object] | None]:
    """The records of one file re-synced as sync_all re-syncs them: the version each was synced at, if kept, diffed
    once (Previous), a quote weighed in the file now."""
    nlines = [norm(t) for t in lines]
    tokens = TokenCache()

    def weigh(quote):
        """The quote's word weights in the file now."""
        return tokens.weights(quote, lines, (PATH, version, 0))

    previous = {at: Previous(copy, lines) for at, copy in kept.items()}
    out: list[dict[str, object] | None] = []
    for record in records:
        pin = parse_pin(record)
        at = pin.core.synced_at
        prev = previous.get(int(at)) if at is not None else None
        new = resync(pin, pin.core.place, lines, nlines, version, PATH, prev, weigh)
        out.append(None if new is None else new.record)
    return out


def share(tally, *names):
    """The percentage of all observations in the categories named."""
    return 100 * sum(tally[n] for n in names) / sum(tally.values())


def test_near_is_a_range_that_strays_at_most_a_couple_of_lines():
    """A range a line or two off its text is near; one that takes in a whole other block is wrong."""
    assert classify({"lo": 42, "hi": 48}, (43, 48), False) == "near"
    assert classify({"lo": 44, "hi": 47}, (43, 48), False) == "near"
    assert classify({"lo": 37, "hi": 48}, (43, 48), False) == "wrong"
    assert classify({"lo": 37, "hi": 48}, (43, 48), True) == "wrong_ambiguous"


def test_an_ambiguous_edit_excuses_a_pin_only_until_it_is_placed_again():
    """A pin whose block went through an ambiguous edit is excused while it stays misplaced; once it lands right or
    is lost, a later wrong placement counts as wrong."""
    chain = Chain.made(SEED, "real")
    chain.ambiguous[0] = True
    chain.sync(lambda records, lines, version, kept: [None] * len(records), keep=True)
    assert chain.ambiguous[0] is False


def scripted(chain, steps):
    """An edit function for Chain.edit that plays steps on the first pin's block: "copy" appends a copy of its first
    line, "change" reports the block changed in place, "drop" deletes the copies made so far."""
    original = min(chain.truths[0].lids)
    plays = iter(steps)

    def edit(corpus, doc):
        step = next(plays)
        if step == "copy":
            line = Line("copied", corpus.new_id(), 0)
            corpus.copy_of[line.lid] = original
            doc = [*doc, line]
        elif step == "drop":
            doc = [line for line in doc if line.lid not in corpus.copy_of]
        return doc, frozenset(), chain.truths[0].lids if step == "change" else frozenset()

    return edit


def test_a_block_copied_and_changed_in_one_save_is_ambiguous(monkeypatch):
    """A block copied and then changed in place within one save keeps no more of its old lines than its copy does:
    its pin is marked ambiguous. Changed a save later, after a diff saw the copy arrive, it is not."""
    chain = Chain.made(SEED, "real")
    monkeypatch.setattr(helpers_resync, "edit", scripted(chain, ["copy", "change"]))
    chain.edit(2)
    assert chain.ambiguous[0] is True

    chain = Chain.made(SEED, "real")
    monkeypatch.setattr(helpers_resync, "edit", scripted(chain, ["copy", "change"]))
    chain.edit(1)
    chain.edit(1)
    assert chain.ambiguous[0] is False


def test_a_copy_deleted_within_the_save_leaves_nothing_to_confuse(monkeypatch):
    """A block copied, changed in place and its copy deleted, all in one save: only the original is left, so a
    wrong placement of its pin counts as wrong."""
    chain = Chain.made(SEED, "real")
    monkeypatch.setattr(helpers_resync, "edit", scripted(chain, ["copy", "change", "drop"]))
    chain.edit(3)
    assert chain.ambiguous[0] is False


def test_only_a_copy_made_before_the_change_confuses_it(monkeypatch):
    """A block copied, changed in place, its copy deleted and the changed block copied again, all in one save: the
    copy left was made from the changed block, after the change, so nothing marks the pin ambiguous."""
    chain = Chain.made(SEED, "real")
    monkeypatch.setattr(helpers_resync, "edit", scripted(chain, ["copy", "change", "drop", "copy"]))
    chain.edit(4)
    assert chain.ambiguous[0] is False


@pytest.mark.parametrize("mix", ["real", "stress"])
@pytest.mark.parametrize("batch", [1, 5])
def test_a_live_server_moves_no_pin_onto_other_text(mix, batch):
    """Saves of one and of five edits: no pin lands silently on other text; the ambiguous edits stay rare; most
    pins land exactly."""
    tally = run_live(sync_now, LIVE_CHAINS, EDITS, batch, mix, SEED)
    print("\nlive batch=%d %-6s" % (batch, mix), table(tally))
    assert tally["wrong"] == 0
    assert share(tally, "wrong_ambiguous") <= AMBIGUOUS_MAX
    assert share(tally, "exact") >= LIVE_EXACT[(batch, mix)]


@pytest.mark.parametrize("mix", ["real", "stress"])
@pytest.mark.parametrize("k", [1, 5])
def test_a_restart_searches_without_a_copy(mix, k):
    """K edits while the server was down, then one re-sync with no copy: wrong answers and pins lost with their text
    still there stay under their ceilings."""
    tally = run_restart(sync_now, RESTART_CHAINS, k, mix, SEED)
    print("\nrestart K=%d %-6s" % (k, mix), table(tally))
    assert share(tally, "wrong", "wrong_ambiguous") <= RESTART_WRONG_MAX
    assert share(tally, "lost_false") <= RESTART_LOST_FALSE[(k, mix)]


@pytest.mark.parametrize("op", ALIKE_OPS)
def test_a_live_server_moves_no_pin_onto_the_row_beside_it(op):
    """One save that edits a row and the one next to it, among rows that keep half of each other's words: no pin of a
    row or of two lands silently on another row - not when its row was deleted and the next one changed, nor when the
    two changed places - and as many as before land exactly."""
    tally = run_alike(sync_now, ALIKE_BLOCKS, op, SEED)
    print("\nalike %-18s" % op, table(tally))
    assert tally["wrong"] == 0
    assert tally["near"] == 0 or op == "swap"  # two rows one of which moved past a third line span all three
    assert share(tally, "exact") >= ALIKE_EXACT[op]


@pytest.mark.parametrize("op", PARAGRAPH_OPS)
def test_a_paragraph_edited_in_the_save_that_puts_another_beside_it_keeps_its_pin(op):
    """One save that rewords a paragraph of one line and parts it in two, or puts another paragraph beside it: no pin
    lands silently on other text, and most span the paragraph's text and nothing else."""
    tally = run_paragraphs(sync_now, PARAGRAPH_DOCUMENTS, op, SEED)
    print("\nparagraph %-12s" % op, table(tally))
    assert tally["wrong"] == 0
    assert share(tally, "exact") >= PARAGRAPH_EXACT


@pytest.mark.parametrize("keep", [True, False], ids=["live", "restarted"])
@pytest.mark.parametrize(("text", "first"), SUGGESTIONS)
def test_a_suggested_text_takes_its_pin_nowhere_but_where_it_was_put_in(text, first, keep):
    """Two saves of a pin that suggests an edit. A text that was not put in - one that says a part of the pin's own
    lines, or stands elsewhere in the document - moves the pin nowhere, with the version before at hand or without it.
    Nor does it shrink the pin on a live server when the pin's own lines are only broken anew, so that it stands on
    lines of its own. One that was put in keeps its pin on a live server; after a restart that pin is lost, not on other
    text."""
    tally = run_suggestions(sync_now, SUGGESTED_DOCUMENTS, text, first, keep, SEED)
    print("\nsuggested %-9s %-9s %s" % (text, first, "live" if keep else "restarted"), table(tally))
    assert tally["wrong"] == 0
    if first == "untouched" or (keep and (text, first) in SUGGESTED_FOLLOWED):
        assert tally["exact"] == sum(tally.values())
    if keep and first == "broken":
        assert share(tally, "exact") >= SUGGESTED_BROKEN_EXACT


@pytest.mark.parametrize("op", CELL_OPS)
def test_a_suggested_value_takes_the_pin_of_a_cell_only_where_that_cell_got_it(op):
    """One save of a table with a cell on each line, whose few values stand in many rows. The pin of a cell that got the
    value it suggests stays on it. Where that value was added on a line of its own or given to another cell, the pinned
    one standing as it was, the pin does not go to it."""
    tally = run_cells(sync_now, SUGGESTED_CELLS, op, SEED)
    print("\nsuggested cell %-8s" % op, table(tally))
    assert share(tally, "wrong", "near") <= SUGGESTED_CELL_WRONG[op]
    assert share(tally, "exact") >= SUGGESTED_CELL_EXACT[op]


@pytest.mark.parametrize("size", TABLES)
@pytest.mark.parametrize("values", TABLE_VALUES)
@pytest.mark.parametrize("names", TABLE_NAMES)
def test_a_table_run_again_keeps_every_pin_on_its_row(names, values, size):
    """One save that draws every value of every row anew, some of them the old ones of another row, and moves no row:
    the pin of each row and of every two stays where it is, also when another value of a column is in bold now."""
    tally = run_table(sync_now, TABLES[size], size, names, values, "again", SEED)
    print("\nagain %-6s %-8s %2d rows" % (names, values, size), table(tally))
    assert tally["exact"] == sum(tally.values()) > 500


@pytest.mark.parametrize("size", TABLES)
@pytest.mark.parametrize("values", TABLE_VALUES)
@pytest.mark.parametrize("names", TABLE_NAMES)
def test_a_row_that_left_a_table_run_again_takes_no_other_row(names, values, size):
    """A row leaves the table in the save that draws every value anew: every pin of a row still there is on it, and that
    of the row that left is lost."""
    tally = run_table(sync_now, TABLES[size], size, names, values, "again_delete", SEED)
    print("\nrow left %-6s %-8s %2d rows" % (names, values, size), table(tally))
    assert tally["exact"] + tally["lost_ok"] == sum(tally.values()) > 500


@pytest.mark.parametrize("size", TABLES)
@pytest.mark.parametrize("values", TABLE_VALUES)
@pytest.mark.parametrize("names", TABLE_NAMES)
def test_rows_that_change_places_around_one_that_stays_do_not_swap_their_pins(names, values, size):
    """Two rows change places around a third in the save that changes the values of both: each new line stands in a
    stretch of its own, and no pin lands on the other row."""
    tally = run_table(sync_now, TABLES[size], size, names, values, "swap_apart", SEED)
    print("\nswap apart %-6s %-8s %2d rows" % (names, values, size), table(tally))
    assert share(tally, "wrong", "near") <= TABLE_WRONG[values]
    assert share(tally, "exact") >= APART_EXACT[size]
