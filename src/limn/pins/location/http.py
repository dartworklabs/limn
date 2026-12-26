"""HTTP response contract for POST /api/pick."""

from collections.abc import Mapping, Sequence
from typing import Any, Protocol, TypeAlias

from limn.pins.location import input as pick_input
from limn.pins.location.figure import PickedElement, Rung
from limn.pins.location.mark_boxes import mark_wire
from limn.pins.location.pick_values import WEAK_SCORE, Level, MarkPiece
from limn.pins.location.resolve import (
    GeneratedCode,
    GeneratedFile,
    GeneratedGlossary,
    GeneratedIndex,
    NoSourceHere,
    PageOnScreen,
    Picked,
    PickedRegion,
    PickRefusal,
    SourceNotNamed,
    SourceUnreadable,
    SynctexOutside,
)
from limn.pins.location.service import PinLocationService
from limn.runtime.documents import Doc
from limn.web.answers import accepted
from limn.web.parse import DocumentFacts, Query, parse_flag

Body: TypeAlias = dict[str, object]


class LocationApp(Protocol):
    """The document facts and location service bound to one server run."""

    location_service: PinLocationService

    def document_facts(self, doc: Doc) -> DocumentFacts:
        """Read the selected document's build and page facts."""
        ...


def pick(app: LocationApp, doc: Doc, body: Mapping[str, Any]) -> Body:
    """Parse one selection and return its contract body after common request guards."""
    selection = pick_input.parse_pick(body, app.document_facts(doc))
    if isinstance(selection, pick_input.PickBuildGone):
        return pick_build_gone()
    return pick_answer(app.location_service.resolve(doc, accepted(selection)))


def snippet(app: LocationApp, doc: Doc, query: Query) -> Body:
    """GET /api/snippet after the common request guards; a document with an element map gets the raw rung as its
    ladder, and so does a range of a built document's .bib, whose paragraphs are no paragraphs of print; ?text=1 adds
    the range's exact lines, ?levels=1 the range ladder, and ?boxes=1 beside it makes every rung carry where its own
    lines print, the answer naming the build they were measured against (`boxes_build`,
    range.snippet_api and service.PinLocationService.snippet).

    A mark is asked for, never implied, because it is not free: the forward pass runs one `synctex view` process per
    line of text of every rung, 13 ms each on a 35-page document, so a ladder round a pin inside a 40-line float is
    about 520 ms. ADR-0049 D4 budgets that for a person moving up the ladder, an occasional deliberate act. The one
    caller that reads the answer is the composing selection's box, which sends the flag (viewer/js/composer/
    view-levels.ts); the edit card sends ?levels=1 whenever it opens and after every save and re-place, and uses the
    rungs' lines alone - a saved pin's mark is what the pin list answers - so without the flag every card open paid
    that half second for marks it discarded. A client that does not ask gets exactly the answer this route gave
    before marks followed the range, and asks nothing of its author: `boxes` is absent where there is no answer, and
    that absence is already the signal to fall back (docs/handbook/api.md §줄 핀의 상자 (`boxes`)). `boxes_build` is
    added only for a request that asked for marks and had a build with pages to measure them against, so a client
    that asks for the ladder alone gets byte for byte what it got before this field existed.

    Only a ladder built from the document's own text asks for marks. A figure document's rung is a line of its drawing
    script, not of a manuscript - its marks come from the element map - and a Markdown or text document has no pages at
    all. Without ?levels=1 there is no rung to mark either, and the viewer reads this route for every excerpt window,
    so the page facts are not even looked up there (_page_on_screen)."""
    facts = app.document_facts(doc)
    rng = accepted(pick_input.parse_snippet(query, facts))
    levels = parse_flag(query, "levels")
    # The ladder - and so the marks - come from the document's own text. A build prints no line of its .bib.
    printed = not (doc.builds_from_source and rng.file.suffix.lower() == ".bib")
    source_ladder = printed and not doc.has_element_map
    asked = levels and source_ladder and parse_flag(query, "boxes")
    marks = _page_on_screen(facts) if asked else None
    return app.location_service.snippet(doc, rng, levels, source_ladder, parse_flag(query, "text"), marks)


