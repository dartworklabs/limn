"""The line map of a build: where each source line is printed, in page fractions, bounded and bound to that build.

The Typst helper writes one with its pages, and a HWP or Word build makes one from the layout of its document, where a
line is a paragraph (limn.builds.office_parse). The names of the files are those of the first use."""

import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from posixpath import basename
from typing import NamedTuple, TypeGuard

from limn.builds.line_map_rules import How
from limn.builds.tex_log_parse import ERRORS_MAX, MESSAGE_MAX
from limn.builds.values import LatexError
from limn.platform.json_parse import is_object
from limn.platform.values import is_finite_num, is_int

MAPPED_SUFFIXES = (".typ", ".hwp", ".hwpx", ".docx")
MAP_NAME = "typst.json"
MAP_LIMIT = 32 * 1024 * 1024
INPUT_NAME = "typst-inputs.json"


_HOWS: dict[str, How] = {"written": "written", "handed": "handed", "called": "called", "beside": "beside"}


class Mark(NamedTuple):
    """One printed fragment of one source line. how is None in a map that does not say how the line was found; letters
    is then 0. other: the line that prints the text this one writes, or that writes what this one prints."""

    file: str
    line: int
    page: int
    rect: tuple[float, float, float, float]
    how: How | None = None
    letters: int = 0
    other: tuple[str, int] | None = None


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


# What the Typst compiler also ends a line at; LF, CRLF and a lone CR never stand inside a line of Limn's.
_TYPST_ONLY_ENDS = re.compile("[\x0b\x0c\x85\u2028\u2029]")


def in_source_lines(data: dict[str, object], files: Mapping[str, Sequence[str]]) -> dict[str, object]:
    """The helper's map with the lines of its marks and origins numbered as every reader of a manuscript numbers them.

    Typst also ends a line at a vertical tab, a form feed, U+0085, U+2028 and U+2029, which stand inside a line
    of files (the sources' lines, limn.platform.text.split_lines), so its numbers run ahead past one. A row this cannot
    read is left as it is for parse to refuse, and so is a line past the file's last."""
    marks = data.get("marks")
    to_ours = _numbers(files)
    if not to_ours or not _array(marks):
        return data
    ours = {**data, "marks": [_renumbered(row, to_ours, 7) for row in marks]}
    origins = data.get("origins")
    if _array(origins):
        ours["origins"] = [
            [*row[:2], _renumbered(row[2], to_ours, 2)] if _array(row) and len(row) == 3 else row for row in origins
        ]
    return ours


def _numbers(files: Mapping[str, Sequence[str]]) -> dict[str, list[int]]:
    """The line of ours that each line of Typst's is part of, for the files in which the two differ."""
    return {
        name: [n for n, line in enumerate(lines, 1) for _ in range(1 + len(_TYPST_ONLY_ENDS.findall(line)))]
        for name, lines in files.items()
        if any(map(_TYPST_ONLY_ENDS.search, lines))
    }


# How the helper prints an error: "<file>:<line>: <words>", or "error: <words>" when Typst gives it no place.
_ERROR = re.compile(r"(?:error|(?P<file>.+?):(?P<line>\d+)): (?P<says>.*)")


def error_files(printed: str) -> set[str]:
    """The files that the lines of what the helper printed name as the place of an error or a warning."""
    return {
        told["file"] for line in printed.splitlines() if (told := _ERROR.fullmatch(line)) is not None and told["file"]
    }


def errors(printed: str, files: Mapping[str, Sequence[str]], main: str) -> list[LatexError]:
    """The first ERRORS_MAX errors the helper printed; its warnings are none. files: the lines of the manuscript's files
    by name. The words begin with the file and ": " when that is not main; an error outside the files has no line."""
    to_ours = _numbers(files)
    out: list[LatexError] = []
    for told in filter(None, map(_ERROR.fullmatch, printed.splitlines())):
        file, says = told["file"], told["says"]
        if says.startswith("warning: ") or len(out) == ERRORS_MAX:
            continue
        line = int(told["line"]) if file in files else None
        if line is not None and file in to_ours and line <= len(to_ours[file]):
            line = to_ours[file][line - 1]
        if file is not None and file != main:
            says = f"{file if file in files else basename(file)}: {says}"
        out.append({"line": line, "msg": says[:MESSAGE_MAX]})
    return out


def _renumbered(row: object, to_ours: Mapping[str, Sequence[int]], length: int) -> object:
    """A row of `length` values that begins with a file and a line, with the line replaced by to_ours[file][line - 1];
    anything else as it came."""
    if not _array(row) or len(row) != length:
        return row
    name, line, *rest = row
    ours = to_ours.get(name) if isinstance(name, str) else None
    if ours is None or not is_int(line) or not 1 <= line <= len(ours):
        return row
    return [name, ours[line - 1], *rest]


class _Places:
    """The lines a map may name: of any mappable file, or of the given files alone when their lines are known. Each name
    is judged once, as a long document's map repeats a few names thousands of times."""

    def __init__(self, files: Mapping[str, Sequence[str]] | None) -> None:
        """files: the sources the build read, each with its lines."""
        self._files: Mapping[str, Sequence[str]] | None = files
        self._last: dict[str, float] = {}

    def has(self, name: object, line: object) -> TypeGuard[str]:
        """Whether name is a source file and line a line of it."""
        if not isinstance(name, str) or not is_int(line):
            return False
        last = self._last.get(name)
        if last is None:
            fits = valid_name(name) and name.lower().endswith(MAPPED_SUFFIXES)
            last = 0 if not fits else math.inf if self._files is None else len(self._files.get(name, ()))
            self._last[name] = last
        return 0 < line <= last


def _with_origins(marks: list[Mark], origins: object, places: _Places) -> list[Mark]:
    """The marks with how each line was found, from the list beside them that a map may have."""
    if not _array(origins) or len(origins) != len(marks):
        raise ValueError("Invalid Typst origins")
    out: list[Mark] = []
    for mark, row in zip(marks, origins, strict=True):
        if not _array(row) or len(row) != 3:
            raise ValueError("Invalid Typst origin")
        said, letters, other = row
        how = _HOWS.get(said) if isinstance(said, str) else None
        if how is None or not is_int(letters) or letters < 0:
            raise ValueError("Invalid Typst origin")
        place = None
        if other is not None:
            if not _array(other) or len(other) != 2:
                raise ValueError("Invalid Typst origin")
            name, line = other
            if not places.has(name, line) or not is_int(line):
                raise ValueError("Invalid Typst origin")
            place = (name, line)
        out.append(Mark(mark.file, mark.line, mark.page, mark.rect, how, letters, place))
    return out


def parse(data: dict[str, object], files: Mapping[str, Sequence[str]] | None = None) -> tuple[int, list[Mark]]:
    """Reject a whole map if even one position cannot refer to the publication."""
    pages, marks = data.get("pages"), data.get("marks")
    if not is_int(data.get("version")) or data["version"] != 1 or not is_int(pages) or pages < 1 or not _array(marks):
        raise ValueError("Unsupported limn-typst map. Install the matching helper.")
    places = _Places(files)
    out: list[Mark] = []
    for row in marks:
        if not _array(row) or len(row) != 7:
            raise ValueError("Invalid Typst fragment")
        name, line, page, x, y, w, h = row
        if not (
            places.has(name, line)
            and is_int(line)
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
    return pages, out if data.get("origins") is None else _with_origins(out, data["origins"], places)
