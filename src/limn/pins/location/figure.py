"""The figure branch of POST /api/pick: a drag on a figure document traced through its build's element map to the
lines of code that drew the element (the ladder: docs/handbook/domain.md §그림 문서의 요소 pick; the answers:
docs/handbook/api.md §그림 문서의 pick·핀).

resolve.pick sends a figure document here before anything else. The build owner answers which element and ladder
belong to the pick's selected publication. This module consumes detached selection facts, not a map graph,
and turns their source spans into the current manuscript's range ladder. This module
reads only the chosen element's source file, through the checked-file helpers and only inside the document's folder, and
never the PDF. What it cannot answer with lines it answers with a FigureFallback, which resolve.pick turns into the
region answer. No HTTP here: location.http shapes every body.

A map numbers the lines of the script as it was rendered. When the build kept those lines (its source record,
BuildOnScreen.built_lines), every rung's range is carried over to the script as it is now (synctex_lines.carry_range), so
an edit made since - with or without a new render - does not put the answer on whatever moved into those numbers.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal, TypeAlias

from limn.pins.element import ElementImpl, PinElement
from limn.pins.location.copies_store import SyncedCopies
from limn.pins.location.synctex_lines import carry_range, paired_lines
from limn.pins.location.tex_blocks import snippet
from limn.pins.needs import ElementChoice, FigureElement, FigureMapUnavailable
from limn.platform.files import ManuscriptFile, file_in_tree, tree_part
from limn.runtime.documents import Doc

# Why a drag on a figure is answered with the region body instead of lines; location.http.PICK_WARNINGS words each.
FigureFallbackReason: TypeAlias = Literal["figure_map_unavailable", "element_without_source"]


@dataclass(frozen=True)
class FigureFallback:
    """A drag on a figure that cannot be given code lines: why, the element it chose when it chose one, and the names of
    that element's path (FigureElement.names; () without an element)."""

    reason: FigureFallbackReason
    el: PinElement | None
    path_names: tuple[str, ...] = ()


@dataclass(frozen=True)
class Rung:
    """One range-ladder rung of a map pick: its level name ("el", "el2", ..., "fig"), the lines lo..hi of the chosen
    element's file that drew its element, the name shown for it (the element's label, else part, else id), those lines
    as a snippet, the element as a pin records it, and the level names merged into it (outer rungs with the same
    lines)."""

    level: str
    lo: int
    hi: int
    label: str
    snippet: str
    el: PinElement
    merged: tuple[str, ...] = ()


@dataclass(frozen=True)
class PickedElement:
    """A drag on a figure traced through its build's map: the chosen element's source file (inside the manuscript tree
    and the document's folder) and its line count, the page, the viewer's frac as sent, the pin kind (element_kind),
    the element's cover of the drag (score), the ladder rungs (the chosen element's own first - the default), the quote
    (the element's label or ""), the element as a pin records it, the stored open pins the default rung overlaps, the
    page directory it was traced in, whether the pages are being redrawn now, and the name the map gives each element of
    the element's path (FigureElement.names: label, else part, else ""), how much of the element the drag covers (fill) and
    whether another candidate rivals the choice (rival, ElementChoice.rival). src_mtime is the script's mtime when its
    lines were read: the version every rung's lines are numbered in."""

    file: Path
    n_lines: int
    page: int
    frac: list[float] | None
    kind: str
    score: float
    rungs: tuple[Rung, ...]
    quote: str
    el: PinElement
    overlaps: list[dict[str, Any]]
    pdf_build: str
    redrawing: bool
    path_names: tuple[str, ...] = ()
    fill: float = 0.0
    rival: bool = False
    src_mtime: float = field(kw_only=True)


def drag_frac(box: tuple[float, float, float, float], size: tuple[float, float]) -> tuple[float, float, float, float]:
    """The drag box (x0, y0, x1, y1 in points, already clamped to the page) as page fractions [x, y, w, h]; the point
    (0, 0) without area when the page has no size to divide by."""
    (x0, y0, x1, y1), (pw, ph) = box, size
    if pw <= 0 or ph <= 0:
        return (0.0, 0.0, 0.0, 0.0)
    return (x0 / pw, y0 / ph, (x1 - x0) / pw, (y1 - y0) / ph)


