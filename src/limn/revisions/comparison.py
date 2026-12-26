"""One comparison PDF: what it compares and its cache identity (RevisionSpec, comparison_key), the limits of its
snapshot and cache, and how its build ends."""

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, NamedTuple, TypeAlias

from limn.platform.files import NO_STATE_NAMES, StateNames
from limn.revisions.engine_service import EngineName
from limn.revisions.refusal_values import LuaNeeded, StepFailed
from limn.revisions.scope import ScopeItem, ScopeMeta, ScopeRefusal

# v2: latexdiff marks inside the document's own text commands (issue #162). v3: a bibliography builds in the sandbox, and
# a cached failure of a pin's comparison, which a POST does not retry, goes with it. v4: a snapshot leaves out every file
# under a dot-named part (limn.revisions.execution.parse_ls_tree_row), so a PDF an older snapshot built is never served.
# v5: an \input latexdiff finds no file for is left to TeX, so a pin's cached diff_failed over one goes.
# v6: no mark is printed as text in a program listing, and a change without a mark is named.
# v7: a manuscript with errors or missing \include files of its own is compared, which a pin's cached failure would hide.
# v8: a manuscript that needs XeLaTeX is compared with it, which a pin's cached failure would hide.
REVISION_CACHE_VERSION = "latex-pdf-v8"
# The engines a comparison may be made with. LuaLaTeX is none: it runs the manuscript's Lua (docs/adr/0118).
ComparisonEngine: TypeAlias = Literal["pdflatex", "xelatex"]
REVISION_FILES_MAX = 4000
REVISION_TREE_MAX = 256 * 1024 * 1024
REVISION_FILE_MAX = 64 * 1024 * 1024
REVISION_PDF_MAX = 32 * 1024 * 1024
REVISION_CACHE_KEEP = 6
REVISION_SCOPED_KEEP = 6  # pin-scoped comparisons, counted apart so they never evict whole-commit ones
SCOPED_MARK = "scoped"  # empty file in a pin-scoped comparison's cache folder
REVISION_RANGED_KEEP = 4  # comparisons of a range (issue #188), counted apart so they never evict single-commit ones
RANGED_MARK = "ranged"  # empty file in a ranged comparison's cache folder
REVISION_CACHE_TTL = 24 * 3600
# per-request fields; never stored in a (shared) status. merge_base: a range whose base was on another line (#188)
SCOPE_META = ("scope", "pin", "source", "hunks", "other", "merge_base")


@dataclass(frozen=True)
class FontsMissing:
    """The comparison lacks letters because the manuscript names fonts the sandbox has not (fonts, as it names them)."""

    fonts: tuple[str, ...]


BuildFailure: TypeAlias = StepFailed | FontsMissing | LuaNeeded | ScopeRefusal


@dataclass(frozen=True)
class ComparisonBuilt:
    """A comparison build succeeded: its PDF is jobdir/revision.pdf, and warnings are what its "ready" status shows
    (the fixed notes first, then the final engine log's warning lines). engine is what set it."""

    warnings: list[str]
    engine: ComparisonEngine = "pdflatex"


class RevisionSpec(NamedTuple):
    """One comparison to build: repo, build root (source, relative to repo) and main (relative to it), the old side
    base (the commit's first parent, or a range's old side) and the commit head, and key - the cache identity
    (revision_spec). For a pin that owns part of the commit, scope names the blocks the new side applies; meta carries
    the per-request status fields for a pin request."""

    repo: Path
    source: str
    main: Path
    base: str
    head: str
    key: str
    paths: tuple[str, ...] = ()  # the manuscript pathspec (revision_scope) - a scoped build re-reads the commit with it
    scope: tuple[ScopeItem, ...] = ()  # v0.3: the pin's blocks (scope_key); () = the whole commit
    pin: int | None = None  # the pin that asked, when the request named one
    meta: ScopeMeta | None = None  # additive status fields for a pin request: scope, pin, source, hunks, other
    merge_base: str | None = None  # a range whose base is on another line: base is this merge base (issue #188)
    ranged: bool = False  # a range whose old side is not head's first parent: cached apart (RANGED_MARK)
    # The build root relative to the manuscript root, as registered: a snapshot judges dot-named parts from there
    # (limn.revisions.execution.revision_snapshot), so no ancestor of the build root may be one either.
    tree_source: str = "."
    # Names of the state folder relative to repo (state_folders): a snapshot leaves out what is in it, as the build does.
    left_out: StateNames = NO_STATE_NAMES
    asked_engine: EngineName | None = None  # what the new side asks for (asked_engine); None: it does not say


def comparison_key(
    repo: Path,
    source: str,
    main: Path,
    base: str,
    head: str,
    extra: Sequence[object] = (),
    left_out: StateNames = NO_STATE_NAMES,
    asked: EngineName | None = None,
) -> str:
    """The cache identity of a comparison: the SHA-256 of [REVISION_CACHE_VERSION, repo, source, main, base, head,
    the engine the new side asks for, pdfLaTeX when it does not say] and, for a pin's subset, its block set (extra), and
    for a state folder inside the manuscript the names its snapshots leave out (left_out), so a PDF built with a file of
    it is never served. A range keys the same way with its old side as base, so a range starting at head's first parent
    is the single commit's comparison. Pure."""
    engine = asked or "pdflatex"
    identity: list[Any] = [REVISION_CACHE_VERSION, str(repo), source, main.as_posix(), base, head, engine, *extra]
    if left_out.names:
        identity += ["without", list(left_out.names), left_out.any_case]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()
