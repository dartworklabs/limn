"""Rewrapping a passage can invalidate every line of a pin while keeping all its words."""

import pytest

from limn.pins.location.anchor_resync import resync
from limn.pins.location.followed_lines import follow_by_diff
from limn.pins.location.line_anchors import anchor_of
from limn.pins.location.line_diff import Previous
from limn.pins.location.tex_lines import norm
from limn.pins.model import parse_pin

SENTENCE = "처리군의 온도가 대조군보다 높았다."
WRAPPED = ["처리군의 온도가", "대조군보다 높았다."]


def synced(previous, current, lo, hi, live, **fields):
    """Re-match one open manuscript pin after a save with or without the previous version in memory."""
    record = dict(id=1, file="main.tex", lo=lo, hi=hi, anchor=anchor_of(previous, lo, hi), synced_at=1, rev=5, **fields)
    pin = parse_pin(record)
    copy = Previous(previous, current) if live else None
    updated = resync(pin, pin.core.place, current, [norm(line) for line in current], 2, "main.tex", copy)
    return updated.record


@pytest.mark.parametrize("live", [True, False])
@pytest.mark.parametrize(
    ("old", "new"),
    [
        ([SENTENCE], ["   처리군의\t온도가 ", "대조군보다   높았다."]),
        (WRAPPED, [SENTENCE]),
        (WRAPPED, ["처리군의", "온도가 대조군보다", "높았다."]),
        (
            ["An unusually long sentence about temperature differentials in room 3."],
            ["An unusually long sentence about temperature", "differentials in room 3."],
        ),
        (["Observations follow.", SENTENCE], ["Observations follow.", *WRAPPED]),
    ],
)
def test_reflow_keeps_the_whole_passage_and_refreshes_both_ends(old, new, live):
    """Line count and spacing may change. The exact new edges must be available for the next build and edit."""
    previous = ["Opening.", *old, "End."]
    current = ["New heading.", "Opening.", *new, "End."]
    result = synced(previous, current, 2, len(old) + 1, live, via="synctex", quote="온도가")
    assert (result["lo"], result["hi"], result["rev"], result["sync"]) == (3, len(new) + 2, 6, "moved +1")
    assert result["anchor"] == anchor_of(current, 3, len(new) + 2)
    assert result["quote"] == "온도가"


@pytest.mark.parametrize("live", [True, False])
@pytest.mark.parametrize(
    "new",
    [
        [*WRAPPED, "Gap.", *WRAPPED],
        [],
        ["Unrelated."],
    ],
)
def test_reflow_never_guesses_between_copies(new, live):
    """Two complete matches or no full passage leave this pin lost even when the quote would match."""
    result = synced(
        ["Opening.", SENTENCE, "End."], ["Opening.", *new, "End."], 2, 2, live, via="synctex", quote="온도가"
    )
    assert result["stale"] and result["sync"] == "lost"


@pytest.mark.parametrize("new", [[WRAPPED[0], "", WRAPPED[1]], ["처리군의 실내 온도가", WRAPPED[1]]])
def test_a_passage_parted_or_reworded_as_it_is_wrapped_is_followed_only_from_the_version_before(new):
    """A paragraph break put into the passage, or a word of it changed, makes it no rewrap. The version before the save
    shows that these lines replaced it and nothing else; without it, the passage is not put together from parts."""
    previous, current = ["Opening.", SENTENCE, "End."], ["Opening.", *new, "End."]
    result = synced(previous, current, 2, 2, True, via="synctex", quote="온도가")
    assert (result["lo"], result["hi"], result.get("stale", False)) == (2, len(new) + 1, False)
    result = synced(previous, current, 2, 2, False, via="synctex", quote="온도가")
    assert result["stale"] and result["sync"] == "lost"


def test_diff_does_not_take_an_old_wrapped_copy_or_cross_a_surviving_neighbour():
    """A duplicate that was already there or appeared beyond a matched neighbour is no evidence of a rewrap."""
    assert follow_by_diff([SENTENCE, "Divider.", *WRAPPED], ["Divider.", *WRAPPED], 1, 1) is None
    assert follow_by_diff([SENTENCE, "Divider."], ["Divider.", *WRAPPED], 1, 1) is None


def test_reflow_does_not_revive_a_lost_pin():
    """The stored text of a previously lost pin could now be another block's, so the strict stale rule still holds."""
    result = synced([SENTENCE], WRAPPED, 1, 1, True, stale=True)
    assert result["stale"] and result["sync"] == "lost"


@pytest.mark.parametrize("live", [True, False])
def test_a_repeated_wrapped_passage_cannot_win_by_its_first_forty_characters(live):
    """A duplicate rewrap remains ambiguous even when the old line's long prefix is at its old number."""
    wrapped = ["An unusually long sentence about temperature", "differentials in room 3."]
    result = synced([" ".join(wrapped)], wrapped * 2, 1, 1, live)
    assert result["stale"] and result["sync"] == "lost"