def overlaps(app: LocationApp, doc: Doc, query: Query) -> Body:
    """GET /api/overlaps after the common request guards."""
    rng = accepted(pick_input.parse_source_range(query, app.document_facts(doc)))
    return app.location_service.overlaps(rng)


def _page_on_screen(facts: DocumentFacts) -> PageOnScreen | None:
    """The build on screen and the pages one answer's marks are measured against, or None when the document has no
    page to measure against (never built, a document the viewer draws from its source, a build slimmed to nothing).

    Every page, not one: the sizes come in a single read (limn.builds.document_facts.DocumentFacts.pick_pages) that a
    snippet makes anyway, and each piece of a mark is measured against the page it prints on - a document whose pages
    differ in size would otherwise have its marks placed and clipped by the first page's box."""
    found = facts.pick_pages(None)
    if found is None:
        return None
    pdir, pages = found
    return PageOnScreen(pdir.name, tuple(pages)) if pages else None


# The sentences a pick's `warn` is made of (a UI hint in a 200 body, not an error). The viewer translates each by its
# template in PICK_WARNS (docs/handbook/viewer.md); src/limn/viewer/tests/test_i18n.py checks that every sentence here has one.
# figure_map_unavailable and element_without_source lead a figure's region answer (location.figure.FigureFallback).
PICK_WARNINGS = {
    "weak": "이 영역은 원문 대조가 약합니다(%.0f%%). 줄 범위를 눈으로 확인하세요.",
    "split": "두 경로가 다른 곳을 가리킵니다(L%d / L%d). 확인이 필요합니다.",
    "stale": "화면의 PDF 가 지금 원고보다 낡았습니다 — [PDF 재빌드] 뒤에 다시 고르세요.",
    "building": "빌드 중이라 결과가 흔들릴 수 있습니다.",
    "blank": "이 영역에는 글자가 없습니다(그림·스캔본). 메모에 무엇을 가리키는지 적어 주세요.",
    "redrawing": "PDF 가 바뀌어 쪽을 다시 그리는 중입니다 — 끝나면 다시 고르세요.",
    "figure_map_unavailable": "이 그림의 요소 지도를 읽지 못해 영역으로 찍습니다 — 그림 저장소가 지도를 다시 쓰면 다시 고르세요.",
    "element_without_source": "이 요소를 그린 코드 줄을 찾지 못해 영역으로 찍습니다 — 스크립트를 고친 뒤라면 그림을 다시 렌더하고 다시 고르세요.",
}
# Why a selection is not traced to manuscript lines (location.resolve.PickRefusal, one type each) -> (message, API reason).
# POST /api/pick answers each with a 200 {"error", "reason"} body (pick_answer), the message filled with the
# refusal's detail: the generated file's suffix, the path SyncTeX named, the unreadable file. The messages and reasons
# are part of the agent contract (api.md §오류 응답); tests pin every body and check that every refusal type has its row.
PICK_REFUSALS: dict[type[PickRefusal], tuple[str, str]] = {
    GeneratedFile: ("여기는 생성 파일(%s)입니다. 참고문헌은 .bib 나 본문 \\cite 를 고쳐야 합니다.", "generated_file"),
    GeneratedCode: ("빌드가 생성한 코드입니다. 원고에서 해당 코드나 불러온 소스 파일을 고치세요.", "generated_file"),
    GeneratedGlossary: ("빌드가 생성한 용어 목록입니다. 원고에서 해당 용어의 정의를 고치세요.", "generated_file"),
    GeneratedIndex: ("빌드가 생성한 색인입니다. 원고에서 해당 \\index 항목을 고치세요.", "generated_file"),
    SynctexOutside: ("SyncTeX 가 원고 밖 파일을 가리킵니다(%s). PDF 재빌드 뒤 다시 골라 보세요.", "synctex_outside"),
    SourceUnreadable: ("원문 파일을 읽지 못했습니다: %s", "source_unreadable"),
    SourceNotNamed: (
        "원문 파일의 이름이 UTF-8 이 아니라 핀이 가리킬 수 없습니다(%s). 이름을 바꾸고 다시 빌드한 뒤 고르세요.",
        "source_unreadable",
    ),
    NoSourceHere: ("그 자리에서 원문을 되짚지 못했습니다. 글자가 있는 쪽으로 조금 넓게 잡아 보세요.", "no_source_here"),
}


