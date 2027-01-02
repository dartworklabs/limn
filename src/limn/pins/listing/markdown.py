"""Assemble the run-specific facts that the pure pins.md renderer consumes."""

import dataclasses
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

from limn.pins.element import element_of
from limn.pins.listing.projection import Overlaps, followed_element, suggest_view
from limn.pins.listing.render import (
    DocHeading,
    PinFacts,
    PinsMdInput,
    pins_md_text as render_pins_md_text,
    rel_badge,
    requester_of,
)
from limn.pins.location.lookup import PinLocation, doc_scope
from limn.pins.mentions import addressed_to, fyi_mentions_to, thread_round
from limn.pins.model import DonePin, OpenPin, Pin, Record, is_region_pin, state_of
from limn.pins.needs import BuildAnswers, FollowElement
from limn.pins.pairing.model import LinkFile, PairsMd
from limn.pins.suggestion import SuggestState, suggestion_of
from limn.pins.thread import pin_reopened_in_round
from limn.platform.files import tex_lines
from limn.platform.values import is_int
from limn.runtime.config import RunConfig
from limn.runtime.documents import Doc, doc_by_key
from limn.security.access import IdentitySource, Principal, file_present, home_or_none
from limn.security.guidance import shell_path

Json = dict[str, object]


class Places(Protocol):
    """One computation's answers about where the pins' files are (the composition root's PinPlaces): each file is
    judged once for all of them, so one rendering takes one value and drops it when the text is made."""

    def overlaps_by_id(self, pins: Sequence[Pin]) -> Overlaps:
        """The overlap relationships for the full live set."""
        ...

    def superseded_by_id(self, pins: Sequence[Pin]) -> dict[int, int]:
        """Which verdict pins a newer verdict pin supersedes, computed over all live pins."""
        ...

    def pin_location(self, r: Record, /) -> PinLocation | None:
        """Where this pin's source file lives under the manuscript root now."""
        ...


class MarkdownDeps(Protocol):
    """The run-specific facts and lookups needed to render pins.md."""

    docs: list[Doc]

    @property
    def C(self) -> RunConfig:
        """Read the run settings used for this rendering."""
        ...

    def snapshot_pins(self) -> list[Pin]:
        """The live pins at their saved positions and revisions."""
        ...

    def places(self) -> Places:
        """A fresh view of where the pins' files are, for one rendering."""
        ...

    def pin_doc_key(self, r: Record, /) -> str:
        """The document that owns this pin."""
        ...

    def element_follower(self, key: str) -> FollowElement | None:
        """The loadable map of the build on screen of the figure document key names, or None."""
        ...

    def pair_facts(self, pins: Sequence[Pin], links: LinkFile | None) -> PairsMd | None:
        """What pins.md says of the translation pairs for pins (limn.pins.pairing.service.PairService.md_facts), the
        link read now or taken from links; None when no pair is declared."""
        ...


