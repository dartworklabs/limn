"""Git history and comparison PDF routes after common request guards."""

from typing import Any

from limn.revisions import answer, input as revision_input
from limn.revisions.service import RevisionRequests
from limn.runtime.documents import Doc
from limn.security.access import PostAuthority
from limn.web.answers import accepted
from limn.web.parse import Json, Query, parse_flag
from limn.web.reply import Reply


def history(requests: RevisionRequests, doc: Doc, query: Query) -> dict[str, Any]:
    """GET /api/revisions for one document, one page of it when ?before= or ?limit= is given."""
    page = accepted(revision_input.parse_history_query(query))
    return answer.revision_answer(requests.history(doc, page, parse_flag(query, "images")))


def diff(requests: RevisionRequests, doc: Doc, query: Query) -> dict[str, Any]:
    """GET /api/revision-diff with pin before commit validation, the range's answer with &base=, and for a pin alone the
    commit it was closed with."""
    images = parse_flag(query, "images")
    match accepted(revision_input.parse_diff_query(query)):
        case revision_input.PinDiffQuery(pin):
            return answer.revision_answer(requests.pin_diff(doc, pin, images))
        case revision_input.RevisionQuery(commit, chosen, base):
            return answer.revision_answer(requests.diff(doc, commit, chosen, base, images))


def sources(requests: RevisionRequests, doc: Doc, query: Query) -> dict[str, Any]:
    """GET /api/revision-source: a browser-drawn document's file on the two sides of a commit (or of a range with
    &base=), which the viewer draws and compares."""
    commit, _, base = accepted(revision_input.parse_source_query(query))
    return answer.revision_answer(requests.sources(doc, commit, base, parse_flag(query, "images")))


def status(requests: RevisionRequests, doc: Doc, query: Query) -> dict[str, Any]:
    """GET /api/revision-build with the existing comparison state answer (of a range with &base=)."""
    commit, pin, base = accepted(revision_input.parse_revision_query(query))
    return answer.revision_answer(requests.status(doc, commit, pin, base))


def pdf(requests: RevisionRequests, doc: Doc, query: Query) -> bytes:
    """GET /api/revision-pdf bytes (of a range with &base=) or its contract refusal."""
    commit, pin, base = accepted(revision_input.parse_revision_query(query))
    return answer.revision_pdf_answer(requests.pdf(doc, commit, pin, base))


def start(requests: RevisionRequests, doc: Doc, body: Json, authority: PostAuthority) -> tuple[dict[str, Any], int]:
    """POST /api/revision-build after its body has passed the common JSON check; a body with base builds the range."""
    commit, pin, base = accepted(revision_input.parse_revision_build(body))
    return answer.revision_start_answer(requests.start(doc, commit, pin, authority=authority, base=base))


def asset(requests: RevisionRequests, doc: Doc, query: Query) -> Reply:
    """Validate an authorized historical blob before the handler compares its private cache tag."""
    selected = accepted(revision_input.parse_asset_query(query))
    result = requests.asset(doc, *selected)
    return answer.image_answer(result)
