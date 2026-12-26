"""The element map a figure repository writes next to its PDF (limn-figure-map/1), parsed into values.

A figure document is a PDF - one figure per page - plus this map: per page, a tree of elements, each with its box on
the page (frac) and the lines of the code that drew it (src). The map takes the place SyncTeX has for a LaTeX
manuscript (docs/handbook/domain.md §여러 문서). Limn never runs the code that wrote it. The map is input: it is
parsed here once (coding rule R3) into frozen values, or into a MapRejected naming the first rule it breaks. The
format grows additively, so unknown keys are ignored; a repeated key is refused, since which value a reader keeps
would be a guess.

Pure: no file, subprocess or HTTP. The caller reads the bytes; a map's validity is a function of those bytes alone.
src.file and impl.file are judged by their shape only (canonical relative paths). Where src.file leads - inside the
document's folder or not, readable or not - is decided by its reader when the pick opens it (read_source in
limn.pins.location.figure), so a script that links out costs only its own elements. impl.file is data: a pin
stores it and pins.md prints it, and nothing opens it, so its shape is all that is ever checked. The top-level pdf is
placed by the import (limn.builds.artifacts.figure_pdf).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, TypeAlias

from limn.platform.values import is_finite_num, is_int

MAP_FORMAT = "limn-figure-map/1"

# The largest map read. A figure repository of about fifty figures and fourteen thousand elements writes about 4 MB,
# so this leaves room for one that keeps every element of its candidates. The watch reads and hashes the map on every
# tick (a few ms at this size) and parses it only when it changes; limn.builds.artifacts.BuildMapCache bounds what
# the parses held by a run add up to.
MAP_MAX_BYTES = 16 * 1024 * 1024
MAP_MAX_ELEMENTS = 5000  # per page
MAP_MAX_TEXT = 200  # characters of a figure, title, element id, part or label: pins store them
MAP_MAX_PATH = 1024  # characters of pdf, src.file and impl.file: a pin stores impl.file
MAP_MAX_LINE = 1_000_000  # the highest lo or hi of src and impl: a pin stores impl's lines
MAP_MAX_DEPTH = 64  # ids from a page's root down to an element, both counted: a pin stores them as its path
Frac: TypeAlias = tuple[float, float, float, float]  # x, y, w, h; top-left origin; page fractions

FRAC_EPS = 1e-6  # how far past a page edge a producer's float rounding may put x, y, x + w or y + h
# The width or height given to a box that has none: an axis, a grid line or a threshold is a line without an extent to the
# program that drew it, and has a stroke on the page. About a pixel on a phone, and far below PICK_MIN_SIDE.
LINE_THICKNESS = 0.001
FULL_PAGE: Frac = (0.0, 0.0, 1.0, 1.0)  # the root element's box: the whole page
DETAIL_TEXT_MAX = 80  # how much of the map's own text a rejection's detail quotes
_HEX = frozenset("0123456789abcdef")

# path_outside: a src.file or impl.file that is not a canonical relative POSIX path (is_canonical_path) - its shape,
# never where a well-formed path leads. The name stays because the value list of a rejection's reason only grows.
MapRejectReason: TypeAlias = Literal[
    "too_large",
    "not_json",
    "bad_format",
    "bad_shape",
    "bad_page",
    "bad_frac",
    "duplicate_id",
    "bad_parent",
    "no_root",
    "too_many_elements",
    "path_outside",
]


@dataclass(frozen=True)
class MapRejected:
    """Why a map is not used: the first rule it breaks (reason) and where in the map (detail - English, for logs;
    never shown as a contract value)."""

    reason: MapRejectReason
    detail: str


@dataclass(frozen=True)
class SourceRef:
    """Lines lo..hi (1-based, lo <= hi) of file, a path relative to the figure document's folder (Doc.src) with POSIX
    separators."""

    file: str
    lo: int
    hi: int


@dataclass(frozen=True)
class MapElement:
    """One element of a figure page: its id (unique in the map, stable across renders), its parent's id (None only for
    the page root), its box on the page, the code lines that called it (src - None for a vector graphic drawn without
    code, ADR-0011 D7), the lines of the shared component that implements it (impl), and the names a person sees
    (part, label)."""

    id: str
    parent: str | None
    frac: Frac
    src: SourceRef | None
    impl: SourceRef | None
    part: str | None
    label: str | None


@dataclass(frozen=True)
class MapPage:
    """One page of the figure PDF: its 1-based number, the figure's id (the root element's id), an optional title, its
    elements with the root first and the rest in map order, and whether the page takes a verdict (False only when the
    map says "verdict": false - a list, a question or a removed-figure page). The id index is built once, at
    construction."""

    page: int
    figure: str
    title: str | None
    elements: tuple[MapElement, ...]
    takes_verdict: bool = True
    _by_id: dict[str, MapElement] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        """Index the elements by id; when an id repeats (parse_map never lets one), the first in order wins."""
        index: dict[str, MapElement] = {}
        for el in self.elements:
            index.setdefault(el.id, el)
        object.__setattr__(self, "_by_id", index)

    def root(self) -> MapElement:
        """The page's root element, the first element (parse_map puts it there). Precondition: the page has one."""
        return self.elements[0]

    def by_id(self, el_id: str) -> MapElement | None:
        """The element of this page whose id is el_id, or None."""
        return self._by_id.get(el_id)

    def ancestors(self, el: MapElement) -> tuple[MapElement, ...]:
        """el's parent, its parent, and so on up to the root: nearest first, root last; () for the root. The walk stops
        at a parent that is not on this page or already seen, so it ends even for a page built by hand."""
        out: list[MapElement] = []
        seen = {el.id}
        parent = el.parent
        while parent is not None and parent not in seen:
            node = self._by_id.get(parent)
            if node is None:
                break
            out.append(node)
            seen.add(parent)
            parent = node.parent
        return tuple(out)


