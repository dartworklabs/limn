"""Run-bound reads behind the pin JSON routes."""

import json
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from limn.pins.listing import projection as view
from limn.pins.location.estimation import EstContext
from limn.pins.model import Pin, PinNotFound, Record
from limn.pins.needs import BoxesFor, FollowElement
from limn.pins.retention import expires_ts, unexpired, without_live_shadows
from limn.pins.store import PinReader

Json = dict[str, object]


class Places(Protocol):
    """One computation's answers about where the pins' files are (the composition root's PinPlaces): each file is
    judged once for all of them, so one listing takes one value and drops it when it has answered."""

    def public(self, record: Record, /) -> Json:
        """One record with its current file path exposed to the API, and its suggestion's state when it has one."""
        ...

    def shown(self, record: Record, /) -> view.Shown:
        """What public() finds out about one record now, without making its copy."""
        ...

    def public_trashed(self, record: Record, /) -> Json:
        """One Trash entry's record with its current file path exposed to the API: no computed pin field."""
        ...

    def overlaps_by_id(self, pins: Sequence[Pin]) -> dict[int, list[Json]]:
        """Overlap relationships computed over all live pins."""
        ...

    def est_context(self, key: str, /) -> EstContext | None:
        """Current build facts for one document."""
        ...

    def superseded_by_id(self, pins: Sequence[Pin]) -> dict[int, int]:
        """Which verdict pins a newer verdict pin supersedes, computed over all live pins."""
        ...


class ListingDeps(Protocol):
    """Only the run-specific facts that JSON pin views need."""

    def pin_reader(self) -> PinReader:
        """The run's pin store and lock."""
        ...

    def snapshot_pins(self) -> list[Pin]:
        """Live pins at their saved positions and revisions."""
        ...

    def places(self) -> Places:
        """A fresh view of where the pins' files are, for one listing."""
        ...

    def pin_doc_key(self, record: Record, /) -> str:
        """The document that owns one pin."""
        ...

    def doc_est_context(self, key: str) -> EstContext | None:
        """Current build facts for one document."""
        ...

    def element_follower(self, key: str) -> FollowElement | None:
        """The loadable map of the build on screen of the figure document key names, or None."""
        ...

    def line_boxes(self, key: str, by: float | None) -> BoxesFor | None:
        """Where a line range of the document key names prints on the build it has on screen, or None. After by, a
        time.monotonic(), a range that is not known yet gets no pieces and is measured afterwards."""
        ...

    def pair_placer(self, key: str) -> view.PairPlacer | None:
        """Where the line pins of the document key names stand in its translation pair's other document, or None."""
        ...


# Seconds one list spends on boxes no answer of this run knows yet, over all its documents. The viewer gives a read
# eight seconds (API_WAIT.READ, js/platform/api.ts) and has nothing to show when they pass, so the list must be out
# before that, with room for the rest of its work and the way to the browser.
MARKS_WAIT_S = 5.0

# The most characters of JSON text one KeptTexts keeps: about seven thousand pins. The pins past it are written anew for
# every list, as all were before anything was kept.
KEPT_TEXT_CHARS = 8 * 1024 * 1024


class KeptTexts:
    """The JSON text of each pin as the run's latest list gave it, for limn.pins.listing.projection.listed_text(),
    which says when one may be used again. Holds the pins of the latest read alone, up to `limit` characters of text,
    in memory. Threads share it without waiting: a generation is never changed after it is published."""

    def __init__(self, limit: int = KEPT_TEXT_CHARS) -> None:
        """Nothing kept yet."""
        self._limit: int = limit
        self._held: Mapping[int, view.KeptText] = {}

    def held(self) -> Mapping[int, view.KeptText]:
        """The texts kept now by id() of their pin, which each of them keeps alive. Not to be changed."""
        return self._held

    def keep(self, pins: Sequence[Pin], made: Sequence[view.KeptText]) -> None:
        """Keep the texts just made and, of those kept before, the ones of the other pins of this read: a list of one
        document or of the open pins leaves the rest for the next whole one."""
        old, new = self._held, {id(kept.pin): kept for kept in made}
        chosen: dict[int, view.KeptText] = {}
        chars = 0
        for pin in pins:
            kept = new.get(id(pin)) or old.get(id(pin))
            if kept is None:
                continue
            chars += len(kept.text)
            if chars > self._limit:
                break
            chosen[id(pin)] = kept
        self._held = chosen


