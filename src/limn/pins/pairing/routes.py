"""HTTP paths and complete replies of the translation pair reads."""

from limn.pins.pairing import http
from limn.pins.pairing.http import PairFacts
from limn.pins.pairing.input import parse_pair_page
from limn.web.answers import accepted
from limn.web.reply import Reply, json_reply
from limn.web.routes import GetRequest

PAIR_PATH = "/api/pair"


def get(request: GetRequest, service: PairFacts) -> Reply | None:
    """Answer GET /api/pair for the selected document; None for any other path. Its paging values are checked before
    anything is read (bad_offset, bad_limit); the rows they page are the pair's lag list."""
    if request.path == PAIR_PATH:
        accepted(parse_pair_page(request.query))
        return json_reply(http.pair(service, request.doc))
    return None
