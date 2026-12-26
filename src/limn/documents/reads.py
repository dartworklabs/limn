"""What the viewer polls about a document: GET /api/meta, GET /api/docs and GET /api/outline-labels.

These responses are the viewer's view of a document's builds and pins (docs/handbook/viewer.md, api.md): the pages
on screen and their sizes, whether the manuscript is newer than the PDF, the build in progress and the last finished
one, and the instance settings the viewer shows. They only read - the page directories, the build state, the
pins file's size and mtime, a build's .aux - so the light poll every few seconds never writes anything. A poll asks
for each document's build once: the selected document's summary, and of the others only their briefs.

Every function takes the document, the other documents and the run settings it reads as arguments (coding rule R5):
nothing here reads the server's run arguments or imports it. What only the composition root knows is passed in as a
value - the --git-pull sync status, the pins as read, which document a pin belongs to. What the builds own - the
pages on screen, staleness, build state, the published .aux - is asked of builds (limn.documents.needs.BuildFacts),
which every caller passes: there is no default, so this module imports no other capability. The keys and their order
are the agent contract; a change here must keep every body byte-identical.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

from limn.documents.needs import BuildFacts
from limn.documents.outline import toc_labels
from limn.platform.values import is_num
from limn.runtime.documents import Doc


@dataclass(frozen=True)
class MetaSettings:
    """The run settings GET /api/meta reads or reports: the state folder (also where the manuscript scan stops), the
    pin files, the instance label/accent/repository the viewer shows, and the dpi the page images were rendered at.
    The composition root makes one per request from its run arguments."""

    state: Path
    pins_md: Path
    label: str
    accent: str
    repo: str | None
    dpi: int


# The translation pair facts of the document a key names, or None for a document in no pair: supplied by the
# composition root (the pin capability's pair service), so this module imports no other capability.
PairOf = Callable[[str], dict[str, object] | None]


def no_pair(_key: str) -> None:
    """No pair facts: an instance that declares no translation pair."""
    return None


def with_pair(brief: Mapping[str, object], key: str, pair_of: PairOf) -> dict[str, object]:
    """brief, the entry of the document keyed key, followed by `pair` - that document's translation pair facts - when
    pair_of gives them; else brief as it is, so an entry of a document in no pair keeps its bytes."""
    pair = pair_of(key)
    return dict(brief) if pair is None else dict(brief, pair=pair)


def doc_brief(D: Doc, state_dir: Path, builds: BuildFacts, pair_of: PairOf = no_pair) -> dict[str, object]:
    """A summary of document D - an entry of /api/docs and (with several documents) of /api/meta's docs: kind, whether
    its pins are regions only (view_only), path, staleness against its manuscript (only for a document built from
    source), build in progress and last result, the page directory on screen and its page count, and for a document of
    a translation pair its `pair` (pair_of: the run's memory and the link file, never an alignment). Only the brief of
    the summary is taken: its meta is never asked for, so nothing that only /api/meta reports - page sizes, build
    stamps - is read (limn.documents.needs.BuildSummary). Never writes (called from polling)."""
    return with_pair(builds.summary(D, state_dir, 150).brief, D.key, pair_of)


class DocsAnswer(TypedDict):
    """GET /api/docs: an entry for each document, the key of the default one, whether there are several, and how many
    open pins belong to a document that is served no more."""

    docs: list[dict[str, object]]
    default: str
    multi: bool
    other_open: int


def docs_payload(
    docs: Sequence[Doc],
    open_counts: Mapping[str, int],
    other_open: int,
    state_dir: Path,
    builds: BuildFacts,
    pair_of: PairOf = no_pair,
) -> DocsAnswer:
    """GET /api/docs: every document of docs (the first is the default) with its open-pin count, from the pin records
    rows as read (doc_of says which document a record belongs to). Open pins of a key no document serves any more are
    counted in other_open. A document of a translation pair carries its `pair` before n_open (doc_brief)."""
    return {
        "docs": [dict(doc_brief(d, state_dir, builds, pair_of), n_open=open_counts.get(d.key, 0)) for d in docs],
        "default": docs[0].key,
        "multi": len(docs) > 1,
        "other_open": other_open,
    }


def meta(
    D: Doc,
    actor: Mapping[str, str],
    settings: MetaSettings,
    docs: Sequence[Doc],
    sync: Mapping[str, object],
    now: float,
    builds: BuildFacts,
    pin_revision: str = "0",
    pair_of: PairOf = no_pair,
) -> dict[str, object]:
    """GET /api/meta for document D without the pin counts - exactly the light poll's body: its pages (sized at
    settings.dpi), build markers, staleness (only for a document built from source), the build in progress and the
    last finished one, the instance settings, who is asking (actor), the --git-pull status (sync) and the capability
    flags pin_idem (POST /api/pin takes an idempotency key) and hold_holder (POST /api/hold counts a hold per holder).
    With several
    documents, each one's summary (docs) and a signature of their manuscript mtimes (src_sig). now is the clock the
    manuscript age is measured against.

    D's build is read once: its entry in docs is the brief of the same summary its pages and stamps come from, so
    one body never names two builds of D, and the poll does not read D's files twice. The other documents are asked
    for their briefs alone (doc_brief). Each entry of a document of a translation pair carries its `pair` (pair_of),
    the light poll's too."""

    built = builds.summary(D, settings.state, settings.dpi)
    facts = built.meta
    sm = facts["src_mtime"]
    multi = len(docs) > 1
    out: dict[str, object] = {
        "pages": facts["pages"],
        "built_at": facts["built_at"],
        "head": facts["head"],
        "main": D.main.name,
        "pins_md": str(settings.pins_md),
        "state_dir": str(settings.state),
        "me": actor,
        "label": settings.label,
        "accent": settings.accent,
        "repo": settings.repo,
        "building": facts["building"],
        "sync": sync,
        "doc": D.key,
        "doc_name": D.name,
        "kind": D.kind,
        "view_only": D.view_only,
        "multi": multi,
        # Is the manuscript newer than the PDF on screen - the server judges this numerically (independent of browser clock/timezone).
        "stale_build": facts["stale_build"],
        "src_age_s": round(max(0.0, now - sm), 1) if is_num(sm) and sm else None,
        "src_mtime": sm,
        "build_src_mtime": facts["build_src_mtime"],
        "pages_build": facts["pages_build"],
        "pins_rev": pin_revision,
        # build_seq = number of finished builds, last_build = the most recently finished build (kept regardless of any build in progress).
        "build_seq": facts["build_seq"],
        "last_build": facts["last_build"],
        "build": facts["build"],
        # POST /api/pin answers a repeated idempotency key with the pin that holds it (docs/handbook/api.md): a viewer
        # relies on the key only when this is true, and an older server, which lacks the field, ignores the key.
        "pin_idem": True,
        # POST /api/hold counts a hold per holder (docs/handbook/api.md): a viewer releases its own share of an old
        # build only when this is true - on an older server, which lacks the field, a release lets go of every device's.
        "hold_holder": True,
    }
    if multi:  # staleness/build of other documents - the viewer shows a dot/progress marker on their tabs
        briefs = [
            with_pair(built.brief, D.key, pair_of) if d is D else doc_brief(d, settings.state, builds, pair_of)
            for d in docs
        ]
        out["docs"] = briefs
        out["src_sig"] = ",".join("%s=%.3f" % (d["key"], d["src_mtime"]) for d in briefs)
    return out


def outline_labels(D: Doc, builds: BuildFacts) -> dict[str, object]:
    """GET /api/outline-labels for document D: {build, labels} - the name of the page directory on screen and the
    outline rows (limn.documents.outline.toc_labels) of the .aux that same build published next to its PDF. Never the .aux in
    the mutable build copy, which a later failed build may have overwritten. No labels for a document not built from
    source (it publishes no .aux), a build without an .aux, an .aux that is a symlink or larger than AUX_MAX_BYTES, or
    one that cannot be read."""
    published = builds.outline(D)
    return {"build": published.build, "labels": toc_labels(published.text)}