@dataclass(frozen=True)
class FigureMap:
    """A parsed map: the PDF it describes (relative to the map file's folder), that PDF's SHA-256 (64 lowercase hex
    digits), and its pages in map order. Page numbers and element ids are indexed once, at construction."""

    pdf: str
    pdf_sha256: str
    pages: tuple[MapPage, ...]
    _by_page: dict[int, MapPage] = field(init=False, repr=False, compare=False)
    _by_id: dict[str, tuple[MapPage, MapElement]] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        """Index the pages by number and the elements by id; the first in map order wins a repeat."""
        by_page: dict[int, MapPage] = {}
        by_id: dict[str, tuple[MapPage, MapElement]] = {}
        for p in self.pages:
            by_page.setdefault(p.page, p)
            for el in p.elements:
                by_id.setdefault(el.id, (p, el))
        object.__setattr__(self, "_by_page", by_page)
        object.__setattr__(self, "_by_id", by_id)

    def page(self, n: int) -> MapPage | None:
        """The page numbered n (1-based), or None when the map has none."""
        return self._by_page.get(n)

    def find(self, el_id: str) -> tuple[MapPage, MapElement] | None:
        """The page and the element whose id is el_id, or None."""
        return self._by_id.get(el_id)


def parse_map(raw: bytes) -> FigureMap | MapRejected:
    """The map raw holds, or the first rule it breaks, in this order: the size (at most MAP_MAX_BYTES, checked before
    decoding: too_large); UTF-8 JSON with no repeated key and no nesting deeper than the decoder's stack (not_json); a
    top-level object (bad_shape); format (bad_format); pdf a non-empty string of at most MAP_MAX_PATH characters and
    pdf_sha256 64 lowercase hex digits (bad_shape); pages a list; then each page in map order (_page). What a pin
    stores is bounded, so every element of an accepted map can be pinned: the names - figure, title, element id,
    part, label - are at most MAP_MAX_TEXT characters (bad_shape), src and impl paths at most MAP_MAX_PATH characters
    and canonical, their lines at most MAP_MAX_LINE (_source), and an element at most MAP_MAX_DEPTH ids from its
    root (_tree_rejection). pdf is relative to the map's folder and may climb out of it with '..': where it lands is
    the import's check (limn.builds.artifacts.figure_pdf), not the parser's; likewise a canonical src.file or impl.file
    is kept whatever it would lead to (a link out of the folder, a dot-named folder, a file that does not exist):
    src.file's reader decides when it opens the script, and impl.file is never opened. The verdict depends on raw alone.
    Unknown keys are ignored everywhere. Never raises."""
    if len(raw) > MAP_MAX_BYTES:
        return MapRejected("too_large", "%d bytes > %d" % (len(raw), MAP_MAX_BYTES))
    try:
        top = json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
    except (ValueError, RecursionError) as e:
        return MapRejected("not_json", str(e)[:200])
    if not isinstance(top, dict):
        return MapRejected("bad_shape", "the map is not a JSON object")
    if top.get("format") != MAP_FORMAT:
        return MapRejected("bad_format", "format is %s, not %r" % (_short(top.get("format")), MAP_FORMAT))
    pdf = _text(top.get("pdf"))
    if not pdf or len(pdf) > MAP_MAX_PATH:
        return MapRejected("bad_shape", "pdf must be a non-empty string of at most %d characters" % MAP_MAX_PATH)
    sha = top.get("pdf_sha256")
    if not (isinstance(sha, str) and len(sha) == 64 and set(sha) <= _HEX):
        return MapRejected("bad_shape", "pdf_sha256 must be 64 lowercase hex digits")
    raw_pages = top.get("pages")
    if not isinstance(raw_pages, list):
        return MapRejected("bad_shape", "pages must be a list")
    pages: list[MapPage] = []
    numbers: set[int] = set()
    ids: set[str] = set()
    for i, p in enumerate(raw_pages):
        page = _page(p, "pages[%d]" % i, numbers, ids)
        if isinstance(page, MapRejected):
            return page
        pages.append(page)
    return FigureMap(pdf, sha, tuple(pages))


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """json's object hook: a JSON object as a dict. A repeated key raises ValueError, which parse_map answers
    not_json - which of two values a reader keeps is ambiguous."""
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("repeated key %r" % key[:DETAIL_TEXT_MAX])
        out[key] = value
    return out


