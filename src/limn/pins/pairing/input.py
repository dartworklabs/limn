"""The request values of the translation pair routes, parsed once at the edge."""

import math
import re
from collections.abc import Mapping, Sequence
from typing import Protocol

from limn.pins.pairing.model import BuildName, Count, LineRequest, LinkRequest, PageNo, PairPage, PointRequest
from limn.web.errors import InputRejected

PAGE_MAX = 200  # rows one GET /api/pair answers at most, and the default
POINT_KEYS = ("page", "x", "y")  # a point request of GET /api/pair-place; pdf_build may come with them
LINE_KEYS = ("file", "lo", "hi")  # a line request of GET /api/pair-place
BAD_PAIR_REQUEST = "점 요청(page·x·y, pdf_build)과 줄 요청(file·lo·hi) 가운데 한 가지만, 빠짐없이 보내세요."


class PlaceFacts(Protocol):
    """What parsing GET /api/pair-place reads of the document asked about (bound by limn.pins.pairing.http)."""

    def build_pages(self, build: str | None) -> Sequence[tuple[float, float]] | InputRejected | None:
        """The page sizes of build - the build on screen for None - or bad_pdf_build for a value that names no page
        directory, or None for a page directory that is gone."""
        ...

    def lines(self, q: Mapping[str, list[str]]) -> LineRequest | InputRejected:
        """The line request of q's file, lo and hi, checked as a snippet checks them: the file in the manuscript tree
        (bad_file, file_outside_manuscript, file_not_found), lo and hi integers (not_integer) within it
        (range_outside_file)."""
        ...


def _first(q: Mapping[str, Sequence[str]], key: str) -> str | None:
    """The first value of query parameter key, None when the query has none or it is empty."""
    values = q.get(key)
    return values[0] or None if values else None


def parse_pair_page(q: Mapping[str, Sequence[str]]) -> PairPage | InputRejected:
    """GET /api/pair's paging: offset a whole number from 0 in decimal digits (0 when absent; bad_offset otherwise),
    limit one from 1 to PAGE_MAX (PAGE_MAX when absent; bad_limit otherwise). Empty values are absent."""
    offset, limit = _first(q, "offset"), _first(q, "limit")
    if offset is not None and not re.fullmatch(r"[0-9]{1,9}", offset):
        return InputRejected("offset 은 0 이상의 정수여야 합니다.", "bad_offset")
    if limit is not None and not (re.fullmatch(r"[0-9]{1,3}", limit) and 1 <= int(limit) <= PAGE_MAX):
        return InputRejected("limit 은 1–%d 사이의 정수여야 합니다." % PAGE_MAX, "bad_limit")
    return PairPage(
        Count(int(offset) if offset is not None else 0), Count(int(limit) if limit is not None else PAGE_MAX)
    )


def parse_link_body(body: Mapping[str, object]) -> LinkRequest | InputRejected:
    """POST /api/pair-link's body: linked must be a JSON boolean (true or false); a string, a number, null or no value
    is bad_linked. The document is chosen by the common POST rule (doc in the query and the body)."""
    linked = body.get("linked")
    if type(linked) is not bool:
        return InputRejected("linked 는 true 나 false 여야 합니다.", "bad_linked")
    return LinkRequest(linked)


def parse_place(q: Mapping[str, list[str]], facts: PlaceFacts) -> PointRequest | LineRequest | InputRejected:
    """GET /api/pair-place's request (spec §4, §8): a point (page, x, y, and pdf_build or not) or a line range (file,
    lo, hi). A key of one shape with a key of the other, or a shape not given whole, is bad_pair_request; a key sent
    with no value counts as sent.

    A point is checked as a pick is, in its order: pdf_build names a page directory (bad_pdf_build), page is a whole
    number from 1 (bad_page) within that build's pages (page_out_of_range; not checked for a build that is gone - the
    answer says it is gone), x and y are finite numbers (bad_frac) within the page, 0..1 (frac_outside_page)."""
    point = [key for key in (*POINT_KEYS, "pdf_build") if key in q]
    line = [key for key in LINE_KEYS if key in q]
    if point and line:
        return InputRejected(BAD_PAIR_REQUEST, "bad_pair_request")
    if line:
        return facts.lines(q) if len(line) == len(LINE_KEYS) else InputRejected(BAD_PAIR_REQUEST, "bad_pair_request")
    if not all(key in q for key in POINT_KEYS):
        return InputRejected(BAD_PAIR_REQUEST, "bad_pair_request")
    build = _first(q, "pdf_build")
    pages = facts.build_pages(build)
    if isinstance(pages, InputRejected):
        return pages
    page = _first(q, "page") or ""
    if not re.fullmatch(r"[0-9]{1,6}", page) or int(page) < 1:
        return InputRejected("page 는 1 이상이어야 합니다.", "bad_page")
    if pages is not None and int(page) > len(pages):
        return InputRejected("page 는 1..%d 이어야 합니다." % len(pages), "page_out_of_range")
    at: list[float] = []
    for key in ("x", "y"):
        try:
            value = float(_first(q, key) or "")
        except ValueError:
            value = math.nan
        if not math.isfinite(value):
            return InputRejected("x·y 는 유한한 숫자여야 합니다.", "bad_frac")
        if not 0.0 <= value <= 1.0:
            return InputRejected("x·y 는 쪽 대비 비율(0..1)이어야 합니다.", "frac_outside_page")
        at.append(value)
    return PointRequest(PageNo(int(page)), at[0], at[1], None if build is None else BuildName(build))
