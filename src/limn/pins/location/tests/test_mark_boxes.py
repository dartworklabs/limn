"""without_mirror: the boxes a mark is drawn from, where a line's box is recorded at its right edge.

Run: uv run pytest -q src/limn/pins/location/tests/test_mark_boxes.py
"""

import pytest

from limn.pins.location.mark_boxes import without_mirror

FROM_RIGHT = [(110.0, 300.0, 200.0)]  # a line 200 points wide that ends 300 from the left


@pytest.mark.parametrize(
    ("row", "cut"),
    [
        ((1, 250.0, 100.0, 250.0, 10.0), (1, 250.0, 100.0, 50.0, 10.0)),
        ((1, 299.995, 100.0, 200.005, 10.0), (1, 299.995, 100.0, 200.005, 10.0)),
        ((1, 300.0, 100.0, 200.0, 10.0), (1, 300.0, 100.0, 200.0, 10.0)),
        ((1, 250.0, 130.0, 250.0, 10.0), (1, 250.0, 130.0, 250.0, 10.0)),
    ],
    ids=["from a word of the line", "beside the line, by a rounding", "beside the line", "another row"],
)
def test_a_box_is_cut_at_the_right_edge_of_a_line_that_is_recorded_there(row, cut):
    """The box the forward search answers runs as far beyond the edge as the line is wide. One as wide that starts at the
    edge is the text beside that line, and stays whole."""
    assert without_mirror(row, FROM_RIGHT) == pytest.approx(cut)
