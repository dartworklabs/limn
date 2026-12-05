"""Document claims (docs/adr/0058-document-claims.md): which Limn instance a repository says serves each document, and
what a start of this instance makes of that.

A repository declares, in `.limn/claims.json` at its root, the instance URL that serves each of its documents. An
instance is known by its address: the origins it is reached at (OwnAddresses). Each document this start would serve
gets one verdict: claimed by this instance, by another instance on this machine, by an instance elsewhere, or not
claimed at all. A start that would serve a document another instance claims is refused (blocking). Reading the file
is limn.administration.document_claims_service's, parsing it document_claims_parse's; this module only decides.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, NewType

from limn.platform.never import assert_never
from limn.platform.text import FreeText

Scheme = Literal["http", "https"]
Host = NewType("Host", str)  # a lower-case DNS name or IP address, without a trailing dot or brackets
Port = NewType("Port", int)  # 1-65535; the scheme's default when the URL names none
DocumentPath = NewType("DocumentPath", str)  # a document's path below the repository root, POSIX separators
DocumentKey = NewType("DocumentKey", str)  # the document's key in this start (main for a single document)
InstanceName = NewType("InstanceName", str)  # an instance's name in this machine's config folder


@dataclass(frozen=True)
class Origin:
    """Where an instance is reached: scheme, host and port. Two URLs name one instance when their origins are equal;
    the path and a trailing slash do not count."""

    scheme: Scheme
    host: Host
    port: Port


@dataclass(frozen=True)
class InstanceClaim:
    """One entry of the claims file: the instance at `origin` (named `label` for people, when given) serves
    `documents`."""

    origin: Origin
    label: FreeText | None
    documents: frozenset[DocumentPath]


@dataclass(frozen=True)
class DocumentClaims:
    """A repository's parsed claims. No document is in two entries and no origin in two (the parser refuses both)."""

    instances: tuple[InstanceClaim, ...]

    def claim_of(self, path: DocumentPath) -> InstanceClaim | None:
        """The entry that claims the document at `path`, or None when no entry does."""
        return next((c for c in self.instances if path in c.documents), None)

    def entry_at(self, origin: Origin) -> InstanceClaim | None:
        """The entry for the instance at `origin`, or None when the file has none."""
        return next((c for c in self.instances if c.origin == origin), None)


@dataclass(frozen=True)
class Sibling:
    """Another instance in this machine's config folder, and the origin it is reached at."""

    name: InstanceName
    origin: Origin


@dataclass(frozen=True)
class OwnAddresses:
    """What this start knows about its own address: the origins this instance is reached at, the host names of this
    machine (its tailnet name), and the other instances configured on it (the instance manager knows them; a
    hand-started server does not). A start with no origins cannot be the instance any claim names."""

    origins: frozenset[Origin]
    machine_hosts: frozenset[Host]
    siblings: tuple[Sibling, ...]


@dataclass(frozen=True)
class ServedDocument:
    """A document this start would serve: its key, and its path below the repository root - None when it resolves
    outside the repository, where no claim can name it."""

    key: DocumentKey
    path: DocumentPath | None


@dataclass(frozen=True)
class ClaimedHere:
    """The document is claimed by this instance."""

    claim: InstanceClaim


@dataclass(frozen=True)
class ClaimedOnThisMachine:
    """The document is claimed by another instance on this machine: the claim's host is this machine's, or the
    claim's origin is that of another configured instance (`sibling`, when known)."""

    claim: InstanceClaim
    sibling: InstanceName | None


@dataclass(frozen=True)
class ClaimedElsewhere:
    """The document is claimed by an instance that is not this one and not known to be on this machine."""

    claim: InstanceClaim


@dataclass(frozen=True)
class Unclaimed:
    """No claim names the document."""


Verdict = ClaimedHere | ClaimedOnThisMachine | ClaimedElsewhere | Unclaimed


@dataclass(frozen=True)
class Judged:
    """One served document and its verdict."""

    document: ServedDocument
    verdict: Verdict


def judge(claims: DocumentClaims, document: ServedDocument, own: OwnAddresses) -> Verdict:
    """The verdict on one document: unclaimed when no entry names its path (or it has none); claimed here when the
    entry's origin is one of this instance's; claimed on this machine when it is a sibling's origin or its host is
    this machine's; claimed elsewhere otherwise."""
    claim = claims.claim_of(document.path) if document.path is not None else None
    if claim is None:
        return Unclaimed()
    if claim.origin in own.origins:
        return ClaimedHere(claim)
    sibling = next((s.name for s in own.siblings if s.origin == claim.origin), None)
    if sibling is not None or claim.origin.host in own.machine_hosts:
        return ClaimedOnThisMachine(claim, sibling)
    return ClaimedElsewhere(claim)


def judge_all(claims: DocumentClaims, documents: Sequence[ServedDocument], own: OwnAddresses) -> tuple[Judged, ...]:
    """Every served document with its verdict, in the order given."""
    return tuple(Judged(d, judge(claims, d, own)) for d in documents)


def blocks(verdict: Verdict) -> bool:
    """Whether the verdict stops this start: the document is claimed by another instance, here or elsewhere."""
    match verdict:
        case ClaimedOnThisMachine() | ClaimedElsewhere():
            return True
        case ClaimedHere() | Unclaimed():
            return False
        case _:
            assert_never(verdict)


def here(verdict: Verdict) -> bool:
    """Whether the verdict is a claim by this instance."""
    match verdict:
        case ClaimedHere():
            return True
        case ClaimedOnThisMachine() | ClaimedElsewhere() | Unclaimed():
            return False
        case _:
            assert_never(verdict)


def served_here(judged: Sequence[Judged]) -> tuple[Judged, ...]:
    """The documents this instance claims, in order."""
    return tuple(j for j in judged if here(j.verdict))


def blocking(judged: Sequence[Judged]) -> tuple[Judged, ...]:
    """The documents whose verdict stops this start, in order. A start is refused when any is - all of it, never some
    documents left out, so the documents people know an instance serves never change silently."""
    return tuple(j for j in judged if blocks(j.verdict))


def claimable(judged: Sequence[Judged]) -> tuple[DocumentPath, ...]:
    """The paths of the documents no claim names yet, in order - what this instance's claim entry would add. A
    document outside the repository has no path and cannot be claimed."""
    return tuple(j.document.path for j in judged if j.verdict == Unclaimed() and j.document.path is not None)
