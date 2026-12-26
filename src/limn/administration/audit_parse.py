"""What the audit log of a state folder says, as far as an administration command asks."""

import json
from collections.abc import Iterable


def _decoded(line: bytes) -> dict[str, object]:
    """The JSON object on a line of the log, or an empty one."""
    try:
        return json.loads(line, object_pairs_hook=dict[str, object]) if line.startswith(b"{") else {}
    except (ValueError, RecursionError):
        return {}


def last_switched(lines: Iterable[bytes], action: str) -> bool:
    """Did the last line of the log that records `action`, a press of the access switch, turn the member list on? False
    when no line records one. A line that cannot be read is passed over."""
    managed = False
    for line in lines:
        if action.encode() in line and (entry := _decoded(line)).get("action") == action:
            details = entry.get("details")
            managed = isinstance(details, dict) and ("managed", True) in details.items()
    return managed
