"""The bodies of the translation pair routes (spec §8). What a place says as JSON is limn.pins.pairing.place_answer's."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from limn.pins.location.input import parse_source_range
from limn.pins.pairing.model import (
    BlockCounts,
    FileNotInDoc,
    FileRel,
    LineNo,
    LineRequest,
    LinkRequest,
    PairPage,
    PlaceFound,
    PlaceNone,
    PlaceOutcome,
    PointRequest,
)
from limn.pins.pairing.place_answer import lag_row_wire, place_answer
from limn.pins.pairing.service import (
    LinkOutcome,
    LinkSet,
    LinkSetMdNotWritten,
    LinkStateUnreadable,
    PairDocs,
    PairView,
)
from limn.platform.files import ManuscriptFile
from limn.runtime.documents import Doc
from limn.web.answers import accepted
from limn.web.errors import HTTPError, InputRejected
from limn.web.parse import PDF_BUILD_REFUSAL, DocumentFacts, query_first, source_file

NO_PAIR = "이 문서는 번역 짝에 들지 않았습니다: %s"
PAIR_STATE_UNREADABLE = (
    "번역 짝의 연결 상태 파일(pairs.json)을 열 수 없습니다 — 서버 로그를 확인하세요. 아무것도 바꾸지 않았습니다."
)
FILE_NOT_IN_DOC = "이 문서가 읽는 파일이 아닙니다: %s"
PINS_MD_NOT_WRITTEN = (
    "연결 값은 바뀌었지만 pins.md 를 쓰지 못했습니다 — 화면과 GET /pins.md 는 새 값을 보이고, 디스크의 pins.md 는 "
    "다음 유지 실행이 고칩니다. 서버 로그를 확인하세요."
)


class PairFacts(Protocol):
    """What the pair routes ask of the run's pair service (limn.pins.pairing.service.PairService)."""

    def pair_view(self, doc_key: str) -> PairView | None:
        """The pair facts and the bundle counts of one alignment, or None when the document is in no pair."""
        ...


class PairLinks(Protocol):
    """What POST /api/pair-link asks of the run's pair service (limn.pins.pairing.service.PairService)."""

    def pair_for(self, doc_key: str) -> PairDocs | None:
        """The pair the document keyed doc_key is a side of, or None."""
        ...

    def set_link(self, pair: PairDocs, linked: bool, authority: object, doc: Doc) -> LinkOutcome:
        """Switch the pair's link and answer the outcome."""
        ...


class PairPlaces(Protocol):
    """What GET /api/pair-place asks of the run's pair service (limn.pins.pairing.service.PairService)."""

    def pair_for(self, doc_key: str) -> PairDocs | None:
        """The pair the document keyed doc_key is a side of, or None."""
        ...

    def place(self, pair: PairDocs, doc: Doc, request: PointRequest | LineRequest) -> PlaceOutcome:
        """Where the request lies in the other document of the pair."""
        ...


@dataclass(frozen=True)
class DocumentPlaceFacts:
    """limn.pins.pairing.input.PlaceFacts over a document's facts (limn.web.parse.DocumentFacts): its builds' page
    sizes and its manuscript lines, checked as a pick and a snippet check them."""

    facts: DocumentFacts

    def build_pages(self, build: str | None) -> Sequence[tuple[float, float]] | InputRejected | None:
        """The page sizes of build (None: the build on screen), bad_pdf_build for a value no page directory has as
        its name, None for a page directory that is gone."""
        if build is not None and not self.facts.valid_build_name(build):
            return InputRejected(PDF_BUILD_REFUSAL, "bad_pdf_build")
        found = self.facts.pick_pages(build)
        return None if found is None else found[1]

    def lines(self, q: Mapping[str, list[str]]) -> LineRequest | InputRejected:
        """q's file, lo and hi checked as GET /api/snippet checks them (a refusal is raised as its 400), the file
        named by its path below the manuscript root. A file that cannot be read as text has no lines to check the
        range against: its range is taken as asked (_unreadable), so the place answers source_unreadable (spec §4)
        rather than 400 range_outside_file."""
        try:
            found = accepted(parse_source_range(q, self.facts))
        except HTTPError as refused:
            unread = self._unreadable(q) if refused.body.get("reason") == "range_outside_file" else None
            if unread is None:
                raise
            return unread
        return LineRequest(
            FileRel(found.file.relative_to(self.facts.root).as_posix()), LineNo(found.lo), LineNo(found.hi)
        )

    def _unreadable(self, q: Mapping[str, list[str]]) -> LineRequest | None:
        """The line request of q when its file is not empty yet gives no lines (it cannot be read as UTF-8 text) and
        1 <= lo <= hi; None otherwise - a readable file whose range is outside it is refused as before."""
        file = source_file(query_first(q, "file", ""), self.facts.root, self.facts.state)
        match file:
            case InputRejected():
                return None
            case ManuscriptFile():
                pass
        identity = file.identity()
        if identity is None or identity.size == 0 or self.facts.lines(file):
            return None
        try:
            lo, hi = int(query_first(q, "lo", "") or ""), int(query_first(q, "hi", "") or "")
        except ValueError:
            return None
        if not 1 <= lo <= hi:
            return None
        return LineRequest(FileRel(file.path.relative_to(self.facts.root).as_posix()), LineNo(lo), LineNo(hi))


