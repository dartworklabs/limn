"""follow_by_diff on the smallest edits that ask one of its rules each: a document of a few lines before and after, the
pinned lines, and where they are now.

Run: uv run pytest -q src/limn/pins/location/tests/test_small_edits.py
"""

import pytest

from limn.pins.location.followed_lines import follow_by_diff

SENTENCE = "The heat pump kept the room warm all winter."
WRAPPED = ["The heat pump kept", "the room warm all winter."]
WRAPPED_ANEW = ["The heat pump kept the room", "warm all winter."]


@pytest.mark.parametrize(
    ("before", "after", "pinned", "now"),
    [
        pytest.param(
            ["delta & 2 & 6 \\\\", "roof & 6 & 1 \\\\", "", ""],
            ["roof & 6 & 1 \\\\", "", "", ""],
            (1, 3),
            (1, 1),
            id="the first row is deleted: the row that is left, without the blank lines that moved up",
        ),
        pytest.param(
            ["", "frost on the outdoor coil", "alpha tank at noon", "winter gamma slab valve meter", "loop slab"],
            ["", "frost on the outdoor coil", "alpha tank at noon", "", "loop slab"],
            (2, 4),
            (2, 3),
            id="the last line is emptied: the lines that are left",
        ),
        pytest.param(
            ["pump winter", "valve alpha", "roof & 7 & 9 \\\\", "heat & 8 & 2 \\\\"],
            ["pump winter", "valve alpha", "roof & 7 & 9", "\\\\", "heat & 8 & 2 \\\\"],
            (1, 3),
            (1, 4),
            id="the last line is parted in two: both parts",
        ),
        pytest.param(
            ["7 slab 7", "roof pump winter delta"],
            ["roof pump", "winter delta"],
            (2, 2),
            (1, 2),
            id="the line is parted and the one above deleted: both parts",
        ),
        pytest.param(
            [SENTENCE, "Divider."],
            [*WRAPPED, "Divider."],
            (1, 1),
            (1, 2),
            id="wrapped anew above a line that stayed",
        ),
        pytest.param(
            ["Divider.", SENTENCE],
            [*WRAPPED, "Divider."],
            (2, 2),
            None,
            id="the same words on the other side of a line that stayed",
        ),
        pytest.param(
            [*WRAPPED, SENTENCE],
            WRAPPED_ANEW,
            (3, 3),
            None,
            id="the words stood twice before, and the copy that is left may be the other one",
        ),
        pytest.param(
            ["gamma & 1 & 8 \\\\", "tank & 3 & 3 \\\\", "delta 7"],
            ["tank & 3 & 3 \\\\", "gamma & 1 & 8 \\\\", "delta 7"],
            (2, 3),
            None,
            id="a line of another place stands between the two now",
        ),
        pytest.param(
            ["first remark", "meter & 1 & 6 \\\\", "frost & 1 & 1 \\\\", "tank valve", "7 delta 3.5", ""],
            ["first remark", "7 delta 3.5", "frost & 1 & 1 \\\\", "delta valve", "meter & 1 & 6 \\\\", ""],
            (1, 3),
            None,
            id="lines of another place stand among the three now",
        ),
        pytest.param(
            ["\\item", "gamma & 9 & 2 \\\\", ""],
            ["\\item", "\\item", "gamma & 9 & 2 \\\\ "],
            (1, 3),
            (2, 3),
            id="a second \\item above: the one that stands right above the row",
        ),
        pytest.param(
            ["roof & 6 & 4 \\\\", "heat slab valve", "meter & 5 & 4 \\\\", "winter tank slab"],
            ["heat slab valve", "roof & 6 & 4 \\\\", "meter & 5 & 4 \\\\", "winter tank slab", "winter tank slab"],
            (3, 4),
            (3, 4),
            id="a copy of the last line below it stays outside",
        ),
        pytest.param(
            ["head", "tank & 1 & 2 \\\\", "meter loop", "valve & 5 & 3 \\\\", "pump & 2 & 9 \\\\", "\\hline"],
            ["head", "tank & 1 & 2 \\\\", "\\hline", "valve & 5 & 3 \\\\", "pump & 2 & 9 \\\\", "new", "\\hline"],
            (2, 6),
            (2, 7),
            id="a line put inside that the range holds already, and another: all of it stays",
        ),
        pytest.param(
            ["alpha & 6 & 5 \\\\", "tank & 7 & 9 \\\\"],
            ["gamma & 3 & 9 \\\\", "alpha & 6 & 5 \\\\ tank & 7 & 9 loop"],
            (2, 2),
            None,
            id="joined to another row in a line that says more of that one",
        ),
        pytest.param(
            ["\\end{figure}", "alpha tank frost delta", "closing remark"],
            ["\\end{figure} alpha tank frost delta", "closing remark"],
            (1, 1),
            (1, 1),
            id="the line below was joined to it",
        ),
        pytest.param(
            ["", "winter duct heat"],
            ["% ", "winter", "duct frost"],
            (2, 2),
            (2, 3),
            id="parted in two and a word changed: both parts",
        ),
        pytest.param(
            ["", "7 & 2 & 8 \\\\"],
            ["7 & 2", "& 8 \\\\"],
            (1, 2),
            (1, 2),
            id="the blank line above went and the row was parted: both parts",
        ),
        pytest.param(
            ["", "roof 12 slab pump tank alpha", ""],
            ["roof 12 slab pump tank alpha", "", ""],
            (1, 3),
            (1, 2),
            id="the blank line above went: the line and the blank one below",
        ),
        pytest.param(
            ["roof", "", "", "delta"],
            ["roof frost", "", "", "delta"],
            (1, 2),
            (1, 2),
            id="a second word was put to a line of one",
        ),
        pytest.param(
            ["alpha valve", "frost & 3 & 1 \\\\"],
            ["% alpha valve"],
            (1, 2),
            (1, 1),
            id="one line commented out and the other deleted: the comment",
        ),
        pytest.param(["12 frost"], ["pump frost"], (1, 1), None, id="one word of two is left"),
        pytest.param(["beta slab duct loop roof"], ["roof"], (1, 1), None, id="one word of five is left"),
        pytest.param([""], [""], (1, 1), (1, 1), id="a blank line alone in its document"),
        pytest.param(
            ["\\begin{table}", "heat & 1 & 9 \\\\", "delta heat gamma", "frost 12 tank"],
            ["\\begin{table}", "heat & 1 &", "9 \\\\", "delta heat gamma", "", "frost 12 tank"],
            (2, 3),
            (2, 4),
            id="the first line is parted in two: both parts and the rest",
        ),
        pytest.param(
            ["12", "slab & 1 & 7 \\\\", "valve loop beta tank delta"],
            ["slab & 1 & 7 \\\\", "12", "valve loop beta tank delta"],
            (2, 3),
            None,
            id="the line above went in between the two",
        ),
        pytest.param(
            ["loop & 7 & 9 \\\\", "delta & 6 & 5 \\\\"],
            ["beta 3.5 pump 7 valve", "% loop & 7 & 9 \\\\", "duct & 6 & 5 \\\\"],
            (1, 2),
            (2, 3),
            id="one row commented out, the other under a new name: both",
        ),
        pytest.param(
            ["winter pump duct 7", "meter gamma 3.5", "heat winter"],
            ["winter pump duct 7", "meter gamma 3.5", "% heat winter"],
            (3, 3),
            (3, 3),
            id="commented out below a line that stayed: the comment",
        ),
        pytest.param(["}"], ["% 7 }"], (1, 1), (1, 1), id="commented out with nothing in its place: the comment"),
        pytest.param(
            ["\\begin{figure}"],
            ["", "% \\begin{figure}"],
            (1, 1),
            (2, 2),
            id="commented out beside a new blank line: the comment",
        ),
        pytest.param(
            ["beta heat 7 tank"],
            ["% beta heat 7 tank", "7"],
            (1, 1),
            None,
            id="commented out above a new line that keeps little of it",
        ),
        pytest.param(
            ["valve pump 3.5 beta", "beta"],
            ["roof beta loop gamma roof", "% % valve pump 3.5 beta"],
            (1, 2),
            None,
            id="commented out below a new line that keeps little of it",
        ),
        pytest.param(
            ["\\midrule", "\\makecell{Daegu \\\\ north} & 3.4 \\\\", "\\makecell{Seoul \\\\ north} & 9.0"],
            ["\\midrule", "\\makecell{Busan \\\\ north} & 1.5 \\\\", "\\makecell{Daegu \\\\ north} & 5.5"],
            (2, 2),
            (3, 3),
            id="a row of new values under a name on two lines, last in the table now: its name tells it",
        ),
        pytest.param(
            ["tank & 5 & 1 \\\\", "beta & 3 & 1 \\\\", "slab & 1 & 4 \\\\"],
            ["tank & 5 & 1 \\\\", "beta & 3 & 1 \\\\", "slab & 1 &", "4 \\\\"],
            (3, 3),
            (3, 4),
            id="a row parted in two: both parts",
        ),
        pytest.param(
            ["gamma & 1 & 8 \\\\", "tank & 3 & 3 \\\\", "delta 7"],
            ["tank & 3 & 3 \\\\", "gamma & 1 & 8 \\\\", "delta 7"],
            (2, 3),
            None,
            id="another row went in between a row and the line below it",
        ),
        pytest.param(["12 & 5 & 2 \\\\"], ["7 & 1 & 7 \\\\"], (1, 1), None, id="the one row, of other numbers alone"),
        pytest.param(
            ["3.5 & 6 & 5 \\\\", "gamma 7 3.5 meter", "3.5 & 8 & 5 \\\\", "% meter", "pump & 4 & 8 \\\\"],
            [
                "3.5 & 6 & 5 \\\\",
                "gamma 7 3.5",
                "meter",
                "pump & 4 & 8 \\\\",
                "3.5 & 8 & 5 \\\\",
                "% meter",
                "7 & 1 & 2 \\\\",
            ],
            (4, 5),
            None,
            id="the row went above its comment and a new one stands below that: not the new one",
        ),
        pytest.param(
            ["", "winter & 2 & 6 \\\\", "winter & 8 & 7 \\\\", "gamma loop 7"],
            ["winter & 2 3.5 6 \\\\", "% gamma loop 7", "winter & 8 & 7 \\\\"],
            (2, 4),
            None,
            id="the last of three lines went between the two rows",
        ),
        pytest.param(
            ["meter heat alpha", "tank", "heat & 7 & 8 \\\\", "heat pump meter", "\\begin{figure}"],
            ["heat & 7 & 8 frost", "heat pump meter", "meter heat alpha", "tank", "7"],
            (1, 3),
            None,
            id="the last of three lines went above, with a line of the others between",
        ),
        pytest.param(
            ["valve", "pump tank heat valve valve 7"],
            ["gamma delta pump", "valve"],
            (1, 2),
            (2, 2),
            id="one of two lines is left",
        ),
        pytest.param(
            ["roof & 8 & 4 \\\\", "\\item"],
            ["valve roof & 8 & 4 \\\\ \\item"],
            (2, 2),
            (1, 1),
            id="a command joined to the row above, which has a new word: that line",
        ),
        pytest.param(
            ["loop 7 winter frost slab frost meter", "gamma tank 3.5 3.5 delta pump"],
            ["loop 7 winter frost slab frost meter gamma tank 3.5 3.5 delta pump"],
            (2, 2),
            (1, 1),
            id="joined to the line above: that line",
        ),
        pytest.param(
            ["pump", "3.5 pump 7 winter"],
            ["% pump", "% pump", "3.5 pump pump winter"],
            (1, 2),
            (3, 3),
            id="the first of two lines commented out twice, the other changed: the other",
        ),
        pytest.param(
            ["% gamma alpha alpha delta tank 7", "slab & 3 & 2 \\\\"],
            ["% gamma alpha alpha", "delta tank 7", "slab & 3 & 2 \\\\"],
            (1, 1),
            (1, 2),
            id="a comment parted in two without the sign on the second part: both",
        ),
        pytest.param(
            ["% delta frost beta"], ["% 7", "% "], (1, 1), None, id="a comment of which only the sign is left"
        ),
    ],
)
def test_where_the_lines_are_after_a_small_edit(before, after, pinned, now):
    """The answer is all of the pinned text that is left and nothing of another place; None says that it is lost."""
    assert follow_by_diff(before, after, *pinned) == now