def pick_build_gone() -> Body:
    """POST /api/pick naming a page directory that is gone (location.input.PickBuildGone): a 200 whose error tells the
    viewer to pick again on the new PDF, with pdf_build_gone set."""
    return {
        "error": "화면의 PDF 가 이미 지워진 옛 빌드입니다 — 화면을 새 PDF 로 바꿨으니 다시 고르세요.",
        "reason": "pdf_build_gone",
        "pdf_build_gone": True,
    }


def pick_answer(result: Picked | PickedElement | PickedRegion | PickRefusal) -> Body:
    """POST /api/pick for every outcome, always a 200 body: the traced range with its ladder, a figure element's lines,
    a view-only region, or {"error", "reason"} for a selection that cannot be traced (PICK_REFUSALS, the message filled
    with the refusal's detail: of a path that is not UTF-8, the bytes that are not replaced)."""
    match result:
        case Picked():
            return _picked_body(result)
        case PickedElement():
            return _element_body(result)
        case PickedRegion():
            return _region_body(result)
        case GeneratedFile(suffix=suffix):
            return _pick_refusal(result, suffix)
        case SynctexOutside(path=path) | SourceUnreadable(path=path) | SourceNotNamed(path=path):
            return _pick_refusal(result, str(path).encode("utf-8", "surrogateescape").decode("utf-8", "replace"))
        case NoSourceHere() | GeneratedCode() | GeneratedGlossary() | GeneratedIndex():
            return _pick_refusal(result)


def _pick_refusal(refusal: PickRefusal, *detail: object) -> Body:
    """The 200 body of a pick refusal: its message from PICK_REFUSALS filled with detail, and its reason."""
    message, reason = PICK_REFUSALS[type(refusal)]
    return {"error": message % detail, "reason": reason}


def _picked_body(p: Picked) -> Body:
    """The body of a traced selection, keys in the order the agent contract has always had them - with the mark's
    pieces added to the one rung the body names its default level (_levels_with_boxes) - and last src_mtime, the version
    of the file its line numbers were counted in."""
    t = p.traced
    return {
        "file": str(p.file),
        "name": p.file.name,
        "page": p.page,
        "lo": t.lo,
        "hi": t.hi,
        "raw_lo": t.raw_lo,
        "raw_hi": t.raw_hi,
        "kind": t.kind,
        "via": t.via,
        "score": None if t.score is None else round(t.score, 2),
        "warn": pick_warning(p),
        "n_lines": p.n_lines,
        "snippet": p.snippet,
        "frac": p.frac,
        "quote": p.quote,
        "levels": _levels_with_boxes(t.levels, t.default_level, p.boxes),
        "default_level": t.default_level,
        "overlaps": p.overlaps,
        "pdf_build": p.pdf_build,
        "src_mtime": p.src_mtime,
    }


def _levels_with_boxes(levels: list[Level], default: str, boxes: Sequence[MarkPiece]) -> list[Level]:
    """The range ladder a pick answers: the rungs as traced, the one named `default` carrying the mark's pieces as
    [{"page", "frac"}, ...].

    Only that rung gets them. A pick runs the forward pass for its default range alone, because each call costs a
    process (limn.pins.location.mark_boxes.FORWARD_LINES_MAX); the other rungs' pieces come from
    GET /api/snippet?levels=1&boxes=1, which the composer sends for each range it settles on
    (limn.pins.location.range.snippet_api, snippet above). The rung
    is copied rather than written into: the list belongs to the resolver's Traced, and turning a body is not permission
    to change the value it was given. With no pieces the key is left out rather than answered empty, so a client reads
    "no mark for this range" and not "a mark of no pieces", and there is then nothing to copy."""
    if not boxes:
        return levels
    pieces = mark_wire(boxes)
    return [{**level, "boxes": pieces} if level["level"] == default else level for level in levels]


