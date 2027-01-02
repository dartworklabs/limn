"""HTTP paths and complete replies for pin lists, single pins, Trash and pins.md."""

import re
from collections.abc import Callable

from limn.pins.listing import http
from limn.pins.listing.http import ListingApp
from limn.web.reply import JSON_TYPE, Reply, json_reply
from limn.web.routes import GetRequest


def get(
    request: GetRequest,
    app: ListingApp,
    remote_base_for: Callable[[str], str],
) -> Reply | None:
    """Answer a pin read route without acquiring a writer or scheduling cleanup."""
    path = request.path
    if path == "/pins.md":
        base = remote_base_for(request.host_raw)
        return Reply(200, http.markdown(app, request, base).encode("utf-8"), "text/markdown; charset=utf-8")
    if path == "/api/pins":
        return Reply(200, http.pins(app, request.query, request.doc.key, request.arrived), JSON_TYPE)
    if path == "/api/pins/dropped":
        return json_reply(http.dropped(app))
    match = re.fullmatch(r"/api/pins/([0-9]{1,20})", path)
    if match:
        return json_reply(http.one(app, int(match.group(1))))
    return None
