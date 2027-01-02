"""The `el` field of a figure pin: which element of a figure's map the pin points at (docs/handbook/api.md §그림 문서의
pick·핀).

A figure pin records its element as {id, path, label?, part?, impl?: {file, lo, hi}, frac?}: id is the element's
map id, path the ids from the page root down to it, label and part its display names, impl the lines of its shared
implementation (file relative to the document's folder), frac its box [x, y, w, h] on the build the pin was placed
on. The record check (limn.pins.record) accepts a stored value by its shape alone (is_element_record); readers lift
it with element_of; the pick and the request parsers write PinElement.to_record(). Pure.
"""

from dataclasses import dataclass
from typing import TypeAlias

from limn.pins.model import is_frac, is_object, is_texts
from limn.platform.values import is_finite_num, is_int

# An element's box on its page: x, y, w, h in page fractions, origin top left (limn.builds.figure_map.Frac).
ElementFrac: TypeAlias = tuple[float, float, float, float]
EL_TEXT_MAX = 200
EL_PATH_MAX = 64
EL_FILE_MAX = 1024
EL_LINE_MAX = 1_000_000


@dataclass(frozen=True)
class ElementImpl:
    """Where an element's shared implementation is: a file relative to the document's folder, lines lo..hi."""

    file: str
    lo: int
    hi: int


@dataclass(frozen=True)
class PinElement:
    """A figure pin's element: its map id, the ids from the page root down to it, its label and part when the map
    names them, its shared implementation when the map records one, and its box on the build it was pinned on."""

    id: str
    path: tuple[str, ...]
    label: str | None = None
    part: str | None = None
    impl: ElementImpl | None = None
    frac: ElementFrac | None = None

    def to_record(self) -> dict[str, object]:
        """The shape stored in a record and answered by the API: id and path, then label, part, impl and frac only
        when set, in that order (lists for path and frac)."""
        out: dict[str, object] = {"id": self.id, "path": list(self.path)}
        if self.label is not None:
            out["label"] = self.label
        if self.part is not None:
            out["part"] = self.part
        if self.impl is not None:
            out["impl"] = {"file": self.impl.file, "lo": self.impl.lo, "hi": self.impl.hi}
        if self.frac is not None:
            out["frac"] = list(self.frac)
        return out


def is_element_record(v: object) -> bool:
    """Is v a stored `el` the store may trust: one element_of reads? A frac of numbers that are not finite is trusted as a
    shape."""
    return element_of(v) is not None


def element_of(v: object) -> PinElement | None:
    """The element a stored `el` names, or None when v is not of its shape: an object whose id is a non-empty string and
    whose path is a list of strings; label and part strings when present (null counts as absent); impl, when present,
    {file: string, lo: integer, hi: integer}; frac, when present, a list of four numbers. Keys it does not know pass.

    Total: a stored frac may hold a NaN, an Infinity or an integer too large for float() to hold - each a line the
    store still keeps. Such a frac is dropped here (the rest of the element is still lifted) instead of raising, so a
    reader that calls this on every open row (listing.projection.pins_payload, listing.markdown's pins.md facts, before
    any write) never turns one bad line into a failed GET/POST for every pin."""
    if not is_object(v):
        return None
    eid, path, label, part = v.get("id"), v.get("path"), v.get("label"), v.get("part")
    if not (isinstance(eid, str) and eid and is_texts(path)):
        return None
    if not ((label is None or isinstance(label, str)) and (part is None or isinstance(part, str))):
        return None
    impl = _impl_of(v["impl"]) if v.get("impl") is not None else None
    if impl is None and v.get("impl") is not None:
        return None
    frac = v.get("frac")
    if frac is None:
        return PinElement(eid, tuple(path), label, part, impl)
    if not is_frac(frac):
        return None
    x, y, w, h = frac
    finite = all(is_finite_num(n) for n in frac)
    return PinElement(eid, tuple(path), label, part, impl, (float(x), float(y), float(w), float(h)) if finite else None)


def _impl_of(v: object) -> ElementImpl | None:
    """The shared implementation a stored `impl` names, or None for another shape."""
    if not is_object(v):
        return None
    file, lo, hi = v.get("file"), v.get("lo"), v.get("hi")
    return ElementImpl(file, lo, hi) if isinstance(file, str) and is_int(lo) and is_int(hi) else None
