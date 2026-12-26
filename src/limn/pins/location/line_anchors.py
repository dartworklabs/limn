"""A pin's anchor - the first and the last line of its text and its distance from the ends - and the manuscript-relative
path of its file (docs/adr/0006-relative-pin-paths.md)."""

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from limn.pins.location.tex_lines import is_comment, norm
from limn.platform.paragraph_parts import holds_paragraphs
from limn.platform.text import without_mark
from limn.platform.values import is_int


def comment_marker(path: str) -> str:
    """The whole-line comment prefix to skip when anchoring a source range. A paragraph of a HWP or Word document is
    never a comment, so for those it is a line end, which no line begins with."""
    if holds_paragraphs(path):
        return "\n"
    if path.lower().endswith(".typ"):
        return "//"
    return "#" if path.lower().endswith(".py") else "%"


def anchor_of(lines: Sequence[str], lo: int, hi: int, marker: str = "%") -> dict[str, str | int]:
    """Captures the head/tail text of the block a pin points at (whole-line comments - lines starting with marker,
    comment_marker() of the pin's file - are skipped).

    Storing only line numbers means every pin drifts the moment the manuscript is edited once. The whole
    point of this tool is "an agent edits the manuscript", so a design where editing kills the pins is
    unusable. Comments are skipped because a TODO comment is a line about to be deleted - anchoring to it
    would kill the pin first.

    head_off/tail_off are the distance from lo to the head line, and from the tail line to hi. Without
    these, a pin that deliberately included comment lines at its edges would silently shrink on the first
    line-matching pass (observed: L7-L9 -> L10-L11)."""
    idx = [i for i in range(lo - 1, min(hi, len(lines))) if norm(lines[i])]
    body = [i for i in idx if not is_comment(lines[i], marker)] or idx
    if not body:
        return {}
    return {
        "head": norm(lines[body[0]]),
        "tail": norm(lines[body[-1]]),
        "head_off": body[0] - (lo - 1),
        "tail_off": (hi - 1) - body[-1],
    }


def anchor_holds(anchor: Mapping[str, Any], lo: int, nlines: Sequence[str]) -> bool:
    """Is the anchor's head line still where the pin's lo says (line lo + head_off, 1-based), by an anchor line's
    matching (_line_is: the whole norm()-ed line, or its first 40 characters for a head of 12 or more)? head_off that is not an integer in
    0..9999 counts as 0, like a legacy anchor. False for a missing head or a line outside nlines."""
    return _line_is(anchor.get("head"), lo + anchor_offset(anchor.get("head_off")), nlines)


def anchor_stands(anchor: Mapping[str, object] | None, lo: int, hi: int, lines: Sequence[str]) -> bool:
    """Are a stored pin's lines lo..hi of lines (a file's lines, as read or already norm()-ed) still its text: its
    anchor's head line at lo + head_off and its tail line at hi - tail_off (1-based), each by an anchor line's
    matching (_line_is: the whole norm()-ed line, or its first 40 characters for a line of 12 or more)? Only those two lines are
    normalised, so a listing can ask it for every pin of a long file. The gate a stored pin passes before its mark is
    measured (docs/handbook/domain.md §줄 핀의 상자 — 범위가 차지하는 영역).

    Line matching follows only open pins, and a lost anchor keeps its old lo..hi, so a closed or lost pin's numbers
    can name text the pin never held; the mark of those numbers would sit on it. The head alone does not tell: a head
    line that recurs across a manuscript can land on a stored lo by chance, and the tail then names other text. False
    for no anchor, a head or tail that is missing, empty or not a string, and a line outside lines; an offset that is
    not an int in 0..9999 counts as 0, as everywhere an anchor is read (anchor_offset)."""
    if anchor is None:
        return False
    return _line_is(anchor.get("head"), lo + anchor_offset(anchor.get("head_off")), lines) and _line_is(
        anchor.get("tail"), hi - anchor_offset(anchor.get("tail_off")), lines
    )


