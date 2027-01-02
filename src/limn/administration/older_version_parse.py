"""What `limn update --ref` reads before it goes back: the release a tag names, and the pins that an older release cannot keep."""

import json
import re
from collections.abc import Iterator

from limn.platform.paragraph_parts import PARAGRAPH_SUFFIXES
from limn.platform.values import is_int

Version = tuple[int, int, int]

# What str.splitlines() ends a line at and JSON text may hold raw.
SEPARATORS = "\x85\u2028\u2029"


def release(ref: str) -> Version | None:
    """The release a tag names, or None for a branch, a commit or a candidate, of which nothing is known here."""
    found = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", ref, re.ASCII)
    return (int(found[1]), int(found[2]), int(found[3])) if found else None


def _stored(lines: str) -> Iterator[tuple[int, dict[str, object]]]:
    """(number, record) of each record of a pin file. A line that cannot be read is left out, as every version does."""
    for line in lines.split("\n"):
        try:
            fields: dict[str, object] = (
                json.loads(line, object_pairs_hook=dict[str, object]) if line.lstrip().startswith("{") else {}
            )
        except (ValueError, RecursionError):
            continue
        number = fields.get("id")
        if is_int(number):
            yield number, fields


def open_paragraph_pins(pins: str) -> list[int]:
    """The numbers of the open pins on HWP and Word files in a pins.jsonl."""
    return [
        number
        for number, pin in _stored(pins)
        if not pin.get("done")
        and not pin.get("review")
        and str(pin.get("file") or "").lower().endswith(PARAGRAPH_SUFFIXES)
    ]


def separator_pins(lines: str) -> list[int]:
    """The numbers of the pins that hold one of SEPARATORS anywhere, as text pasted from a PDF may."""
    return [
        number for number, pin in _stored(lines) if not set(SEPARATORS).isdisjoint(json.dumps(pin, ensure_ascii=False))
    ]
