"""What a translation pair place says as JSON (spec §4, §5): pure shaping, imported by the pin record projection and
the pair routes alike."""

from limn.pins.pairing.model import Edge, Place


def _edge_wire(edge: Edge) -> dict[str, object]:
    """One line of one file as the wire names it: {"file", "line"}."""
    return {"file": edge.file, "line": edge.line}


def place_wire(place: Place) -> dict[str, object]:
    """The line facts of a place: ranges (each {"file", "lo", "hi"}, in reading order; [] for an empty side), level and
    how, then - only when present - more (true: there were more ranges than those given), after and before (the line an
    empty side stands after, or before at the head of the document). No page and no boxes."""
    out: dict[str, object] = {
        "ranges": [{"file": span.file, "lo": span.lo, "hi": span.hi} for span in place.ranges],
        "level": place.level,
        "how": place.how,
    }
    if place.more:
        out["more"] = True
    if place.after is not None:
        out["after"] = _edge_wire(place.after)
    if place.before is not None:
        out["before"] = _edge_wire(place.before)
    return out