def _short(v: object) -> str:
    """A map value for a rejection's detail: a string, number, boolean or null cut to DETAIL_TEXT_MAX characters;
    otherwise only its JSON type (a huge or deep value is never rendered)."""
    if v is None or isinstance(v, (str, int, float, bool)):
        return repr(v)[:DETAIL_TEXT_MAX]
    return type(v).__name__


def _text(v: object) -> str | None:
    """v when it is a string UTF-8 can encode, else None. json.loads lets an escaped lone surrogate through, and such
    a string could never be written to pins.md."""
    if not isinstance(v, str):
        return None
    try:
        v.encode("utf-8")
    except UnicodeEncodeError:
        return None
    return v


def _name(v: object) -> str | None:
    """v when it is a non-empty string UTF-8 can encode (_text) of at most MAP_MAX_TEXT characters - a figure id or
    an element id, which pins store - else None."""
    text = _text(v)
    return text if text and len(text) <= MAP_MAX_TEXT else None


def _opt_text(v: object, where: str) -> str | None | MapRejected:
    """An optional name a person sees (title, part, label): None when absent or null, the string when it is one
    (_text) of at most MAP_MAX_TEXT characters, else bad_shape."""
    if v is None:
        return None
    text = _text(v)
    if text is None or len(text) > MAP_MAX_TEXT:
        return MapRejected(
            "bad_shape", "%s must be a string of at most %d characters, or absent" % (where, MAP_MAX_TEXT)
        )
    return text


def _int(v: object) -> int | None:
    """v when it is a JSON integer (not a boolean), else None."""
    return v if is_int(v) else None


