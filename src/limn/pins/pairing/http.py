"""The bodies of the translation pair routes (spec §8). What a place says as JSON is limn.pins.pairing.place_answer's."""

from typing import Protocol

from limn.pins.pairing.model import BlockCounts
from limn.runtime.documents import Doc
from limn.web.errors import HTTPError

NO_PAIR = "이 문서는 번역 짝에 들지 않았습니다: %s"


class PairFacts(Protocol):
    """What the pair routes ask of the run's pair service (limn.pins.pairing.service.PairService)."""

    def brief(self, doc_key: str) -> dict[str, object] | None:
        """The pair facts of the document keyed doc_key, or None when it is in no pair."""
        ...

    def blocks(self, doc_key: str) -> BlockCounts | None:
        """How many bundles of each level the pair's alignment holds, or None when the document is in no pair."""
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