def pick_warning(p: Picked) -> str:
    """A traced selection's `warn`: the stale-PDF sentence first, then a weak match or the two paths disagreeing, then
    a running LaTeX build - the sentences that apply, joined by one space; "" when none does."""
    t = p.traced
    warn = ""
    if t.weak and t.score is not None:
        warn = PICK_WARNINGS["weak"] % (t.score * 100)
    elif t.split is not None:
        warn = PICK_WARNINGS["split"] % t.split
    if p.stale:
        warn = PICK_WARNINGS["stale"] + (" " + warn if warn else "")
    if p.building:
        warn = (warn + " " if warn else "") + PICK_WARNINGS["building"]
    return warn


def _element_body(p: PickedElement) -> Body:
    """The body of a drag traced through a figure's map: the traced-selection body's keys in their contract order -
    the default rung's lines, via "map", the element's kind and name - then el and path_names, the name the map gives
    each id of el.path (label, else part, else "") (docs/handbook/api.md §그림 문서의 pick·핀), then fill (how much of
    the element the drag covers, rounded like score), rival (another candidate covers the drag nearly as much as the
    element) and src_mtime (the version of the script its lines are numbered in). The score is rounded to two decimals
    like a traced selection's: full containment computes a cover a hair under 1.0. Only the body is rounded -
    element_warning still tests the unrounded score against WEAK_SCORE."""
    first = p.rungs[0]
    return {
        "file": str(p.file),
        "name": p.file.name,
        "page": p.page,
        "lo": first.lo,
        "hi": first.hi,
        "raw_lo": first.lo,
        "raw_hi": first.hi,
        "kind": p.kind,
        "via": "map",
        "score": round(p.score, 2),
        "warn": element_warning(p),
        "n_lines": p.n_lines,
        "snippet": first.snippet,
        "frac": p.frac,
        "quote": p.quote,
        "levels": [_rung_level(r) for r in p.rungs],
        "default_level": first.level,
        "overlaps": p.overlaps,
        "pdf_build": p.pdf_build,
        "el": p.el.to_record(),
        "path_names": list(p.path_names),
        "fill": round(p.fill, 2),
        "rival": p.rival,
        "src_mtime": p.src_mtime,
    }


def _rung_level(r: Rung) -> dict[str, object]:
    """One levels entry of a map pick, keys in the contract's order (docs/handbook/api.md §그림 문서의 pick·핀): level, lo,
    hi, n, label, snippet, then its el, then merged when outer rungs had the same lines."""
    out: dict[str, object] = {
        "level": r.level,
        "lo": r.lo,
        "hi": r.hi,
        "n": r.hi - r.lo + 1,
        "label": r.label,
        "snippet": r.snippet,
        "el": r.el.to_record(),
    }
    if r.merged:
        out["merged"] = list(r.merged)
    return out


def element_warning(p: PickedElement) -> str:
    """A map pick's warn: the weak-match sentence when the chosen element holds less than WEAK_SCORE of the drag, then
    the redraw sentence while the pages are being redrawn; "" when neither applies."""
    warn = PICK_WARNINGS["weak"] % (p.score * 100) if p.score < WEAK_SCORE else ""
    if p.redrawing:
        warn = (warn + " " if warn else "") + PICK_WARNINGS["redrawing"]
    return warn


def _region_body(r: PickedRegion) -> Body:
    """The body of a selection answered as a region - a view-only document's, or a figure's that fell back - keys in
    the order the agent contract has always had them. A figure's fallback leads the warn with its reason's sentence
    and adds el, the element it chose, and path_names, the names of its path, after the contract keys."""
    warn = PICK_WARNINGS[r.fallback] if r.fallback is not None else ""
    if r.blank:
        warn = (warn + " " if warn else "") + PICK_WARNINGS["blank"]
    if r.redrawing:
        warn = (warn + " " if warn else "") + PICK_WARNINGS["redrawing"]
    body: Body = {
        "doc": r.doc,
        "kind": "region",
        "view_only": True,
        "page": r.page,
        "frac": r.frac,
        "pdf": r.pdf,
        "name": r.name,
        "quote": r.quote,
        "n_chars": r.n_chars,
        "warn": warn,
        "overlaps": [],
        "pdf_build": r.pdf_build,
    }
    if r.el is not None:
        body["el"] = r.el.to_record()
        body["path_names"] = list(r.path_names)
    return body
