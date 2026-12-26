"""row_ends: the text of a drag over several rows, with the words whole that the rows break without a hyphen.

Run: uv run pytest -q src/limn/pins/location/tests/test_row_ends.py
"""

from unittest import mock

import pytest
from hypothesis import given, strategies as st

from limn.pins.location import input as location_input, resolve, source
from limn.platform.row_ends import joined_rows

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


JAPANESE = (
    "255の和文文字は、次の行へ続く。JFM ファイルを読む。",
    "本文を解説する",
    "（内部コード）である．便宜のため",
)


@pytest.mark.parametrize(
    ("printed", "said"),
    [
        (
            "255 の和文文字は、\n次の行",
            "255の和文文字は、次の行",
        ),  # a quarter of a letter, and a row that ends behind a stop
        ("続く。JFM ファイルを", "続く。JFM ファイルを"),  # the manuscript has this space itself
        ("本 文 を 解 説 す る", "本文を解説する"),  # a row set out to its full width
        ("（内部コード） である． 便宜", "（内部コード）である．便宜"),
        ("和文 値", "和文 値"),  # two cells of a table: the manuscript does not hold them side by side
        ("本 文 を\n解 説 す る 255 の 和", "本文を解説する 255の和"),
    ],
)
def test_a_space_that_only_the_page_has_beside_kana_and_chinese_letters_goes(printed, said):
    """The quote is spaced as the manuscript is, so that it is found there."""
    assert joined_rows(printed, JAPANESE) == said


def test_only_the_spaces_of_the_part_that_is_asked_for_are_looked_at():
    """A drag over a page of letters set apart is not looked up to its end for a quote of a few."""
    assert joined_rows("本 文 を 解 説", JAPANESE, 2) == "本文 を 解 説"


def test_korean_beside_chinese_letters_keeps_its_spaces():
    """Hangul has spaces of its own, also beside a word in Chinese letters."""
    lines = ("韓國 사람은 漢字를 쓴다",)
    assert joined_rows("韓國 사람은 漢 字를\n쓴다", lines) == "韓國 사람은 漢字를 쓴다"


def test_a_row_end_that_may_be_either_keeps_its_space():
    """The manuscript holds the same letters as one word and as two."""
    assert joined_rows("한\n번", ("한번 더", "단 한 번")) == "한 번"
    assert joined_rows("단 한\n번", ("한번 더", "단 한 번")) == "단 한 번"
    assert joined_rows("한\n번 더", ("한번 더", "단 한 번")) == "한번 더"


def test_a_space_kept_for_want_of_an_answer_tells_nothing_of_the_next():
    """The first end may be either, so its space is no part of what the manuscript is asked for the second."""
    assert joined_rows("가\n가\n가 가가 가", ("가가 가", "가가 가")) == "가 가 가 가가 가"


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