def _page(v: object, where: str, numbers: set[int], ids: set[str]) -> MapPage | MapRejected:
    """One page, or the first rule it breaks: an object (bad_shape); page a JSON integer >= 1 no earlier page used
    (bad_page); figure a non-empty string and title absent or a string (bad_shape); elements a list (bad_shape) of at
    most MAP_MAX_ELEMENTS, counted before any is read (too_many_elements); each element (_element, ids unique across
    the map); exactly one root (_rooted: no_root); every parent on this page, no cycle and no element deeper than
    MAP_MAX_DEPTH (_tree_rejection: bad_parent). figure and title are at most MAP_MAX_TEXT characters. An optional
    verdict key is a hint for the viewer, never a rejection: JSON false says the page takes no verdict, and any other
    value is as if it were absent (limn-figure-map/1 ignores what it does not know). numbers and ids collect what this
    page uses, for the pages after it."""
    if not isinstance(v, dict):
        return MapRejected("bad_shape", "%s is not an object" % where)
    number = _int(v.get("page"))
    if number is None or number < 1 or number in numbers:
        return MapRejected(
            "bad_page", "%s.page must be an unused integer >= 1, not %s" % (where, _short(v.get("page")))
        )
    numbers.add(number)
    figure = _name(v.get("figure"))
    if figure is None:
        return MapRejected(
            "bad_shape", "%s.figure must be a non-empty string of at most %d characters" % (where, MAP_MAX_TEXT)
        )
    title = _opt_text(v.get("title"), where + ".title")
    if isinstance(title, MapRejected):
        return title
    raw_elements = v.get("elements")
    if not isinstance(raw_elements, list):
        return MapRejected("bad_shape", "%s.elements must be a list" % where)
    if len(raw_elements) > MAP_MAX_ELEMENTS:
        return MapRejected(
            "too_many_elements", "%s has %d elements > %d" % (where, len(raw_elements), MAP_MAX_ELEMENTS)
        )
    elements: list[MapElement] = []
    for j, e in enumerate(raw_elements):
        el = _element(e, "%s.elements[%d]" % (where, j), ids)
        if isinstance(el, MapRejected):
            return _naming(el, e)
        elements.append(el)
    ordered = _rooted(elements, figure, where)
    if isinstance(ordered, MapRejected):
        return ordered
    broken = _tree_rejection(ordered, where)
    if broken is not None:
        return broken
    return MapPage(number, figure, title, ordered, v.get("verdict") is not False)


def _naming(rejected: MapRejected, element: object) -> MapRejected:
    """rejected with the id of the element that broke the rule after its detail, when that element has a usable one: a
    map is generated, so its author knows the id and not the index."""
    el_id = _name(element.get("id")) if isinstance(element, dict) else None
    if el_id is None:
        return rejected
    return MapRejected(rejected.reason, "%s (element %r)" % (rejected.detail, el_id[:DETAIL_TEXT_MAX]))


def _element(v: object, where: str, ids: set[str]) -> MapElement | MapRejected:
    """One element, or the first rule it breaks: an object (bad_shape); id a non-empty string of at most MAP_MAX_TEXT
    characters (bad_shape) not used earlier in the map (duplicate_id); parent absent, null or a non-empty string
    (bad_shape); frac (_frac: bad_frac); src and impl (_source: bad_shape, path_outside for a path that is not
    canonical); part and label absent or strings of at most MAP_MAX_TEXT characters (bad_shape). The id is added to
    ids."""
    if not isinstance(v, dict):
        return MapRejected("bad_shape", "%s is not an object" % where)
    el_id = _name(v.get("id"))
    if el_id is None:
        return MapRejected(
            "bad_shape", "%s.id must be a non-empty string of at most %d characters" % (where, MAP_MAX_TEXT)
        )
    if el_id in ids:
        return MapRejected("duplicate_id", "%s.id is used earlier in the map" % where)
    ids.add(el_id)
    parent: str | None = None
    if v.get("parent") is not None:
        parent = _text(v.get("parent"))
        if not parent:
            return MapRejected("bad_shape", "%s.parent must be a non-empty string or absent" % where)
    frac = _frac(v.get("frac"), where + ".frac")
    if isinstance(frac, MapRejected):
        return frac
    src = _source(v.get("src"), where + ".src")
    if isinstance(src, MapRejected):
        return src
    impl = _source(v.get("impl"), where + ".impl")
    if isinstance(impl, MapRejected):
        return impl
    part = _opt_text(v.get("part"), where + ".part")
    if isinstance(part, MapRejected):
        return part
    label = _opt_text(v.get("label"), where + ".label")
    if isinstance(label, MapRejected):
        return label
    return MapElement(el_id, parent, frac, src, impl, part, label)


def _frac(v: object, where: str) -> Frac | MapRejected:
    """[x, y, w, h] as page fractions with the origin at the top left, or bad_frac: four finite JSON numbers
    (limn.platform.values.is_finite_num) of a box with an area whose four edges lie on the page, each at most FRAC_EPS
    past it. A left or top edge past it is put on it, the opposite edge staying where it is: what a pin stores starts
    at 0 (limn.pins.editing.location.parse_frac). A box without a width or without a height, but not without both, is
    a straight line and gets LINE_THICKNESS there (_stroke)."""
    if not (isinstance(v, list) and len(v) == 4 and all(is_finite_num(n) for n in v)):
        return MapRejected("bad_frac", "%s must be four finite numbers" % where)
    x, y, w, h = float(v[0]), float(v[1]), float(v[2]), float(v[3])
    left, top = max(0.0, x), max(0.0, y)
    on_page = x >= -FRAC_EPS and y >= -FRAC_EPS and x + w <= 1 + FRAC_EPS and y + h <= 1 + FRAC_EPS
    if not on_page or w < 0 or h < 0 or w + h <= 0 or x + w < 0 or y + h < 0:
        return MapRejected("bad_frac", "%s = [%g, %g, %g, %g] is not a box on the page" % (where, x, y, w, h))
    left, width = _stroke(left, w if left == x else x + w - left)
    top, height = _stroke(top, h if top == y else y + h - top)
    return left, top, width, height


