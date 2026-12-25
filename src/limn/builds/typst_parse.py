"""The line map of a build: where each source line is printed, in page fractions, bounded and bound to that build.

The Typst helper writes one with its pages, and a HWP or Word build makes one from the layout of its document, where a
line is a paragraph (limn.builds.office_parse). The names of the files are those of the first use."""

import json
from collections.abc import Callable, Mapping, Sequence
from typing import NamedTuple, TypeGuard

from limn.builds.source_parse import is_object
from limn.platform.values import is_finite_num, is_int

MAPPED_SUFFIXES = (".typ", ".hwp", ".hwpx", ".docx")
MAP_NAME = "typst.json"
MAP_LIMIT = 32 * 1024 * 1024
INPUT_NAME = "typst-inputs.json"


class Mark(NamedTuple):
    """One printed fragment of one source line."""

    file: str
    line: int
    page: int
    rect: tuple[float, float, float, float]


def valid_name(name: object) -> TypeGuard[str]:
    """Only relative, visible snapshot names may cross the helper boundary. The helper reads names as UTF-8 and stops on
    any other, so a name with raw bytes, which os.fsdecode gives as lone surrogates, is not one either."""
    return (
        isinstance(name, str)
        and not any(c in "\0\r\n\\" or "\ud800" <= c <= "\udfff" for c in name)
        and all(part and not part.startswith(".") for part in name.split("/"))
    )


_load: Callable[[bytes], object] = json.loads


def _array(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def inputs(value: object) -> frozenset[str]:
    """Validate every name before using a helper-provided list."""
    if not _array(value):
        raise ValueError("Invalid Typst input list")
    out: set[str] = set()
    for name in value:
        if not valid_name(name):
            raise ValueError("Invalid Typst name")
        out.add(name)
    return frozenset(out)


def read_inputs(raw: bytes) -> frozenset[str]:
    """Decode the companion read by document routing."""
    return inputs(_load(raw))


def decode(raw: bytes) -> dict[str, object]:
    """Decode one complete helper response."""
    data = _load(raw)
    if not is_object(data):
        raise ValueError("Invalid Typst response")
    return data


def _fraction(value: object) -> TypeGuard[float]:
    return is_finite_num(value) and 0 <= value <= 1


def parse(data: dict[str, object], files: Mapping[str, Sequence[str]] | None = None) -> tuple[int, list[Mark]]:
    """Reject a whole map if even one position cannot refer to the publication."""
    pages, marks = data.get("pages"), data.get("marks")
    if not is_int(data.get("version")) or data["version"] != 1 or not is_int(pages) or pages < 1 or not _array(marks):
        raise ValueError("Unsupported limn-typst map. Install the matching helper.")
    out: list[Mark] = []
    for row in marks:
        if not _array(row) or len(row) != 7:
            raise ValueError("Invalid Typst fragment")
        name, line, page, x, y, w, h = row
        if not (
            valid_name(name)
            and name.lower().endswith(MAPPED_SUFFIXES)
            and is_int(line)
            and line > 0
            and (files is None or line <= len(files.get(name, ())))
            and is_int(page)
            and 1 <= page <= pages
            and _fraction(x)
            and _fraction(y)
            and _fraction(w)
            and _fraction(h)
            and w > 0
            and h > 0
            and x + w <= 1.000001
            and y + h <= 1.000001
        ):
            raise ValueError("Invalid Typst source or coordinates")
        out.append(Mark(name, line, page, (x, y, w, h)))
    return pages, out
