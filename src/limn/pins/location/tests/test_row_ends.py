"""row_ends: the text of a drag over several rows, with the words whole that the rows break without a hyphen.

Run: uv run pytest -q src/limn/pins/location/tests/test_row_ends.py
"""

from unittest import mock

import pytest
from hypothesis import given, strategies as st

from limn.pins.location import input as location_input, resolve, source
from limn.pins.location.row_ends import joined_rows

from helpers import Base, ps

SOURCE = (
    "축열조의 온도를 일정하게 유지하기 위하여",
    "제어기를 사용하고, 그 해석을 할 수 있다.",
    "温度を一定に保つ。",
    "保持温度",
)


@pytest.mark.parametrize(
    ("printed", "said"),
    [
        ("제어기를 사용하\n고, 그 해", "제어기를 사용하고, 그 해"),
        ("그 해\n석을 할\n수 있\n다.", "그 해석을 할 수 있다."),
        ("유지하기\n위하여 제\n어기를", "유지하기 위하여 제어기를"),
        ("温度を一\n定に保", "温度を一定に保"),
        ("온도를 $T$\n일정하게", "온도를 $T$ 일정하게"),  # a row that ends with another script is left as it is
        ("명령이 찍\n은 글", "명령이 찍 은 글"),  # what the manuscript does not hold keeps its space
        ("  온도를\t일정하게\n\n", "온도를 일정하게"),
    ],
)
def test_a_word_that_a_row_breaks_is_whole_again_where_the_manuscript_has_it_so(printed, said):
    """Only a row's end within a word goes; one between two words is the space it stands for."""
    assert joined_rows(printed, SOURCE) == said


def test_a_row_end_that_may_be_either_keeps_its_space():
    """The manuscript holds the same letters as one word and as two."""
    assert joined_rows("한\n번", ("한번 더", "단 한 번")) == "한 번"
    assert joined_rows("단 한\n번", ("한번 더", "단 한 번")) == "단 한 번"
    assert joined_rows("한\n번 더", ("한번 더", "단 한 번")) == "한번 더"


@given(st.lists(st.text("가나다 ", min_size=1, max_size=12), min_size=1, max_size=4), st.data())
def test_no_space_of_the_manuscript_is_lost_and_none_is_added_but_where_a_row_ends(lines, data):
    """Whatever part of the manuscript is printed in whatever rows: what comes out is that part, but that a row's end within
    a word may still be a space where the manuscript has the same letters parted elsewhere."""
    text = " ".join(" ".join(lines).split())
    cuts = data.draw(st.sets(st.integers(1, max(1, len(text) - 1)), max_size=3))
    rows = [text[a:b] for a, b in zip([0, *sorted(cuts)], [*sorted(cuts), len(text)], strict=True)]
    said = joined_rows("\n".join(row.strip() for row in rows), lines)
    assert said.replace(" ", "") == text.replace(" ", "")
    held = said
    for word in text.split():
        assert held.replace(" ", "").startswith(word)
        taken = len(word)
        while taken:
            held = held.lstrip()
            taken, held = taken - 1, held[1:]
        assert not held or held[0] == " ", (rows, said)


def test_a_text_without_such_an_end_is_only_put_on_one_line():
    """English is as it was: its words end where a row does, or with a hyphen, which stays."""
    assert joined_rows("the insu-\nlation  of\nwalls", ("the insulation of walls",)) == "the insu- lation of walls"


class QuoteOfAPick(Base):
    """What a pin keeps of the text that was dragged over."""

    def test_the_quote_has_a_word_whole_that_the_page_breaks(self):
        """The words of the file that the drag is placed in tell which end of a row is a space."""
        text = "\\begin{document}\n축열조의 온도를 일정하게 유지할 수 있다.\n\\end{document}\n"
        self.main.write_text(text, encoding="utf-8")
        D = ps.APP.docs[0]
        request = location_input.PickRequest(D.dir / "pages", 1, (10.0, 20.0, 150.0, 60.0), (600.0, 800.0), None)
        with (
            mock.patch.object(source, "by_synctex", return_value=(str(D.build / "main.tex"), 2, 2)),
            mock.patch.object(source, "region_text", return_value="온\n도를 일정\n하게 유지할\n수 있다."),
            mock.patch.object(source.PageWordsCache, "read", return_value=()),
        ):
            got = resolve.pick(D, request, ps.APP.location_service.context())
        assert isinstance(got, resolve.Picked), got
        self.assertEqual((got.traced.lo, got.quote), (2, "온도를 일정하게 유지할 수 있다."))
