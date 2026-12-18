"""The request values of the translation pair routes, parsed once at the edge."""

import re
from collections.abc import Mapping, Sequence

from limn.pins.pairing.model import Count, LinkRequest, PairPage
from limn.web.errors import InputRejected

PAGE_MAX = 200  # rows one GET /api/pair answers at most, and the default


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
