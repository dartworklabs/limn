"""The GET /api/people response after the shared request guard."""

from collections.abc import Mapping
from typing import Protocol

from limn.security import access


class PeopleCandidates(Protocol):
    """The single people operation used by the HTTP projection."""

    def candidates(self) -> list[dict[str, str]]:
        """Return the people visible to autocomplete."""
        ...


def people_list(service: PeopleCandidates, actor: Mapping[str, str], role: access.Role) -> dict[str, object]:
    """Autocomplete candidates and the requesting person's role, in the existing key order."""
    return {"people": service.candidates(), "me": dict(actor, role=role)}