def _stroke(start: float, extent: float) -> tuple[float, float]:
    """One axis of a box, unchanged when it has an extent; else LINE_THICKNESS around start, moved onto the page where
    the line runs along its edge."""
    if extent > 0:
        return start, extent
    return min(max(0.0, start - LINE_THICKNESS / 2), 1.0 - LINE_THICKNESS), LINE_THICKNESS


def _source(v: object, where: str) -> SourceRef | None | MapRejected:
    """An optional {file, lo, hi}: None when absent or null (a vector graphic without code, ADR-0011 D7); bad_shape
    unless an object whose file is a non-empty string of at most MAP_MAX_PATH characters and lo, hi JSON integers with
    1 <= lo <= hi <= MAP_MAX_LINE; path_outside when file is not a canonical relative path (is_canonical_path). Only
    the shape is judged: where a canonical path leads is not asked (src.file's reader asks; impl.file is never
    opened)."""
    if v is None:
        return None
    if not isinstance(v, dict):
        return MapRejected("bad_shape", "%s must be an object {file, lo, hi}" % where)
    file = _text(v.get("file"))
    lo, hi = _int(v.get("lo")), _int(v.get("hi"))
    if not file or len(file) > MAP_MAX_PATH or lo is None or hi is None or not 1 <= lo <= hi <= MAP_MAX_LINE:
        return MapRejected(
            "bad_shape",
            "%s must be {file, lo, hi} with a file of at most %d characters and 1 <= lo <= hi <= %d"
            % (where, MAP_MAX_PATH, MAP_MAX_LINE),
        )
    if not is_canonical_path(file):
        return MapRejected(
            "path_outside", "%s.file %r is not a canonical relative path" % (where, file[:DETAIL_TEXT_MAX])
        )
    return SourceRef(file, lo, hi)


def _rooted(elements: list[MapElement], figure: str, where: str) -> tuple[MapElement, ...] | MapRejected:
    """The elements with the page root first and the rest in map order, or no_root unless exactly one element has no
    parent, its id is the page's figure and its frac is the whole page (FULL_PAGE)."""
    roots = [el for el in elements if el.parent is None]
    if len(roots) != 1 or roots[0].id != figure or roots[0].frac != FULL_PAGE:
        return MapRejected(
            "no_root",
            "%s needs exactly one element without parent, with id %r and frac [0, 0, 1, 1]"
            % (where, figure[:DETAIL_TEXT_MAX]),
        )
    root = roots[0]
    return (root,) + tuple(el for el in elements if el is not root)


def is_canonical_path(path: str) -> bool:
    """Whether path is a canonical relative POSIX path, the only form a pin stores: no leading or trailing '/', no
    empty, '.' or '..' part, and no backslash or NUL. Where it leads is not asked here: src.file's reader asks
    (read_source in limn.pins.location.figure), and impl.file is never opened. The rule a map's src.file and
    impl.file are parsed by, and a request's el.impl.file (limn.pins.editing.location.parse_el) is held to."""
    return "\\" not in path and "\x00" not in path and all(part not in ("", ".", "..") for part in path.split("/"))


