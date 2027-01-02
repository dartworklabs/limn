"""What the audit log of a state folder says about who may come in and what they may change."""

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class RecordedAccess:
    """The outcome of the recorded changes: whether the last press of the access switch limited the instance to its
    member list (managed), and the role each login was last given, None for one that was removed since."""

    managed: bool
    roles: Mapping[str, str | None]


class _Object(dict[str, object]):
    """A JSON object as _decoded makes it, which tells one from any other value and keeps its type."""


def _decoded(line: bytes) -> _Object:
    """The JSON object on a line of the log, or an empty one."""
    try:
        return json.loads(line, object_pairs_hook=_Object) if line.startswith(b"{") else _Object()
    except (ValueError, RecursionError):
        return _Object()


def _object(value: object) -> _Object:
    """value when it is a JSON object, else an empty one."""
    return value if isinstance(value, _Object) else _Object()


def _text(value: object) -> str | None:
    """value when it is a string."""
    return value if isinstance(value, str) else None


def recorded_access(lines: Iterable[bytes]) -> RecordedAccess:
    """What the lines of audit.jsonl add up to (docs/handbook/api.md §감사 기록). A line that cannot be read, or that
    records something else, is passed over."""
    managed = False
    roles: dict[str, str | None] = {}
    for line in lines:
        entry = _decoded(line)
        action, details = entry.get("action"), _object(entry.get("details"))
        login, role = _text(details.get("login")), _text(details.get("role"))
        if action == "access_managed":
            managed = details.get("managed") is True
        elif action in ("member_added", "member_role") and login is not None and role is not None:
            roles[login] = role
        elif action == "member_removed" and login is not None:
            roles[login] = None
    return RecordedAccess(managed, roles)
