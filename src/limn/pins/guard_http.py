"""Revision preconditions for HTTP claim, close and reopen requests."""

from collections.abc import Mapping

from limn.pins.guard_rules import BaseRevision
from limn.web.answers import accepted
from limn.web.parse import int_field


def base_revision(body: Mapping[str, object]) -> BaseRevision | None:
    """Skip only an omitted revision. Use edit's integral number parser and 400 response for supplied values."""
    if "base_rev" not in body:
        return None
    return BaseRevision(accepted(int_field(body["base_rev"], "base_rev")))