def pin_element(el: FigureElement) -> PinElement:
    """A detached selected element as a pin records it (limn.pins.element): its id, the ids from the page root down to it, its label and
    part, its shared implementation's file and lines when the map names them, and its box on this build. The build owner has already
    normalized absent display names; no parser representation enters the pin record."""
    impl = None if el.impl is None else ElementImpl(*el.impl)
    return PinElement(el.id, el.path, el.label, el.part, impl, el.frac)


def lines_now(lo: int, hi: int, lines: Sequence[str], built: Sequence[str] | None) -> tuple[int, int] | None:
    """Where lines lo..hi of a script, as a figure's map numbers them, stand in the script now (`lines`), or None when
    they name no code there.

    built is the script as the map's build kept it, None when it kept none: the numbers are then used as they are, and
    stand when they fit the file (1 <= lo <= hi <= len(lines)). With built, the numbers must fit built - a record they
    do not fit is not the script the map was rendered from - and the range is carried over to lines
    (synctex_lines.carry_range: the span of its lines still there). When no line of it with text is still there, the code
    was rewritten or removed, and the answer is what took its place (rewritten_place), if that can be told. A script
    that is still line for line what the build kept keeps the map's numbers."""
    if built is None:
        return (lo, hi) if 1 <= lo <= hi <= len(lines) else None
    if not 1 <= lo <= hi <= len(built):
        return None
    if len(built) == len(lines) and all(was == now for was, now in zip(built, lines, strict=True)):
        return lo, hi
    carried = carry_range(built, lines, lo, hi)
    return rewritten_place(lo, hi, lines, built) if carried is None else (carried.lo, carried.hi)


def rewritten_place(lo: int, hi: int, lines: Sequence[str], built: Sequence[str]) -> tuple[int, int] | None:
    """Where the code that replaced lines lo..hi of built (1 <= lo <= hi <= len(built)) stands in the script now, for a
    range none of whose lines with text survived; None when the code was removed or its place cannot be told.

    The range lies in a stretch of built that did not survive, between the nearest surviving line before lo and the
    nearest after hi (synctex_lines.paired_lines; the file's start or end where there is none); the lines of the script now
    between those two took its place. No line there: the code was removed, and the answer is None - never the lines
    that moved into its numbers. As many lines there as the stretch had (an edit in place: the arguments of a call
    changed, a block indented): the range keeps its offset in the stretch. Otherwise the place is known only when the
    stretch was the range itself - then all of what replaced it - and not when the range was a part of a larger
    rewritten block. A place that holds no text is no answer."""
    pairs = paired_lines(built, lines)
    before = next((i for i in range(lo - 2, -1, -1) if pairs[i] is not None), None)
    after = next((i for i in range(hi, len(built)) if pairs[i] is not None), None)
    was_first = 0 if before is None else before + 1  # the stretch of built, 0-based and inclusive
    was_last = len(built) - 1 if after is None else after - 1
    paired_before = None if before is None else pairs[before]
    paired_after = None if after is None else pairs[after]
    now_first = 0 if paired_before is None else paired_before + 1  # what took its place, 0-based and inclusive
    now_last = len(lines) - 1 if paired_after is None else paired_after - 1
    if now_first > now_last:
        return None
    if now_last - now_first == was_last - was_first:
        first, last = now_first + (lo - 1 - was_first), now_first + (hi - 1 - was_first)
    elif (was_first, was_last) == (lo - 1, hi - 1):
        first, last = now_first, now_last
    else:
        return None
    return (first + 1, last + 1) if any(line.strip() for line in lines[first : last + 1]) else None


def element_rungs(pick: ElementChoice, lines: Sequence[str], built: Sequence[str] | None = None) -> tuple[Rung, ...]:
    """The range ladder of a map pick in the chosen element's source file, whose current lines are `lines`: one rung per
    ladder element (level names supplied by the build owner), nearest first, for each element whose src names that same file
    and whose lines stand in it now (lines_now: built is that file as the map's build kept it, None when it kept none).
    A rung with the same lines as an earlier one merges into it: the
    earlier, inner rung stays - its element is the more precise answer - and lists the later level name under merged.
    Empty when the chosen element itself has no src or its lines do not stand: the pick then falls back to the region."""
    chosen = pick.chosen
    if chosen.source is None:
        return ()
    file = chosen.source[0]
    out: list[Rung] = []
    for level, el in pick.ladder:
        ref = el.source
        span = lines_now(ref[1], ref[2], lines, built) if ref is not None and ref[0] == file else None
        if span is None:
            continue
        same = next((i for i, r in enumerate(out) if (r.lo, r.hi) == span), None)
        if same is not None:
            out[same] = replace(out[same], merged=(*out[same].merged, level))
            continue
        name = el.label or el.part or el.id
        out.append(Rung(level, span[0], span[1], name, snippet(lines, span[0], span[1]), pin_element(el)))
    return tuple(out) if out and out[0].el.id == chosen.id else ()


