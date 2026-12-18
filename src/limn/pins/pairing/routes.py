"""HTTP paths and complete replies of the translation pair reads."""

from collections.abc import Callable
from typing import Protocol

from limn.pins.pairing import http
from limn.pins.pairing.http import DocumentPlaceFacts, PairFacts, PairLinks, PairPlaces
from limn.pins.pairing.input import parse_link_body, parse_pair_page, parse_place
from limn.runtime.documents import Doc
from limn.web.answers import accepted
from limn.web.parse import DocumentFacts
from limn.web.reply import Reply, json_reply
from limn.web.routes import GetRequest, PostDocRequest

PAIR_PATH = "/api/pair"
PAIR_LINK_PATH = "/api/pair-link"
PAIR_PLACE_PATH = "/api/pair-place"


class PairReads(PairFacts, PairPlaces, Protocol):
    """What the two pair reads ask of the run's pair service."""


def get(request: GetRequest, service: PairReads, facts: Callable[[Doc], DocumentFacts]) -> Reply | None:
    """Answer GET /api/pair and GET /api/pair-place for the selected document; None for any other path. Each request's
    values are checked before anything is read: /api/pair's paging (bad_offset, bad_limit; the rows it pages are the
    pair's lag list), /api/pair-place's point or line request against the document's facts (facts)."""
    if request.path == PAIR_PATH:
        page = accepted(parse_pair_page(request.query))
        return json_reply(http.pair(service, request.doc, page))
    if request.path == PAIR_PLACE_PATH:
        asked = accepted(parse_place(request.query, DocumentPlaceFacts(facts(request.doc))))
        return json_reply(http.place(service, request.doc, asked))
    return None


def post(request: PostDocRequest, service: PairLinks) -> tuple[dict[str, object], int]:
    """Answer POST /api/pair-link for the already selected document: its body is checked first (bad_linked)."""
    return http.pair_link(service, request.doc, accepted(parse_link_body(request.body)), request.actor), 200