def _line_is(needle: object, line: int, lines: Sequence[str]) -> bool:
    """Is 1-based line `line` of lines the anchor line needle: that line norm()-ed (norm is idempotent, so lines may
    already be) equal to it, or holding its partial_key? The needle is read without the byte order mark that releases
    through 0.8.3 stored with a file's first line. False for a needle that is not a non-empty string and for a line
    outside lines."""
    i = line - 1
    if not isinstance(needle, str) or not needle or not 0 <= i < len(lines):
        return False
    needle = without_mark(needle)
    text, key = norm(lines[i]), partial_key(needle)
    return text == needle or (key is not None and key in text)


def partial_key(needle: str) -> str | None:
    """The part of an anchor line that may match inside a norm()-ed line of the file: its first 40 characters when
    it has 12 or more, else None - a shorter line only matches a whole line (anchor_holds, anchor_stands, and the
    re-sync's search in limn.pins.location.anchor_search)."""
    return needle[:40] if len(needle) >= 12 else None


def anchor_offset(v: object) -> int:
    """A stored anchor's head_off/tail_off - how far its first/last non-comment line sits from lo/hi - when it is an int
    in 0..9999, else 0 (a legacy anchor has none, and a bad value must not move the pin)."""
    return v if is_int(v) and 0 <= v < 10000 else 0


def _posix_parts(path: str) -> list[str]:
    """The components of a POSIX path string, without empty and '.' parts ('/a//b/./c' -> ['a', 'b', 'c'])."""
    return [p for p in path.split("/") if p not in ("", ".")]


def file_tails(file: str) -> list[str]:
    """The relative tails of an absolute path, longest first: '/p/s/x.tex' -> ['p/s/x.tex', 's/x.tex', 'x.tex']. A tail
    with a '..' part is left out, so no candidate can climb above the root it is joined to."""
    parts = _posix_parts(file)
    return ["/".join(parts[k:]) for k in range(len(parts)) if ".." not in parts[k:]]


def pin_rel_path(
    file: str, file_rel: object, under_root: str | None, exists: Callable[[str], bool], scope: str = ""
) -> str | None:
    """Where a stored line pin's file lives now, relative to the manuscript root - the one rule of ADR-0006 §2.

    1. under_root: the stored absolute `file` relative to the current root when it lies under it (the caller resolves
       symlinks, as 0.3.0's in_tree() did). It wins even if the file is gone - a known location is never re-guessed.
    2. file_rel (stored since 0.3.2), when it is a non-empty relative path without '..' parts and the stored `file`
       ends with it. The server writes the two together; 0.3.1 or 0.3.0 relocating a pin changes only `file`, and the
       mismatch drops the stale value. A longer tail of `file` that exists wins (the root was widened, e.g. paper/ ->
       the repository); otherwise file_rel itself, even if that file is gone - no shorter guess.
    3. For older records, the longest tail of `file` (file_tails) that exists under scope - the pin's document folder
       relative to the root ('' = the whole root, the only case before issue #24). Each tail is joined to scope, so a
       same-named file of another document is never picked and a document folder renamed with its --doc spec is still
       found. A scope with a '..' part finds nothing. Rules 1 and 2 are recorded facts and are not scoped.
    None when nothing matches: the pin is outside the tree. `exists` answers for paths relative to the root and is
    expected to accept only files that resolve inside it; the caller supplies it (this module reads no files). The
    same rule places the paths recorded in a closed pin's `changes` (ADR-0005), which have no file_rel."""
    if under_root is not None:
        return under_root
    tails = file_tails(file)
    if isinstance(file_rel, str) and file_rel and not file_rel.startswith("/"):
        rel, parts = _posix_parts(file_rel), _posix_parts(file)
        n = len(rel)
        if n and ".." not in rel and len(parts) > n and parts[-n:] == rel:
            longer = [t for t in tails if len(_posix_parts(t)) > n]
            return next((t for t in longer if exists(t)), "/".join(rel))
    base = _posix_parts(scope)
    if ".." in base:
        return None
    return next((c for c in ("/".join(base + [t]) for t in tails) if exists(c)), None)
