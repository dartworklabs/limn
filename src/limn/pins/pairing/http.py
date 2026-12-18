"""The bodies of the translation pair routes (spec §8). What a place says as JSON is limn.pins.pairing.place_answer's."""

from typing import Protocol

from limn.pins.pairing.model import BlockCounts, LinkRequest
from limn.pins.pairing.service import LinkOutcome, LinkSet, LinkSetMdNotWritten, LinkStateUnreadable, PairDocs
from limn.runtime.documents import Doc
from limn.web.errors import HTTPError

NO_PAIR = "이 문서는 번역 짝에 들지 않았습니다: %s"
PAIR_STATE_UNREADABLE = (
    "번역 짝의 연결 상태 파일(pairs.json)을 열 수 없습니다 — 서버 로그를 확인하세요. 아무것도 바꾸지 않았습니다."
)
PINS_MD_NOT_WRITTEN = (
    "연결 값은 바뀌었지만 pins.md 를 쓰지 못했습니다 — 화면과 GET /pins.md 는 새 값을 보이고, 디스크의 pins.md 는 "
    "다음 유지 실행이 고칩니다. 서버 로그를 확인하세요."
)


class PairFacts(Protocol):
    """What the pair routes ask of the run's pair service (limn.pins.pairing.service.PairService)."""

    def brief(self, doc_key: str) -> dict[str, object] | None:
        """The pair facts of the document keyed doc_key, or None when it is in no pair."""
        ...

    def blocks(self, doc_key: str) -> BlockCounts | None:
        """How many bundles of each level the pair's alignment holds, or None when the document is in no pair."""
        ...


class PairLinks(Protocol):
    """What POST /api/pair-link asks of the run's pair service (limn.pins.pairing.service.PairService)."""

    def pair_for(self, doc_key: str) -> PairDocs | None:
        """The pair the document keyed doc_key is a side of, or None."""
        ...

    def set_link(self, pair: PairDocs, linked: bool, authority: object, doc: Doc) -> LinkOutcome:
        """Switch the pair's link and answer the outcome."""
        ...


def blocks_wire(counts: BlockCounts) -> dict[str, object]:
    """The bundle counts by level: {"block", "group", "section"}."""
    return {"block": counts.block, "group": counts.group, "section": counts.section}


def pair(service: PairFacts, doc: Doc) -> dict[str, object]:
    """GET /api/pair for doc: its pair's facts as the document entries carry them (brief) and the alignment's bundle
    counts by level (blocks), or 404 no_pair when doc is in no pair."""
    brief, counts = service.brief(doc.key), service.blocks(doc.key)
    if brief is None or counts is None:
        raise HTTPError(404, NO_PAIR % doc.key, reason="no_pair")
    return {"pair": brief, "blocks": blocks_wire(counts)}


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
