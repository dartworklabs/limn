"""HTTP bodies for the pin JSON routes after common GET guards."""

from collections.abc import Mapping
from typing import Any, Protocol

from limn.pins.listing import input as listing_input
from limn.pins.listing.markdown import PinMarkdown
from limn.pins.listing.service import PinListing
from limn.pins.model import PinNotFound
from limn.platform.sharing import SharedAnswers
from limn.web.errors import HTTPError
from limn.web.reply import json_reply
from limn.web.routes import GetRequest


class ListingApp(Protocol):
    """The run-bound listing collaborator."""

    pin_listing: PinListing
    pin_markdown: PinMarkdown
    shared_lists: SharedAnswers[bytes]


def pins(app: ListingApp, q: Mapping[str, list[str]], doc_key: str, arrived: int) -> bytes:
    """The JSON body of the pin list: list pins and apply the selected-document filter after global overlap calculation.

    Requests that wait for the same list at the same time are given one computation's bytes (SharedAnswers). The list
    is the same for everyone who may read it: it is computed from the two values of the key and the run, and neither
    the principal nor any other part of the request is handed to it. Who may read was decided before the route."""
    parsed = listing_input.parse_pins_query(q)
    asked = (parsed.all, doc_key if parsed.doc_scoped else None)
    return app.shared_lists.answer(asked, arrived, lambda: json_reply(app.pin_listing.list_payload(*asked)).body)


def one(app: ListingApp, pid: int) -> dict[str, object]:
    """One pin with its full thread, or the contract's 404."""
    return pin_answer(app.pin_listing.pin_payload(pid))


def dropped(app: ListingApp) -> dict[str, object]:
    """The visible Trash entries."""
    return {"dropped": app.pin_listing.dropped_payload()}


def markdown(app: ListingApp, request: GetRequest, base: str) -> str:
    """Render the current pins.md with the request's remote base, naming the request's own principal on the requester
    line."""
    return app.pin_markdown.current_text(base, request.principal)


def pin_answer(result: dict[str, Any] | PinNotFound) -> dict[str, object]:
    """GET /api/pins/{id}: the pin as the full list renders it, or 404 pin_not_found."""
    match result:
        case dict():
            return {"pin": result}
        case PinNotFound(pid=pid):
            raise HTTPError(404, "핀 #%d 이 없습니다." % pid, reason="pin_not_found")