@dataclass
class PinMarkdown:
    """One run's pins.md input assembly and rendering. builds is the run's injected build query bundle, which answers
    each document's heading stamps; it is required, since this module makes none. identity_source names where a
    principal's identity came from (limn.security.access.identity_source bound to the instance's identity provider), for
    GET /pins.md's requester line."""

    deps: MarkdownDeps
    known_people: Callable[[Sequence[Pin] | None], Mapping[str, Record]]
    builds: BuildAnswers
    identity_source: Callable[[Principal], IdentitySource]

    def current_text(self, base: str, principal: Principal) -> str:
        """GET /pins.md after its shared guards: the current pins rendered with the request's base, the requester line
        naming principal - its actor, role and identity source. Only this path takes a principal; pins_md_text, which
        the store renders to disk with, has none, so no request's identity can reach the file every reader on the
        machine shares."""
        page = self.pins_md_input(self.deps.snapshot_pins(), base=base)
        requester = requester_of(principal.actor, principal.role, self.identity_source(principal))
        return render_pins_md_text(dataclasses.replace(page, requester=requester))

    def pins_md_text(self, pins: Sequence[Pin], base: str | None = None, links: LinkFile | None = None) -> str:
        """pins.md's text for pins: limn.pins.listing.render.pins_md_text over pins_md_input(pins, base, links). The store renders with
        this after every write (base None: the file on disk) and GET /pins.md with the request's base; a link switch
        passes the link file about to be written (links)."""
        return render_pins_md_text(self.pins_md_input(pins, base, links))

    def pins_md_input(self, pins: Sequence[Pin], base: str | None = None, links: LinkFile | None = None) -> PinsMdInput:
        """Everything one rendering of pins.md reads, gathered at the edge: this application's run settings, the documents and their
        build stamps, the clock, this machine's token file, people.json, and per pin what the overlap, @-tag, thread and
        file-location rules decide. base is GET /pins.md's request base, None for the file written to disk.

        The rules a pin's row follows are the overlap, @-tag, thread, file-location and figure-element ones - a figure
        pin's element is followed on its document's current map, read at most once per document per call (through
        the run's map cache, as GET /api/pins does), and its shared part is given the document's folder to be
        placed under as text.

        An open pin with a suggested edit is measured against its lines now (suggest_view), so its marker and its
        `## 제안 문안` block say whether the text may go in. An open verdict pin that a newer verdict pin supersedes
        (the supersessions over every live pin, closed ones included) is given that pin's number, so its row says so.
        Where a pin's file is is judged once per file for the whole rendering (one Places value).

        Reads files (people.json, the build stamps, whether the token file exists, the source file of each open
        one-line pin that carries a quote and of each open pin that carries a suggestion - each file read at most
        once per call - and each figure document's current map) but writes nothing. The translation pairs' facts
        (pair_facts) come from the link file - read now, or links when given - and from remembered alignments only:
        no manuscript file is read for them."""
        rows = [pin.record for pin in pins]
        places = self.deps.places()
        rel = places.overlaps_by_id(pins)
        superseded = places.superseded_by_id(pins)
        by_id = {pin.core.pid: r for pin, r in zip(pins, rows, strict=True)}
        sources: dict[Path, list[str]] = {}
        maps: dict[str, FollowElement | None] = {}
        facts: dict[int, PinFacts] = {}
        for row, pin in enumerate(pins):
            r, pid = pin.record, pin.core.pid
            if state_of(r) is DonePin:
                continue
            location, line_len = self._location_and_line_len(pin, sources, places)
            doc_key = self.deps.pin_doc_key(r)
            el_sync, impl_scope = self._element_facts(r, doc_key, maps)
            facts[row] = PinFacts(
                doc_key=doc_key,
                location=location,
                line_len=line_len,
                badge=rel_badge(rel.get(pid, []), by_id, r),
                reopened=pin_reopened_in_round(pin.core.thread),
                addressed=tuple(addressed_to(pin)),
                fyi=tuple(fyi_mentions_to(pin)),
                round=tuple(thread_round(pin.core.thread)),
                el_sync=el_sync,
                impl_scope=impl_scope,
                suggest_state=self._suggest_state(pin, sources, places),
                superseded_by=superseded.get(pid),
            )
        docs = tuple(
            DocHeading(
                d.key,
                d.name,
                d.rel_path(),
                view_only=d.view_only,
                builds_from_source=d.builds_from_source,
                head=self.builds.heading(d).head,
                built_at=self.builds.heading(d).built_at,
                has_element_map=d.has_element_map,
                renders_in_browser=d.renders_in_browser,
                numbers_paragraphs=d.numbers_paragraphs,
                text_lines=d.kind == "text",  # the title reports the document's form (domain.md §문서 종류와 능력)
            )
            for d in self.deps.docs
        )
        return PinsMdInput(
            rows=rows,
            facts=facts,
            base=base,
            port=self.deps.C.port,
            root=self.deps.C.base,
            manuscript=str(self.deps.C.src),
            label=self.deps.C.label,
            repo=self.deps.C.repo,
            docs=docs,
            people=self.known_people(pins),
            now=time.time(),
            updated=datetime.now().astimezone().strftime("%Y-%m-%d %H:%M"),
            token_file=self.existing_token_file_shown(self.deps.C.access.agent_token_file),
            pairs=self.deps.pair_facts(pins, links),
        )

    def _element_facts(
        self, r: Record, doc_key: str, maps: dict[str, FollowElement | None]
    ) -> tuple[str | None, str | None]:
        """A figure pin's facts for its row: el_sync on its document's current map (asked at most once per document per
        render, kept in maps) and impl_scope, the folder of its document relative to --manuscript (doc_scope) when the
        element has a shared part - None when it has none, or when its document is no longer served or is no longer a
        figure document (not doc.has_element_map: the key was reconfigured, so the folder means nothing for an element).
        The edge only passes the folder; whether and how the shared part's file is printed is the renderer's rule
        (limn.pins.listing.render.shared_part_md). Nothing is opened. (None, None) for a pin without a well-formed el.
        Total: a hostile stored el gives facts, never an error."""
        el = element_of(r.get("el"))
        if el is None:
            return None, None
        if doc_key not in maps:
            maps[doc_key] = self.deps.element_follower(doc_key)
        now = followed_element(r, maps[doc_key])
        sync = None if now is None else now.sync
        doc = doc_by_key(self.deps.docs, doc_key)
        if el.impl is None or doc is None or not doc.has_element_map:
            return sync, None
        return sync, doc_scope(doc, self.deps.C.src)

    def _suggest_state(self, pin: Pin, sources: dict[Path, list[str]], places: Places) -> SuggestState | None:
        """An open pin's suggested edit measured against its lines now (limn.pins.listing.projection.suggest_view),
        reading its file - where places finds it - through the checked handle at most once per render (sources) and
        never outside the tree;
        None for a pin without one, and for one awaiting review - pins.md does not list its suggestion."""
        r = pin.record
        if state_of(r) is not OpenPin or suggestion_of(r.get("suggest")) is None:
            return None
        loc = places.pin_location(r)
        if loc is None:
            return suggest_view(r, None)
        if loc.path not in sources:
            sources[loc.path] = tex_lines(loc.source)
        return suggest_view(r, sources[loc.path])

    def _location_and_line_len(
        self, pin: Pin, sources: dict[Path, list[str]], places: Places
    ) -> tuple[str, int | None]:
        """The pin's current display path, where places finds its file, and quoted line length, reading each source
        path at most once."""
        r = pin.record
        if is_region_pin(r):
            return "", None
        loc = places.pin_location(r)
        location = loc.rel if loc is not None else (Path(str(r.get("file", ""))).name or str(r.get("name") or ""))
        lo, hi = r.get("lo"), r.get("hi")
        if not (
            loc is not None and state_of(r) is OpenPin and r.get("quote") and is_int(lo) and is_int(hi) and lo == hi
        ):
            return location, None
        if loc.path not in sources:  # outside the tree (loc None) is never read
            sources[loc.path] = tex_lines(loc.source)
        lines = sources[loc.path]
        return location, len(lines[lo - 1]) if 1 <= lo <= len(lines) else None

    def existing_token_file_shown(self, f: Path | None) -> str | None:
        """The shell path of token file f when it exists, else None - the edge half of
        limn.pins.listing.render.token_guidance_line(): one stat per render, never a read of the file."""
        return shell_path(f, home_or_none()) if file_present(f) else None
