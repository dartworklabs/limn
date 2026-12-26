"""The values that the parts of a pick answer with and that its HTTP answer writes."""

from typing import Any, TypeAlias

# One rung of the range ladder: level, lo, hi, label, n, snippet, and env/merged when present (compute_levels()).
Level: TypeAlias = dict[str, Any]
# One piece of a pin's mark: the page (1-based) and that piece's box as fractions of the page, (x, y, w, h) from its
# top left - what limn.pins.location.source.boxes_for_range answers and mark_wire puts on the wire.
MarkPiece: TypeAlias = tuple[int, tuple[float, float, float, float]]
WEAK_SCORE = 0.3  # below this a weighed selection's best range is flagged as a weak match
