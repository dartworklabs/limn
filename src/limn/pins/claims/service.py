"""Claim and unclaim transactions for the in-progress marker."""

from collections.abc import Callable
from dataclasses import dataclass

from limn.pins.claims.rules import ClaimClosedPin, ClaimedByOther, ClaimRequest, NotClaimed, claim, unclaim
from limn.pins.context import PinContext, load_pin, typed_actor
from limn.pins.guard_rules import BaseRevision, StaleRevision
from limn.pins.location.estimation import epoch
from limn.pins.model import DonePin, OpenPin, Pin, PinNotFound, ReviewPin
from limn.pins.pages import keep_pages
from limn.security.access import PostAuthority, require_authority


@dataclass(frozen=True)
class PinClaims:
    """The claim routes bound to one application's pin context factory."""

    context: Callable[[], PinContext]

    def claim_pin(
        self,
        pid: int,
        actor: PostAuthority,
        ttl_min: int,
        eta_min: int | None = None,
        base_rev: BaseRevision | None = None,
    ) -> OpenPin | StaleRevision | ClaimClosedPin | ClaimedByOther | PinNotFound:
        """Place or extend the marker under the pin lock only if the optional base_rev still matches after resync.

        The rule is limn.pins.claims.rules.claim(): a closed pin or another identity's live claim is refused (409 over HTTP),
        the same identity extends. The context supplies epoch time for expiry and a separate display timestamp
        for the stored claim; each is read once when evaluating the request. A placed claim drops the page fields of a
        line pin on a document without pages (limn.pins.pages.keep_pages), as every write of a pin does.
        """
        ctx = self.context()
        require_authority(actor, ctx.authority_scope, "claim", pid)

        def fn(pins: list[Pin]) -> tuple[OpenPin | StaleRevision | ClaimClosedPin | ClaimedByOther | PinNotFound, bool]:
            """Claim the resynced pin for actor, leaving its current marker intact on conflict."""
            found = load_pin(pins, pid)
            if isinstance(found, PinNotFound):
                return found, False
            i, pin = found
            held = pin.claim if isinstance(pin, OpenPin) else None
            result = claim(
                pin,
                typed_actor(actor),
                ctx.epoch(),
                ctx.now(),
                ClaimRequest(ttl_min, eta_min, base_rev),
                epoch(held.at) if held is not None else None,
            )
            if isinstance(result, OpenPin):
                result = keep_pages(result, ctx.has_pages(result.record))
                pins[i] = result
                return result, True
            return result, False

        return ctx.store.transact(fn)[1]

    def unclaim_pin(self, pid: int, actor: PostAuthority) -> OpenPin | ReviewPin | DonePin | NotClaimed | PinNotFound:
        """Clear the in-progress marker, whoever asks (actor is not checked); written only when there was a claim, and
        then without the page fields of a line pin on a document without pages (limn.pins.pages.keep_pages)."""
        ctx = self.context()
        require_authority(actor, ctx.authority_scope, "unclaim", pid)

        def fn(pins: list[Pin]) -> tuple[OpenPin | NotClaimed | PinNotFound, bool]:
            """The transact() step: drop pin pid's claim fields, or NotClaimed with nothing written."""
            found = load_pin(pins, pid)
            if isinstance(found, PinNotFound):
                return found, False
            i, pin = found
            result = unclaim(pin)
            if isinstance(result, NotClaimed):
                return result, False
            result = keep_pages(result, ctx.has_pages(result.record))
            pins[i] = result
            return result, True

        return ctx.store.transact(fn)[1]
