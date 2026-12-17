"""Re-anchoring bench: generated manuscripts under random edits, every open pin re-synced after every save and
classified against where its text really is (docs/adr/0063-resync-follows-edits-by-line-diff.md,
docs/handbook/verification.md).

A wrong answer said to be right - a pin moved onto other text without being marked lost - is the failure this bench
is for: on a live server, where the run keeps the version each pin was synced at, there is none outside the two edits
nothing can tell from a replacement (a block replaced in place, a copied block rewritten), counted apart with a
ceiling. After a restart the re-sync has no copy and searches by the anchor: wrong answers and pins lost while their
text is there each stay under a ceiling. The bounds are this code's measured shares with a margin; a regression shows
as a failed bound. Seeds start at 5000, which no threshold was tuned on.

Run: uv run pytest -q src/limn/pins/location/tests/test_resync_bench.py -s
"""

from collections.abc import Mapping

import pytest

from limn.pins.location.mapping import norm
from limn.pins.location.position import Previous, resync
from limn.pins.location.source import TokenCache
from limn.pins.model import parse_pin

from helpers_resync import PATH, run_live, run_restart, table

SEED = 5000
LIVE_CHAINS = 30  # 30 saves each
RESTART_CHAINS = 60
EDITS = 30
# The share (%) of exact answers a live server keeps at least: measured, less two points.
LIVE_EXACT = {(1, "real"): 91, (5, "real"): 89, (1, "stress"): 89, (5, "stress"): 87}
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