def _tree_rejection(elements: tuple[MapElement, ...], where: str) -> MapRejected | None:
    """bad_parent when a parent names no element of this page, when following the parents from an element never
    reaches the root (a cycle), or when an element lies more than MAP_MAX_DEPTH ids from the root, both counted (a pin
    stores that chain of ids); None for a tree. elements has the root first. The walk is iterative and remembers each
    element's depth once it is known, so a chain of MAP_MAX_ELEMENTS elements costs one pass, in any order."""
    by_id = {el.id: el for el in elements}
    for el in elements:
        if el.parent is not None and el.parent not in by_id:
            return MapRejected(
                "bad_parent",
                "%s: parent %r of %r is not on this page"
                % (where, el.parent[:DETAIL_TEXT_MAX], el.id[:DETAIL_TEXT_MAX]),
            )
    depth = {elements[0].id: 1}
    for el in elements:
        walk: list[str] = []
        on_walk: set[str] = set()
        cur = el
        while cur.id not in depth:
            if cur.id in on_walk or cur.parent is None:
                return MapRejected("bad_parent", "%s: %r is on a parent cycle" % (where, cur.id[:DETAIL_TEXT_MAX]))
            walk.append(cur.id)
            on_walk.add(cur.id)
            cur = by_id[cur.parent]
        d = depth[cur.id]
        for el_id in reversed(walk):
            d += 1
            if d > MAP_MAX_DEPTH:
                return MapRejected(
                    "bad_parent",
                    "%s: %r is more than %d ids from the root" % (where, el_id[:DETAIL_TEXT_MAX], MAP_MAX_DEPTH),
                )
            depth[el_id] = d
    return None


# ---------------------------------------------------------------- Picking an element and following it (P1b)
#
# docs/handbook/domain.md §그림 문서의 요소 pick and §그림 핀의 요소 위치 — 읽을 때 계산한다 describe these rules.

# D6 (ADR-0011), measured with modelled drags on a figure tool's real map: docs/handbook/domain.md §그림 문서의 요소 pick.
COVER_MIN = 0.4  # an element holding at least this share of the drag is a candidate (step 1)
FILL_MIN = 0.5  # an element the drag covers at least this share of joins the common-ancestor step (step 2)
PICK_MIN_SIDE = 0.012  # selection-only minimum axis length, in page fractions; actual geometry remains unchanged
RIVAL_GAP = 0.1  # a candidate that is not kin to the winner and covers the drag within this much of it is a rival
RIVAL_FILL = 0.9  # so is an element not kin to the winner that the drag covers at least this share of
LADDER_MAX = 8  # element rungs below the root: "el", "el2", ..., "el8"; the root rung is "fig"
FOLLOW_EPS = 1e-4  # a box component moved by no more than this is where it was
KIND_PART_MAX = 77  # "el:" + part stays within a pin kind's 80 characters
# Where a pinned element is on a later build's map: where it was, somewhere else, or gone.
ElSync: TypeAlias = Literal["ok", "moved", "lost"]


@dataclass(frozen=True)
class ElementPick:
    """What a drag on a figure page chose (pick_element): the element; its range ladder - the element, then its
    ancestors nearest first, at most LADDER_MAX element rungs, then the page root (just the root when the root was
    chosen); the element's cover of the drag, 0..1 (score, |E∩D| / |D|); how much of the element the drag covers, 0..1
    (fill, |E∩D| / |E|); and whether another candidate rivals it (rival, see pick_element)."""

    chosen: MapElement
    ladder: tuple[MapElement, ...]
    score: float
    fill: float
    rival: bool


def _area(box: Frac) -> float:
    """The area of a page box in page fractions."""
    return box[2] * box[3]


def _overlap(a: Frac, b: Frac) -> float:
    """The area two page boxes share; 0.0 when they only touch or are apart."""
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


def _cover(box: Frac, drag: Frac) -> float:
    """How much of the drag lies in box, |box ∩ drag| / |drag|. A drag without area is the point at its centre: 1.0
    when box holds that point (edges included), else 0.0."""
    if _area(drag) <= 0:
        x, y = drag[0] + drag[2] / 2, drag[1] + drag[3] / 2
        return 1.0 if box[0] <= x <= box[0] + box[2] and box[1] <= y <= box[1] + box[3] else 0.0
    return min(1.0, _overlap(box, drag) / _area(drag))


def _fill(box: Frac, drag: Frac) -> float:
    """How much of box the drag covers, |box ∩ drag| / |box|; 0.0 for a box without area (parse_map refuses one)."""
    return min(1.0, _overlap(box, drag) / _area(box)) if _area(box) > 0 else 0.0