def read_source(D: Doc, rel: str, root: Path, state: Path) -> tuple[ManuscriptFile, list[str], float] | None:
    """The checked source file a map names (rel, relative to the document's folder D.src), its lines and the mtime they
    were read at, from one read now, or None: not a regular file inside the manuscript tree (limn.platform.files.file_in_tree), not inside D.src once
    symlinks are resolved (tree_part, which also keeps the state folder and dot-named parts out), or no readable UTF-8
    lines.

    The folder check is made here, on every read, and nowhere earlier: the map's parse
    (limn.builds.figure_map.parse_map) judges a source path by its shape only, so the run's cached map
    (limn.builds.BuildMapCache) says nothing about where a script leads. A script that links out of the folder - from
    the start or since the map was written - is refused now and costs only its own elements their lines; the answer is
    the same from a warm cache and a cold one."""
    found = file_in_tree(str(D.src / rel), root, state)
    if not isinstance(found, ManuscriptFile) or tree_part(found.path, D.src, state) is None:
        return None
    lines, mtime = found.snapshot()
    return (found, lines, mtime) if lines else None


def pick_figure(
    D: Doc,
    page_no: int,
    box: tuple[float, float, float, float],
    size: tuple[float, float],
    frac: list[float] | None,
    pdir: Path,
    selection: ElementChoice | FigureMapUnavailable,
    root: Path,
    state: Path,
    overlaps: Callable[[str, int, int], list[dict[str, Any]]],
    redrawing: bool,
    built_lines: Callable[[Path], Sequence[str] | None],
    counted: SyncedCopies,
) -> PickedElement | FigureFallback:
    """A drag on figure document D's page page_no (box in points, size the page's, frac the viewer's as sent) traced
    through selection, the build owner's answer for that drag on the map of the page directory pdir it was made on:
    the element's lines (PickedElement), or why not (FigureFallback) - no loadable map or no such page in it
    (figure_map_unavailable, no element), or a chosen element whose src is missing, unreadable, outside D.src or
    names no code that stands in its file now (element_without_source, with that element). overlaps gives the stored
    open pins the default rung overlaps; redrawing says the pages are being redrawn; built_lines answers the script as
    that build kept it (BuildOnScreen.built_lines), from which each rung's lines are carried to the script as it is
    now (lines_now). Reads the chosen element's source file once; never the PDF. The lines that read gave are kept in
    counted under their mtime, so a save of the answered numbers can follow them.

    The two answers are told apart by isinstance against this slice's own FigureMapUnavailable
    (limn.pins.needs), which holds for any value with a `reason` member - so an element choice must never have one."""
    if isinstance(selection, FigureMapUnavailable):
        return FigureFallback("figure_map_unavailable", None)
    pick = selection
    chosen = pick.chosen
    source = read_source(D, chosen.source[0], root, state) if chosen.source is not None else None
    rungs = element_rungs(pick, source[1], built_lines(source[0].path)) if source is not None else ()
    if source is None or not rungs:
        return FigureFallback("element_without_source", pin_element(chosen), chosen.names)
    found, lines, mtime = source
    counted.put(str(found), mtime, lines)
    first = rungs[0]
    return PickedElement(
        file=found.path,
        n_lines=len(lines),
        page=page_no,
        frac=frac,
        kind=pick.kind,
        score=pick.score,
        rungs=rungs,
        quote=chosen.label or "",
        el=first.el,
        overlaps=overlaps(str(found), first.lo, first.hi),
        pdf_build=pdir.name,
        redrawing=redrawing,
        path_names=chosen.names,
        fill=pick.fill,
        rival=pick.rival,
        src_mtime=mtime,
    )