def blocks_wire(counts: BlockCounts) -> dict[str, object]:
    """The bundle counts by level: {"block", "group", "section"}."""
    return {"block": counts.block, "group": counts.group, "section": counts.section}


def pair(service: PairFacts, doc: Doc, page: PairPage) -> dict[str, object]:
    """GET /api/pair for doc: its pair's facts as the document entries carry them (brief), the alignment's bundle
    counts by level (blocks) and the lag list - lag_state, lag_n (a number only when ready), lag_error (null unless
    unavailable) and the rows of page, from its offset at most its limit of them (lag), then the offset and the next
    page's offset (null when there is no more) - all of one alignment (pair_view); 404 no_pair when doc is in no
    pair."""
    view = service.pair_view(doc.key)
    if view is None:
        raise HTTPError(404, NO_PAIR % doc.key, reason="no_pair")
    rows, end = view.lag.rows, page.offset + page.limit
    return {
        "pair": view.brief,
        "blocks": blocks_wire(view.blocks),
        "lag_state": view.lag.state,
        "lag_n": len(rows) if view.lag.state == "ready" else None,
        "lag_error": view.lag.error,
        "lag": [lag_row_wire(row) for row in rows[page.offset : end]],
        "offset": page.offset,
        "next_offset": end if end < len(rows) else None,
    }


def pair_link(service: PairLinks, doc: Doc, request: LinkRequest, authority: object) -> dict[str, object]:
    """POST /api/pair-link for doc: the changed pair's brief (as the document entries carry it); 404 no_pair for a
    document in no pair; 503 pair_state_unreadable when pairs.json cannot be opened (nothing written); 500
    pins_md_not_written when the value was switched but pins.md was not replaced - the service logged the system's
    text, which never goes into the answer."""
    pair = service.pair_for(doc.key)
    if pair is None:
        raise HTTPError(404, NO_PAIR % doc.key, reason="no_pair")
    match service.set_link(pair, request.linked, authority, doc):
        case LinkSet(brief=brief):
            return brief
        case LinkStateUnreadable():
            raise HTTPError(503, PAIR_STATE_UNREADABLE, reason="pair_state_unreadable")
        case LinkSetMdNotWritten():
            raise HTTPError(500, PINS_MD_NOT_WRITTEN, reason="pins_md_not_written")


def place(service: PairPlaces, doc: Doc, request: PointRequest | LineRequest) -> dict[str, object]:
    """GET /api/pair-place for doc: the place's 200 body (limn.pins.pairing.place_answer.place_answer) - a place, or
    level none and why; 404 no_pair for a document in no pair; 400 file_not_in_doc for a line request on a file the
    document, read to its end, does not read."""
    pair = service.pair_for(doc.key)
    if pair is None:
        raise HTTPError(404, NO_PAIR % doc.key, reason="no_pair")
    match service.place(pair, doc, request):
        case FileNotInDoc(file=file):
            raise HTTPError(400, FILE_NOT_IN_DOC % file, reason="file_not_in_doc")
        case PlaceFound() | PlaceNone() as answer:
            return place_answer(answer)