@dataclass(frozen=True)
class PinListing:
    """JSON pin and Trash reads bound to one server run, with the run's kept list texts."""

    deps: ListingDeps
    trash_days: int
    kept: KeptTexts = field(default_factory=KeptTexts)

    def pins_payload(self, pins: Sequence[Pin], allp: bool) -> list[Json]:
        """The list with overlap, estimation, figure element positions, line marks and translation pair places (each
        only where a pin's anchor still stands on its lines) and verdict supersession computed over the full live set."""
        return self._views(pins, pins, allp, MARKS_WAIT_S)

    def _views(self, pins: Sequence[Pin], asked: Sequence[Pin], allp: bool, marks_wait: float | None) -> list[Json]:
        """The pins of asked as GET /api/pins lists them (the open ones, every one when allp), in asked's order.

        pins is the full live set: a pin's overlaps and a verdict pin's supersession are relations to every other
        live pin, so both are computed over all of pins whatever is asked. asked is the part of that set to
        answer; everything a record carries beyond those two relations - how it is shown, its estimate, its
        element's position, where its lines print - is computed for the pins of asked alone, and each of them
        reads only that pin and its own document's facts. So a pin's answer does not depend on which other
        pins are asked, and answering one pin costs one pin's work on top of the two relations. Where a file
        is is judged once per file for the whole call (one Places value).

        Boxes nobody measured yet are waited for marks_wait seconds together (None: until all are known); the pins
        left over are answered without the key, as pins whose boxes cannot be told are, and the token of the light
        poll changes when all are known."""
        places = self.deps.places()
        by = None if marks_wait is None else time.monotonic() + marks_wait
        return view.pins_payload(
            asked,
            allp,
            places.overlaps_by_id(pins),
            places.public,
            self.deps.pin_doc_key,
            self.deps.doc_est_context,
            time.time(),
            self.deps.element_follower,
            places.superseded_by_id(pins),
            lambda key: self.deps.line_boxes(key, by),
            self.deps.pair_placer,
        )

    def list_payload(self, allp: bool, doc_key: str | None = None) -> list[Json]:
        """Read live pins and list them, the pins of one document alone when doc_key names it. The overlaps and
        supersessions are still those over every live pin; only the listed document's records are computed."""
        pins = self.deps.snapshot_pins()
        return self._views(pins, self._of_document(pins, doc_key), allp, MARKS_WAIT_S)

    def _of_document(self, pins: Sequence[Pin], doc_key: str | None) -> Sequence[Pin]:
        """The pins of one document, or all of them for None."""
        return pins if doc_key is None else [pin for pin in pins if self.deps.pin_doc_key(pin.record) == doc_key]

    def list_body(self, allp: bool, doc_key: str | None = None) -> bytes:
        """list_payload() as the JSON body json_reply() makes of it, byte for byte, without writing again the records
        that would be the same (limn.pins.listing.projection.listed_text)."""
        pins, places = self.deps.snapshot_pins(), self.deps.places()
        by = time.monotonic() + MARKS_WAIT_S
        made = view.listed_text(
            self._of_document(pins, doc_key),
            allp,
            places.overlaps_by_id(pins),
            places.shown,
            self.deps.pin_doc_key,
            places.est_context,
            time.time(),
            self.deps.element_follower,
            places.superseded_by_id(pins),
            lambda key: self.deps.line_boxes(key, by),
            self.deps.pair_placer,
            self.kept.held(),
            lambda record: json.dumps(record, ensure_ascii=False),
        )
        self.kept.keep(pins, made)
        return ("[" + ", ".join([kept.text for kept in made]) + "]").encode()

    def pin_payload(self, pid: int) -> Json | PinNotFound:
        """One pin as the full list renders it, or its named miss: the first listed record whose shown id is pid.
        Only pins stored under that id are computed; a shown id is the stored one or, for a number the wire
        cannot carry, null, so no other record could match. Its boxes are waited for: they are one range's."""
        pins = self.deps.snapshot_pins()
        asked = [pin for pin in pins if pin.core.id == pid]
        rec = next((r for r in self._views(pins, asked, True, None) if r["id"] == pid), None)
        return PinNotFound(pid) if rec is None else rec

    def dropped_payload(self, now: float | None = None) -> list[Json]:
        """Visible Trash entries from one locked read of live and dropped files."""
        store = self.deps.pin_reader()
        with store.lock:
            pins = store.read_pins()[0]
            entries = store.read_dropped()[0]
        visible = without_live_shadows(entries, pins)
        return view.dropped_payload(
            unexpired(visible, self.trash_days, time.time() if now is None else now),
            self.deps.places().public_trashed,
            lambda entry: expires_ts(entry, self.trash_days),
        )
