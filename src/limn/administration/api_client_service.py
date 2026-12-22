"""One HTTP request to a Limn server, for commands that talk to a running instance.

The request goes straight to the address it was given: no proxy from the environment and no redirect is followed, so a
token is never handed to a host the caller did not name.
"""

import http.client
import json
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Answer:
    """What the server answered: the HTTP status and the undecoded body."""

    status: int
    body: bytes


def call(
    base: str,
    method: str,
    path: str,
    token: str | None = None,
    body: Mapping[str, object] | None = None,
    timeout: float = 30.0,
) -> Answer:
    """Send one request to `base` (http or https, a path prefix is kept) and read the whole answer. A redirect is an
    answer like any other. Raises OSError or http.client.HTTPException when there is no complete answer, and ValueError
    for an address that names no http(s) host."""
    parts = urlsplit(base)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("not an http or https address: %s" % base)
    connect = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    headers = {"Accept": "application/json"}
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    payload = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        payload = json.dumps(body).encode("utf-8")
    with closing(connect(parts.hostname, parts.port, timeout=timeout)) as connection:
        connection.request(method, parts.path.rstrip("/") + path, payload, headers)
        response = connection.getresponse()
        return Answer(response.status, response.read())