def _selection_box(box: Frac) -> Frac:
    """Expand only small axes around their centre to PICK_MIN_SIDE and clip to the page.

    This transient hit box admits padded drags around thin marks; the element's stored box and score use its
    original geometry. Input is a parsed positive-area page box, so clipping retains positive width and height.
    """
    x, y, w, h = box
    pad_x, pad_y = max(0.0, PICK_MIN_SIDE - w) / 2, max(0.0, PICK_MIN_SIDE - h) / 2
    left, top = max(0.0, x - pad_x), max(0.0, y - pad_y)
    right, bottom = min(1.0, x + w + pad_x), min(1.0, y + h + pad_y)
    return (left, top, right - left, bottom - top)


def _common_ancestor(page: MapPage, els: Sequence[MapElement]) -> MapElement:
    """The deepest element of page that is each of els or an ancestor of it (an element counts as its own ancestor).
    els is not empty and holds no root (pick_element passes page elements other than the root).

    The next() below never runs dry for a page parse_map accepted: _rooted gives a page exactly one element without a
    parent and puts it first, and _tree_rejection (bad_parent) refuses a parent that is no element of the page, a
    cycle and a chain that never reaches that root - so the walk up from any non-root element ends at the root, the
    root is in every chain, and it is in the intersection at the latest. The pick tests cover the case where the root
    is the only shared ancestor, on a map made by parse_map."""
    chains = [(e, *page.ancestors(e)) for e in els]
    shared = set.intersection(*({a.id for a in chain} for chain in chains))
    return next(a for a in chains[0] if a.id in shared)


def _ladder(page: MapPage, chosen: MapElement) -> tuple[MapElement, ...]:
    """chosen, its ancestors nearest first - at most LADDER_MAX element rungs in all - then the page root; (root,)
    when chosen is the root."""
    root = page.root()
    if chosen.id == root.id:
        return (root,)
    rungs = [chosen, *(a for a in page.ancestors(chosen) if a.id != root.id)]
    return (*rungs[:LADDER_MAX], root)


def pick_element(page: MapPage, drag: Frac) -> ElementPick:
    """The element a drag on this page points at; total - every drag gets an answer.

    Only the page's non-root elements compete in steps 1 and 2 (the root spans the page, so it always covers the
    drag and would hide both steps):
    1. candidates cover at least COVER_MIN of the drag. If no actual candidate is also filled to FILL_MIN and the
       drag has area, add elements filled to FILL_MIN whose selection-only box covers COVER_MIN. Eligible descendants
       displace their ancestors; unrelated candidates go by smaller actual area, then earlier map order;
    2. else the nearest common ancestor of the elements the drag fills to at least FILL_MIN (_fill) - a drag across
       siblings (a drag without area fills nothing);
    3. else the root, the whole figure.
    score is the chosen element's cover and fill is how much of it the drag covers. rival is whether the choice has a
    competitor: an element that is neither the winner's ancestor nor its descendant and either (a) is a candidate - one
    of the elements step 1 weighed, a padded one counted by its selection-only box - covering the drag within RIVAL_GAP
    of the winner's score (two overlapping siblings that each hold most of a drag, one of which wins silently), or (b) is
    covered by the drag to at least RIVAL_FILL, however little of the drag it is (a label inside a drag drawn round it
    and the box beside it that won)."""
    root = page.root()
    others = [e for e in page.elements if e.id != root.id]
    order = {e.id: i for i, e in enumerate(page.elements)}
    covering = [e for e in others if _cover(e.frac, drag) >= COVER_MIN]
    if _area(drag) > 0 and not any(_fill(e.frac, drag) >= FILL_MIN for e in covering):
        original_ids = {e.id for e in covering}
        covering.extend(
            e
            for e in others
            if e.id not in original_ids
            and _fill(e.frac, drag) >= FILL_MIN
            and _cover(_selection_box(e.frac), drag) >= COVER_MIN
        )
    if covering:
        ancestors = {a.id for e in covering for a in page.ancestors(e)}
        chosen = min((e for e in covering if e.id not in ancestors), key=lambda e: (_area(e.frac), order[e.id]))
    else:
        filled = [e for e in others if _fill(e.frac, drag) >= FILL_MIN]
        chosen = _common_ancestor(page, filled) if filled else root
    score = _cover(chosen.frac, drag)
    return ElementPick(
        chosen, _ladder(page, chosen), score, _fill(chosen.frac, drag), _has_rival(page, chosen, covering, drag, score)
    )


