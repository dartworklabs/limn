"""The cold part of a recipe: what, besides the files a run read, decides how latexmk builds it on this machine."""

import json
import os
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

from limn.builds import engine_ask_parse, source_parse, source_scan_queries, warm
from limn.builds.document_store import BuildDoc
from limn.builds.engine_ask_parse import EngineName, magic_pdf_mode
from limn.builds.file_identity_queries import file_digest, head_text, rc_token, read_text, stat_token
from limn.builds.latexmk_service import (
    ENGINE_RC_FILE,
    MAGIC_HEAD,
    PLAIN_SWITCHES,
    earlier_args,
    latexmk_args,
    rc_paths,
)
from limn.builds.run_reads import copy_digest


def asked_engine(main: str, rc: str) -> EngineName | None:
    """The engine a manuscript asks for by the text of its main file and of the latexmkrc latexmk reads in that file's
    folder ("" without one), as its build here would choose it but for what only Perl can read in the rc
    (engine_ask_parse). None when neither says anything; the build is pdfLaTeX's then. Pure."""
    runs = warm.tool_names([rc])["pdflatex"]
    return engine_ask_parse.asked_engine(magic_pdf_mode(main), engine_ask_parse.rc_pdf_mode(rc), runs)


KPSEWHICH_S = 10.0  # seconds kpsewhich may take to name its lists


def resolve_styles(D: BuildDoc, spelled: Sequence[str], tracked: frozenset[str]) -> list[str]:
    """The style files a side tool's log names (warm.log_styles), as absolute paths of files that exist: relative to the
    folder latexmk runs in, where makeindex and bibtex ran. Left out: a bare name the tool found elsewhere (a TeX Live
    .bst), which the .fdb_latexmk sources already cover, and a file of tracked - the reads inside the copy (relative to
    it), which latexmk itself follows, so an in-tree .bst edit stays warm."""
    copy = os.path.normpath(D.build)
    found = {os.path.normpath(os.path.join(D.out, s)) for s in spelled}
    return sorted(
        f
        for f in found
        if os.path.isfile(f)
        and not (f.startswith(copy + os.sep) and f[len(copy) + 1 :].replace(os.sep, "/") in tracked)
    )


class _ColdDigests(NamedTuple):
    """The cold digest of one document as it is now, in each form a recipe may hold it."""

    bound: str
    """What a build records: the registration in the first half, how latexmk runs in the second."""
    mixed: str
    """Limn 0.4.84 to 0.5.1: the registration hashed together with everything else. latexmk ran with EARLIER_SWITCHES."""
    pathless: str
    """Before 0.4.84: no registration, and EARLIER_SWITCHES too."""
    earlier: str
    """pathless bound to the registration: what to record for pages whose digest is one of those two forms. It names
    their document, and a build still finds that latexmk runs in another way now, when it does."""


def cold_digests(D: BuildDoc, styles: Sequence[str], magic: int | None, root: Path | None = None) -> _ColdDigests:
    """warm.cold_digest of every latexmkrc latexmk may read (rc_paths) by its bytes,
    with ENGINE_RC_FILE when a project rc has latexmk read them through it; latexmk and each tool the rc files name (warm.tool_names) by the real path PATH gives and that file's stat; and
    styles - side tools' style files - by their bytes inside the copy, their stat outside it. latexmk itself sees only
    the copy under the document key, so the registered root and main are bound to the digest (source_scan_queries.registration).
    Only startup reads the older forms. With root, the manuscript's own folder, its rc files and styles are read
    there and named as their copies are: what the digest of a build started now would be."""
    root = D.build if root is None else root

    def as_copied(f: Path) -> Path:
        """The name f has in the build copy."""
        return D.build / f.relative_to(root) if f.is_relative_to(root) else f

    def style_token(f: str) -> bytes | None:
        """A style file's bytes in root - in the copy when only the copy has it: a run made it - or its stat elsewhere."""
        if not f.startswith(copy + os.sep):
            return stat_token(f)
        rel = f[len(copy) + 1 :]
        return (file_digest(root / rel) if root != D.build else None) or copy_digest(D)(D.build / rel)

    chosen = rc_paths(D, root)
    rc = [("%s=%s" % (role, as_copied(f) if f else "-"), rc_token(f) if f else None) for role, f in chosen]
    paths: list[tuple[str, bytes | None]] = [(f"root={D.src}", None), (f"main={D.main}", None)]
    run: list[tuple[str, bytes | None]] = []
    if dict(chosen).get("project") is not None:
        run.append(("engine=%s" % ENGINE_RC_FILE.name, rc_token(ENGINE_RC_FILE)))

    def with_switches(args: tuple[str, ...]) -> list[tuple[str, bytes | None]]:
        """run for a build whose latexmk ran with args."""
        return run if args == PLAIN_SWITCHES else [*run, ("latexmk=%s" % json.dumps(list(args)), None)]

    # Switches other than the plain -pdf ones (latexmk_args: another engine, the -e code of a project rc) are part of
    # the recipe: latexmk's database does not track them, and it would find the targets other switches made up to date.
    # A build with exactly PLAIN_SWITCHES leaves them out, as its digest always did.
    args = latexmk_args(D, magic, root)
    now = with_switches(args)
    then = with_switches(earlier_args(args))
    other_engine = magic not in (None, 1)
    texts = [t for t in (read_text(f) for _role, f in chosen if f is not None) if t is not None]
    extra = warm.ENGINE_TOOL_VARS if other_engine or dict(chosen).get("project") is not None else ()
    names = {"latexmk": "latexmk", **warm.tool_names(texts, extra)}
    tools: list[tuple[str, bytes | None]] = []
    for var, prog in sorted(names.items()):
        found = shutil.which(prog)
        real = os.path.realpath(found) if found else None
        tools.append(("%s=%s" % (var, real or "-"), stat_token(real) if real else None))
    copy = os.path.normpath(D.build)
    style_tokens = [(f, style_token(f)) for f in styles]
    pathless = warm.cold_digest([*rc, *then], tools, style_tokens)
    registered = source_scan_queries.registration(D)
    return _ColdDigests(
        bound=source_parse.bind_registration(registered, warm.cold_digest([*rc, *now], tools, style_tokens)),
        mixed=warm.cold_digest([*rc, *paths, *then], tools, style_tokens),
        pathless=pathless,
        earlier=source_parse.bind_registration(registered, pathless),
    )


def cold_digest(D: BuildDoc, styles: Sequence[str], magic: int | None) -> str:
    """The cold digest a build of D records and the next one compares (cold_digests)."""
    return cold_digests(D, styles, magic).bound


def manuscript_cold_digest(D: BuildDoc, styles: Sequence[str]) -> str:
    """The cold digest a build of the manuscript as it is now would have, before any copy is made."""
    text = head_text(D.main, MAGIC_HEAD)
    return cold_digests(D, styles, magic_pdf_mode(text) if text is not None else None, D.src).bound
