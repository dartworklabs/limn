"""A pin stays on its Korean text when the spaces between the words were corrected (limn.platform.hangul_spacing).

Run: uv run pytest -q src/limn/pins/location/tests/test_hangul_spacing.py
"""

import pytest
from hypothesis import given, strategies as st

from limn.pins.location.followed_lines import follow_by_diff
from limn.platform import hangul_spacing
from limn.platform.hangul_spacing import spaced_as

BEFORE = [
    "\\section{측정}",
    "창의 표면 온도는 겨울 내내 떨어졌다.",
    "위와 같은 행렬은 아래와 같은 리스트로 표현할 수 있다.",
    "두 값의 차이는 센서의 오차보다 작다.",
    "",
    "다음 장에서 결과를 정리한다.",
]
# What an edit made of line 3 of BEFORE.
EDITS = {
    "spaces taken out": "위와같은 행렬은 아래와같은 리스트로 표현할수있다.",
    "spaces put in": "위와 같은 행렬 은 아래 와 같은 리스트 로 표현 할 수 있다.",
    "spaces moved": "위 와같은 행렬은아래와 같은 리스트로표현할 수있다.",
    "a word changed as well": "위와같은 행렬은 다음과같은 리스트로 표현할수있다.",
}
# Lines of a few letters, spaces and commands, near enough to one another to share words.
LINES = st.lists(st.text(alphabet="가나다는 a$.\\\t", max_size=12), max_size=6)


@pytest.mark.parametrize("edit", EDITS)
def test_a_pin_stays_on_a_korean_line_whose_spacing_was_corrected(edit: str) -> None:
    """The line has the pin's letters, all or nearly all, though hardly one word between two spaces is the same. Two new lines
    came in above it, so that its place alone tells nothing."""
    now = [*BEFORE[:2], "새로 넣은 문장이 여기에 있다.", "다른 문장도 하나 더 넣었다.", EDITS[edit], *BEFORE[3:]]
    assert follow_by_diff(BEFORE, now, 3, 3) == (5, 5)


def test_a_pin_is_lost_when_its_line_went_and_the_next_one_had_its_spacing_corrected() -> None:
    """A corrected neighbour is that neighbour, not the pinned line written anew."""
    now = [*BEFORE[:2], "두값의 차이는 센서의오차보다 작다.", *BEFORE[4:]]
    assert follow_by_diff(BEFORE, now, 3, 3) is None
    assert follow_by_diff(BEFORE, now, 4, 4) == (3, 3)


def test_a_space_that_the_text_before_writes_both_ways_stays_as_the_edit_has_it() -> None:
    """Nothing tells which of the two it was."""
    before = ["그때 할 수 있다고 했다.", "이제 할 수있다고 한다."]
    now = ["모두 할 수있다고 한다."]
    assert spaced_as(before, now, {0, 1}, {0}) is now


def test_two_lines_that_differ_in_their_spaces_alone_are_not_taken_for_one_another() -> None:
    """The one that was taken out may be either, so the edited line keeps its own spaces, and the pin of the line that went
    is not carried to it by the order of the two."""
    before = ["할 수 있다.", "다른 문장이 여기 있다.", "할수있다."]
    now = ["할 수있다."]
    assert spaced_as(before, now, {0, 2}, {0}) is now


def test_a_space_that_stands_beside_no_hangul_syllable_is_left_as_it_is() -> None:
    """Between digits it tells one number from another, also in a line whose letters are all the same."""
    assert spaced_as(["표 1 23의 값"], ["표12 3 의 값"], {0}, {0}) == ["표 12 3의 값"]


def test_lines_past_the_bound_are_read_as_they_are(monkeypatch: pytest.MonkeyPatch) -> None:
    """The reading is under the pin lock, so a rewritten book is not read for its spaces."""
    now = [EDITS["spaces taken out"]]
    assert spaced_as(BEFORE, now, {2}, {0}) == [BEFORE[2]]
    monkeypatch.setattr(hangul_spacing, "SPACING_CHARACTERS", 20)
    assert spaced_as(BEFORE, now, {2}, {0}) is now


@given(LINES, LINES)
def test_no_letter_and_no_line_is_changed(before: list[str], now: list[str]) -> None:
    """Whatever the two versions hold, only spaces differ, and only beside a Hangul syllable."""
    read = spaced_as(before, now, set(range(len(before))), set(range(len(now))))
    assert ["".join(line.split()) for line in read] == ["".join(line.split()) for line in now]
    assert [line for line in read if not hangul(line)] == [line for line in now if not hangul(line)]


def hangul(line: str) -> bool:
    """Whether the line holds a Hangul syllable."""
    return any("가" <= letter <= "힣" for letter in line)