def _has_rival(page: MapPage, chosen: MapElement, covering: Sequence[MapElement], drag: Frac, score: float) -> bool:
    """Whether another element competes with chosen for drag (pick_element describes the two kinds). The cheap box tests
    come first; kinship is asked only of an element that passes one."""
    kin = {a.id for a in page.ancestors(chosen)} | {chosen.id}
    candidates = {e.id for e in covering}
    for e in page.elements[1:]:
        if e.id in kin:
            continue
        near = e.id in candidates and _cover(_selection_box(e.frac), drag) >= score - RIVAL_GAP
        if (near or _fill(e.frac, drag) >= RIVAL_FILL) and chosen.id not in {a.id for a in page.ancestors(e)}:
            return True
    return False


def ladder_scopes(ladder: tuple[MapElement, ...]) -> tuple[str, ...]:
    """The range-ladder level names of a pick_element ladder, rung for rung: "el", "el2", ... for the element rungs,
    nearest first, and "fig" for the last rung, the page root. ValueError for an empty ladder or one with more than
    LADDER_MAX element rungs, which pick_element never makes."""
    n = len(ladder) - 1
    if n < 0 or n > LADDER_MAX:
        raise ValueError("a ladder is the root and at most %d element rungs" % LADDER_MAX)
    return tuple("el" if i == 0 else "el%d" % (i + 1) for i in range(n)) + ("fig",)


def element_kind(el: MapElement, root: bool) -> str:
    """The pin kind of a rung: "figure" for the page root; else "el:<part>" with the part cut to KIND_PART_MAX
    characters (a pin's kind is at most 80), or "el:?" for an element without a part. parse_map keeps an absent part
    as None and an empty part string as "" (P1a); both are falsy, so both answer "el:?"."""
    if root:
        return "figure"
    return "el:" + (el.part[:KIND_PART_MAX] if el.part else "?")


FIGURE_BODY = "/@figure"  # appended to a page's figure id: the id of the element that is the figure itself on the page


@dataclass(frozen=True)
class FigureArrival:
    """Where the viewer arrives on a figure page (docs/handbook/viewer.md §그림 쪽 도착), as page fractions from the top:
    the top edge of the figure body, and the lowest bottom edge of the page's other elements ending at or above that
    edge (None when none does) - the room between holds the figure's own label line, which has no element."""

    top: float
    above: float | None


def figure_arrival(page: MapPage) -> FigureArrival | None:
    """The arrival on page: its figure body is the element whose id is the page's figure id followed by FIGURE_BODY
    (a producer's page head, notes and caption are its siblings); None for a page without one."""
    body = page.by_id(page.figure + FIGURE_BODY)
    if body is None:
        return None
    top = body.frac[1]
    ends = [e.frac[1] + e.frac[3] for e in page.elements if e is not body and e.frac[1] + e.frac[3] <= top]
    return FigureArrival(top, max(ends) if ends else None)


@dataclass(frozen=True)
class ElementFollow:
    """Where a pinned element is on a map (follow_element): its page and box, both None when it is lost, and sync."""

    page: int | None
    frac: Frac | None
    sync: ElSync


def follow_element(m: FigureMap, el_id: str, page_then: int, frac_then: Frac) -> ElementFollow:
    """Where element el_id, pinned on page page_then at box frac_then, is on map m: lost (None, None) when no page of m
    has it; ok when it is on the same page with every box component within FOLLOW_EPS; else moved, with its page and
    box on m."""
    found = m.find(el_id)
    if found is None:
        return ElementFollow(None, None, "lost")
    page, el = found
    same = page.page == page_then and all(abs(a - b) <= FOLLOW_EPS for a, b in zip(el.frac, frac_then, strict=True))
    return ElementFollow(page.page, el.frac, "ok" if same else "moved")


def map_source_files(m: FigureMap) -> tuple[str, ...]:
    """Every distinct file map m names as an element's src.file or impl.file - the drawing scripts and the shared
    components - in map order (pages, then elements, then src before impl), each once. The paths are as the map gives
    them, relative to the figure document's folder; nothing here asks where they lead. A figure document's changes view
    reads the Git history of these files (docs/handbook/api.md §변경 보기와 비교 PDF)."""
    seen: dict[str, None] = {}
    for page in m.pages:
        for el in page.elements:
            for ref in (el.src, el.impl):
                if ref is not None:
                    seen.setdefault(ref.file, None)
    return tuple(seen)
