"""Where math is open on a source line: what a delimiter is, and what only looks like one."""

import pytest

from limn.pins.location.tex_math import math_spans


@pytest.mark.parametrize(
    ("line", "closer", "left", "holds"),
    [
        (r"\verb|$| x", "", "", False),
        (r"\verb*|$| x", "", "", False),
        (r"\verb$a$ x", "", "", False),
        (r"\verb|a|$x", "", "$", True),
        (r"\verb*|a|$x", "", "$", True),
        (r"\verb|$ unclosed", "", "", False),
        (r"\verbatiminput $x", "", "$", True),
        (r"\verbx $x", "", "$", True),
        (r"a % $x", "", "", False),
        (r"a \% $x", "", "$", True),
        (r"a \\% $x", "", "", False),
        (r"\$ x", "", "", False),
        ("$x$$y$", "", "", True),
        ("$x$$$y", "", "$$", True),
        (r"\[ \text{$x$}", "", r"\]", True),
        (r"x \] y", r"\]", "", True),
        (r"x \) y", r"\]", r"\]", True),
        ("% note", "$", "$", False),
        ("", "$", "", False),
    ],
)
def test_math_is_opened_and_closed_by_delimiters_alone(line, closer, left, holds):
    """A $ in a \\verb, behind an escape or in a comment opens nothing, whatever character delimits the \\verb; a
    delimiter of other math closes none; a comment line keeps the math open and a blank line ends it."""
    assert math_spans(line, closer) == (left, holds)
