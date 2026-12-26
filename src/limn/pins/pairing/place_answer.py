"""What a translation pair place says as JSON (spec §4, §5), and a lag row (spec §8): pure shaping, imported by the
pin record projection and the pair routes alike."""

from limn.pins.pairing.model import Edge, LagRow, NotPrinted, Piece, Place, PlaceFound, PlaceNone, Printed, Where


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


def _piece_wire(piece: Piece) -> dict[str, object]:
    """One piece of a mark as every mark is sent (limn.pins.location.mark_boxes.mark_wire): {"page", "frac": [x, y, w,
    h]}."""
    return {"page": piece.page, "frac": [piece.x, piece.y, piece.w, piece.h]}


def side_wire(where: Where) -> dict[str, object]:
    """One side of a pair place (spec §4 from, to): ranges, then - only when present - more, after and before, then
    where its first lines print (page, y, pdf_build, boxes - [] for a side placed at a neighbouring line), or
    place_error when they do not."""
    place = where.place
    out: dict[str, object] = {"ranges": [{"file": span.file, "lo": span.lo, "hi": span.hi} for span in place.ranges]}
    if place.more:
        out["more"] = True
    if place.after is not None:
        out["after"] = _edge_wire(place.after)
    if place.before is not None:
        out["before"] = _edge_wire(place.before)
    match where.printed:
        case Printed(page=page, y=y, pdf_build=build, boxes=boxes):
            out.update(page=page, y=y, pdf_build=build, boxes=[_piece_wire(piece) for piece in boxes])
        case NotPrinted(error=error):
            out["place_error"] = error
    return out


def place_answer(outcome: PlaceFound | PlaceNone) -> dict[str, object]:
    """GET /api/pair-place's 200 body: the pair document's key, the link, then the arriving place's level and how,
    partial when a document was read only to the file limit, and the two sides (from, to); or, when no place can be
    given, level none and the reason."""
    match outcome:
        case PlaceNone(pair=pair, linked=linked, why=why):
            return {"pair": pair, "linked": linked, "level": "none", "reason": why}
        case PlaceFound(pair=pair, partial=partial, leaving=leaving, arriving=arriving):
            out: dict[str, object] = {
                "pair": pair,
                "linked": True,
                "level": arriving.place.level,
                "how": arriving.place.how,
            }
            if partial:
                out["partial"] = True
            out["from"] = side_wire(leaving)
            out["to"] = side_wire(arriving)
            return out


def _lag_side_wire(place: Place) -> dict[str, object]:
    """One side of a lag row: ranges ([] for an empty side), then - only when present - more (there were more than the
    ranges shown), after and before: the shape a pair place's line part has."""
    out: dict[str, object] = {"ranges": [{"file": span.file, "lo": span.lo, "hi": span.hi} for span in place.ranges]}
    if place.more:
        out["more"] = True
    if place.after is not None:
        out["after"] = _edge_wire(place.after)
    if place.before is not None:
        out["before"] = _edge_wire(place.before)
    return out


def lag_row_wire(row: LagRow) -> dict[str, object]:
    """One row of a pair's lag list (GET /api/pair lag): why, level, the source side - with head, the first characters
    of its first block, when it has a block - the translation side, and since: the translation side's base commit by
    the short name git gives it and its time, null for the working tree."""
    source = _lag_side_wire(row.source)
    if row.head is not None:
        source["head"] = row.head
    since = None if row.since is None else {"commit": row.since.short, "at": row.since.at}
    return {
        "why": row.why,
        "level": row.level,
        "source": source,
        "translation": _lag_side_wire(row.translation),
        "since": since,
    }
