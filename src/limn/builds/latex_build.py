"""One build of a LaTeX document: copy, latexmk, outputs, errors, pages, and the recipe the next one is judged by."""

import contextlib
import json
import os
import shutil
import subprocess
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import NamedTuple, final

from limn.builds import (
    build_history_store,
    build_inputs_queries,
    built_source,
    document_store,
    mistake_parse,
    page_folder_store,
    source_mtime_store,
    source_scan_queries,
    tex_log_parse,
    warm,
)
from limn.builds.cold_recipe import cold_digest, resolve_styles
from limn.builds.document_store import BuildConfig, BuildDoc
from limn.builds.file_identity_queries import is_file_in, read_text, signature
from limn.builds.good_byproducts_service import give_back, hold
from limn.builds.latex_errors_queries import error_lines
from limn.builds.latexmk_service import latexmk_args, latexmk_env, magic_mode, main_argument
from limn.builds.manuscript_copy_service import ManuscriptCopyError, copied_signature, copy_manuscript
from limn.builds.page_publication_service import Checkout, checked_out_head, commit_pages, keep_head, render_pages
from limn.builds.page_validity import stored_recipe
from limn.builds.run_reads import (
    below,
    build_reads,
    came_in_copy,
    copy_digest,
    prints_its_own_name,
    reads_digest,
    run_mark,
    seen_unread,
    sources_read,
    synctex_named,
)
from limn.builds.tex_container_service import lacking_advice
from limn.builds.values import (
    BuildAborted,
    BuildFailed,
    BuildOk,
    BuildOkWithErrors,
    BuildUnchanged,
    CopyFailed,
    FinishedBuild,
    LatexError,
    OutputFailureKind,
    PagesNotRendered,
)
from limn.platform import synctex_pieces
from limn.platform.files import atomic_write, folder_below, opened_below, read_below, stat_below
from limn.platform.process import run_logged
from limn.platform.text import split_lines


def _untold(_told: object) -> None:
    """Nobody asked what this build took or read."""


# How many seconds latexmk may stand still while a newer manuscript waits for it. An ordinary one tells of every page and
# file it comes to, and is quiet for longer only in a slow figure or a big bibliography.
STILL_S = 30.0


@dataclass(frozen=True)
class _MadeWay:
    """latexmk was ended because it stood still and the manuscript has been edited since its copy was taken."""


@final
class _Waiting:
    """Whether a newer manuscript waits for a latexmk that stands still: run_logged's give_up for one compile."""

    def __init__(self, D: BuildDoc, state: Path, copied_mtime: float, patience_s: float) -> None:
        """copied_mtime is the manuscript's before the copy (source_mtime_store.src_mtime_reading_none_apart), and patience_s how
        long latexmk may stand still."""
        self._doc = D
        self._state = state
        self._copied_mtime = copied_mtime
        self._patience_s = patience_s
        self.ended = False
        """Whether latexmk was told to make way."""

    def __call__(self, still_s: float) -> bool:
        """Whether latexmk, which has got nowhere for still_s seconds, is to make way. A manuscript that cannot be
        measured now is not known to be newer."""
        if still_s >= self._patience_s:
            with contextlib.suppress(OSError):
                now, _apart = source_mtime_store.src_mtime_reading_none_apart(self._doc, self._state)
                self.ended = now > self._copied_mtime
        return self.ended


def compile_tex(
    D: BuildDoc,
    cfg: BuildConfig,
    pull: Checkout | None,
    force: bool = False,
    attempted: Callable[[bytes], None] = _untold,
    read_outside: Callable[[frozenset[str]], None] = _untold,
) -> FinishedBuild:
    """Builds D with -synctex=1 from a copy, leaving the original untouched, then renders pages into a new directory and only swaps the pointer.

    pull is the --git-pull step (None when the flag is off): entering it pulls and gives the pull record (the outcome's
    pull), and until it is left no other pull moves the checkout. The commit checked out inside it, read before the copy,
    is the one head.txt and the outcome's head name - never the one checked out when the pages are swapped, which another
    document's pull may have moved meanwhile (docs/handbook/build-sync.md §여러 문서에서의 pull). Outcomes: CopyFailed
    (the copy could not be trusted, nothing compiled), BuildFailed (no new PDF, a timeout, no SyncTeX, or the pages
    could not be rendered - the screen keeps the old PDF), BuildOkWithErrors (a new PDF with LaTeX errors, '! '
    lines), BuildOk (no errors) and BuildUnchanged (the copy is the manuscript of the ok build on screen: nothing ran).
    Each carries what the build got as far as: the pull, the manuscript mtime it compiled, the copy's fingerprint,
    latexmk's last lines, and for a success the new page directory.

    The copy keeps the main file's LaTeX byproducts from the last build (limn.builds.warm), so latexmk runs only what
    changed. force (POST /api/rebuild?force=1) clears them first and never skips; so does a change of what latexmk does
    not track (warm.cold_digest: rc files, toolchain, side tools' styles) before latexmk runs. Every outcome but BuildOk
    and BuildUnchanged, and a build that raises, clears them afterwards. What the good build before it left is held for
    the next build (limn.builds.good_byproducts_service); without it that one is cold (docs/handbook/build-sync.md
    §따뜻한 LaTeX와 변경 없는 재빌드). A run that a byproduct of the build before misled is made once more from nothing.

    A mistake can keep TeX busy for ever, and until its time is up nobody could build the corrected manuscript. So a
    latexmk that stands still for STILL_S makes way once the manuscript has been edited: the same build starts over with
    what is there now. The next one may stand still for twice as long, and so on, so a manuscript that is only slow is
    built however often it is edited.

    attempted hears the signature of the files this build takes (copied_signature), right before the copy; read_outside
    hears, when the build failed, which files outside the manuscript its run had read.

    The files another document owns (D.apart) are left out of the manuscript mtime and the fingerprint unless the build
    read them. Which it read is only known once latexmk has run, from the .fls this run wrote in the copy (or, when a
    warm latexmk found everything up to date, the one it vouched for): the copy is scanned once before latexmk (digest
    and mtime of every file), and afterwards the fingerprint is chosen from that scan and the baseline mtime takes in
    the newest file the build read - the mtime as that scan saw it, and only for a file that was in it, so neither a
    file latexmk made nor one it touched can move the baseline past an edit made during the run. The .fls is published
    with the pages (next to the .synctex.gz and .aux), where the later queries find it. The scan hashes the copy but
    takes each mtime from the same file of D.src (when it is the file that was copied), because a copy tool may keep
    only whole seconds and the baseline must not fall below the source's mtime."""
    if force:
        clear_byproducts(D)
    patience_s = STILL_S
    while True:
        try:
            res = _compile(D, cfg, pull, force, attempted, patience_s)
        except BaseException:
            clear_byproducts(D)  # a build that died is not ok either: the next one starts cold
            D.good.take()
            raise
        finally:
            shutil.rmtree(D.dir / OUTPUTS_DIR, ignore_errors=True)
        match res:
            case _MadeWay():
                clear_byproducts(D)
                D.good.take()
                patience_s *= 2
                document_store.state_update(D, phase="copy")
                continue
            case BuildOk() | BuildUnchanged():
                D.good.take()
            case BuildFailed():
                read_outside(
                    build_reads(
                        D, build_inputs_queries.read_recorder(D.out / (D.main.stem + ".fls")) or ""
                    ).reads.outside
                )
                clear_byproducts(D)
            case BuildOkWithErrors() | CopyFailed() | BuildAborted():
                clear_byproducts(D)
        return res


def clear_byproducts(D: BuildDoc) -> None:
    """Remove the main file's LaTeX byproducts and outputs from the folder latexmk runs in (warm.byproduct_names) and
    the .aux of its chapters (_chapter_aux), so the next latexmk starts cold. What cannot be removed is left; the next
    copy or latexmk run decides then. A link the manuscript's code put in the place of a folder is not followed: what it
    leads to is not the build's."""
    for name in _chapter_aux(D):
        aux = D.out / name
        with contextlib.suppress(OSError), folder_below(D.build, aux.parent) as folder:
            os.unlink(aux.name, dir_fd=folder)
    with contextlib.suppress(OSError), folder_below(D.build, D.out) as folder:
        for name in warm.byproduct_names(D.main.stem):
            with contextlib.suppress(OSError):
                os.unlink(name, dir_fd=folder)


OUTPUTS_DIR = ".outputs"  # in the document's state folder, while a build runs: what latexmk left, out of the copy


class Outputs(NamedTuple):
    """What latexmk left of the main file, taken out of the build copy: the folder that holds it under the same names,
    and the signature each file had in the copy (signature)."""

    folder: Path
    signatures: Mapping[str, tuple[int, int, int]]


def _take_outputs(D: BuildDoc, names: Iterable[str]) -> Outputs:
    """Put the plain files among `names` in the folder latexmk ran in into a folder of Limn's own (OUTPUTS_DIR).

    The manuscript's code can write the whole build copy, and in the TeX container nothing else. A link it leaves there
    - an output, or a folder on the way to them - would make Limn, which runs outside, read what the link leads to. So
    no link below the copy is followed, and everything after latexmk reads the files taken here. A file is a second name
    of the one in the copy, or a copy of it where the disk has no hard links. What cannot be taken is left out."""
    folder = D.dir / OUTPUTS_DIR
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    signatures: dict[str, tuple[int, int, int]] = {}
    for name in names:
        taken = folder / name
        with contextlib.suppress(OSError), opened_below(D.build, D.out / name) as opened:
            found = os.fstat(opened)
            if not _linked_as(D, name, taken, found):
                with os.fdopen(opened, "rb", closefd=False) as original, taken.open("wb") as copy:
                    shutil.copyfileobj(original, copy, 1 << 20)
                os.utime(taken, ns=(found.st_atime_ns, found.st_mtime_ns))
            signatures[name] = (found.st_mtime_ns, found.st_size, found.st_ino)
    return Outputs(folder, signatures)


def _linked_as(D: BuildDoc, name: str, taken: Path, found: os.stat_result) -> bool:
    """Whether `taken` is now a second name of the output `name` that `found` describes. Of another file that came in
    its place meanwhile, and where the disk has no hard links, it is not, and nothing is at `taken`."""
    try:
        with folder_below(D.build, D.out) as folder:
            os.link(name, taken, src_dir_fd=folder, follow_symlinks=False)
        if os.path.samestat(os.lstat(taken), found):
            return True
        taken.unlink()
    except (OSError, NotImplementedError):
        pass
    return False


MAIN_AUX_MAX = 16 << 20  # a main file's .aux past it is not read for its chapters


def _chapter_aux(D: BuildDoc) -> tuple[str, ...]:
    """The .aux of each chapter the last build brought in with \\include, relative to the folder latexmk runs in: those the
    main file's .aux in the copy names (warm.included), whose .tex the manuscript has and whose .aux it does not."""
    try:
        out_rel = D.out.relative_to(D.build)
    except ValueError:
        return ()
    text = read_below(D.build, (out_rel / (D.main.stem + ".aux")).as_posix(), MAIN_AUX_MAX)
    if text is None:
        return ()
    source = D.src / out_rel
    return tuple(
        name + ".aux"
        for name in warm.included(text.decode("utf-8", "surrogateescape"))
        if os.path.isfile(source / (name + ".tex")) and not os.path.lexists(source / (name + ".aux"))
    )


def _left_unfinished(D: BuildDoc, on_screen: Path) -> bool:
    """Whether the main file's .aux in the copy is not the one published with the build on screen: a build that ended well
    leaves both alike and any other one is cleared up after, so a build that never ended left it - the server was killed
    with its LaTeX. TeX writes the file from its first page to its last, and one cut short fails a right manuscript with
    a reason of its own ("I found no \\bibdata command"). False when that build published none."""
    published = read_below(on_screen, D.main.stem + ".aux", MAIN_AUX_MAX)
    if published is None:
        return False
    try:
        copied = (D.out.relative_to(D.build) / (D.main.stem + ".aux")).as_posix()
    except ValueError:
        return False
    return read_below(D.build, copied, MAIN_AUX_MAX) != published


def _contents(D: BuildDoc, main_aux: Path) -> str:
    """The lines of the table of contents of a book whose main file's .aux (as taken from the copy) names chapters, read
    from the chapters' .aux in the copy, following no link below it (warm.contents); "" for a manuscript that is not
    split so: its own .aux holds them all."""
    try:
        if main_aux.stat().st_size > MAIN_AUX_MAX:
            return ""
        text = main_aux.read_text(encoding="utf-8", errors="replace")
        folder = D.out.relative_to(D.build)
    except (OSError, ValueError):
        return ""

    def chapter(name: str) -> str | None:
        """The text of the chapter's .aux."""
        data = read_below(D.build, (folder / (name + ".aux")).as_posix(), MAIN_AUX_MAX)
        return None if data is None else data.decode("utf-8", "replace")

    return warm.contents(text, chapter) if warm.included(text) else ""


def _kept(D: BuildDoc) -> tuple[str, ...]:
    """The build-copy paths of D's byproducts that its copy keeps: the main file's (warm.kept_paths), against the files
    the manuscript holds where it is, and its chapters' .aux (_chapter_aux) - without those every edit of a book split
    with \\include starts from no cross-reference at all and TeX runs three times or more. None (a cold build) when that
    folder cannot be listed or lies outside the copy."""
    try:
        out_rel = D.out.relative_to(D.build)
        names = os.listdir(D.src / out_rel)
    except (ValueError, OSError):
        return ()
    here = PurePosixPath(out_rel.as_posix())
    kept = warm.kept_paths(here, D.main.stem, names)
    return (*kept, *((here / name).as_posix() for name in _chapter_aux(D))) if kept else ()


class _RunSaid(NamedTuple):
    """What a latexmk run says of itself: what it printed, TeX's log and recorder file, the report of BibTeX or biber
    and the .bbl made by them; None for what this run did not write, or the copy does not hold."""

    printed: str
    log: Path | None
    recorder: str | None
    bibliography: str | None
    entries: str | None


def _tex_errors(D: BuildDoc, said: _RunSaid) -> list[tex_log_parse.LoggedError]:
    """TeX's own errors in a latexmk run, as its log tells them, or what latexmk printed when there is no log."""
    read = {
        os.path.normpath(D.out / name)
        for line in (said.recorder or "").splitlines()
        for kind, _, name in [line.partition(" ")]
        if kind in ("INPUT", "OUTPUT")
    }

    def is_read(name: str) -> bool:
        path = os.path.normpath(D.out / name)
        return path in read or os.path.isfile(path)

    try:
        return tex_log_parse.tex_errors(
            said.printed.splitlines() if said.log is None else error_lines(said.log, is_read), is_read
        )
    except OSError:
        return tex_log_parse.tex_errors(said.printed.splitlines(), is_read)


def _over_byproducts(D: BuildDoc, kept: Iterable[str], errors: Iterable[tex_log_parse.LoggedError]) -> bool:
    """Whether TeX met one of errors in a byproduct among kept (paths below the build copy), or names one in it: "File
    'main.bbl' not created by biblatex"."""
    paths = {os.path.normpath(D.build / rel) for rel in kept}
    names = {os.path.basename(path) for path in paths}
    return any(
        (error.file is not None and os.path.normpath(D.out / error.file) in paths)
        or any(name in error.message for name in names)
        for error in errors
    )


def _errors_of_run(
    D: BuildDoc,
    scan: Mapping[str, source_scan_queries.ScannedSource],
    said: _RunSaid,
    tex: list[tex_log_parse.LoggedError],
) -> list[LatexError]:
    """The errors of TeX (`tex`) and of the bibliography's tool in a latexmk run, each at its place in the manuscript.

    A bibliography that failed leaves a PDF whose citations are question marks, and latexmk stops at it, so it is an
    error of the build as TeX's own are. scan: the manuscript's files as the run found them."""
    bibliography = tex_log_parse.bibliography_errors(said.bibliography or "")
    if said.entries is None:
        bibliography += tex_log_parse.missing_databases(said.printed)
    if not tex and not bibliography:
        return []
    made = build_reads(D, said.recorder).reads if said.recorder is not None else None
    named = {rel for error in tex if error.file is not None for rel in [below(D, error.file)] if rel in scan}
    named |= {rel for rel in scan if rel.lower().endswith(".bib")} | {D.main_rel.as_posix()}
    sources = {*sources_read(D, scan, made), *named}
    manuscript = mistake_parse.Manuscript(
        built_source.lines_of(D.build, sorted(sources)),
        main=D.main_rel.as_posix(),
        roots=(str(D.build), str(D.build.resolve())),
        folder=str(D.out),
        made={} if said.entries is None else {D.main.stem + ".bbl": split_lines(said.entries)},
    )
    return mistake_parse.mistakes(mistake_parse.bibliography_first(tex, bibliography), manuscript)


def _signature_below(D: BuildDoc, name: str) -> tuple[int, int, int] | None:
    """signature of the file `name` in the folder latexmk runs in, following no link below the build copy."""
    try:
        st = stat_below(D.build, D.out / name)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino)


def _compile(
    D: BuildDoc,
    cfg: BuildConfig,
    pull: Checkout | None,
    force: bool,
    attempted: Callable[[bytes], None],
    patience_s: float,
) -> FinishedBuild | _MadeWay:
    """Pull and copy the manuscript, skip a proven unchanged build, otherwise compile and publish its pages.

    Changed or unknown recorded inputs force latexmk's rules while retaining warm byproducts, so unchanged file
    metadata cannot hide an input edit. Copy, compilation, and rendering failures return their build outcomes. A latexmk
    that stands still for patience_s seconds while the manuscript is newer than the copy is ended, and nothing is made.
    """
    t0 = time.time()
    D.build.mkdir(parents=True, exist_ok=True)

    # --git-pull fast-forwards to remote main before the copy step (docs/handbook/build-sync.md §pull 단계), and no other
    # pull moves the checkout until the copy is made: the commit read here is the one this build compiles.
    if pull is not None:
        document_store.state_update(D, phase="pull")
    with pull() if pull is not None else contextlib.nullcontext(None) as pulled:
        if pull is not None:
            document_store.state_update(D, phase="copy")
        built_head = checked_out_head(D)
        # mtime of the manuscript this build will actually compile - after the pull if there was one (a
        # fast-forward can bump the .tex mtime), otherwise measured now (right before the copy). run_tracked()
        # commits this value to built_src_mtime/history - using the build start time (before the pull) instead
        # caused the new mtime from the pull to be misread as "not built yet", leaving the "manuscript modified"
        # badge on even right after a success.
        # The files another document owns count only once latexmk has said this build read them (newest_read_apart
        # below), not because the build on screen read them.
        compiled_at, apart_mtimes = source_mtime_store.src_mtime_reading_none_apart(D, cfg.state)
        waiting = _Waiting(D, cfg.state, compiled_at, patience_s)

        keep = _kept(D)
        cur = document_store.cur_pages(D)
        stored = stored_recipe(cur)
        recorded_reads = (cur / (D.main.stem + ".fls")).is_file()
        stored_reads = stored.reads if stored is not None and recorded_reads else None
        taken = copied_signature(D, cfg.state)  # before the copy: an edit during it is another input
        attempted(taken)
        try:
            copy_manuscript(D.src, D.build, cfg.state, keep)
        except ManuscriptCopyError as e:
            return CopyFailed(str(e), round(time.time() - t0, 1), pulled, compiled_at)
    # The scan is taken from the copy - these are exactly the files this build actually compiles (the original can still
    # change meanwhile). The files another document owns are scanned too, because which of them the build reads is only
    # known after latexmk; the fingerprint and the baseline are chosen from this scan below.
    scan: dict[str, source_scan_queries.ScannedSource] | None
    try:
        scan = source_scan_queries.scan_sources(D, D.build, cfg.state, keep_apart=True, mtimes_from=D.src)
    except OSError:
        scan = None
    else:
        compiled_at = source_scan_queries.newest_copied(D, scan, cfg.state, compiled_at)
    main_rel = PurePosixPath(D.main_rel.as_posix())

    # The no-change skip: the recipe of the build on screen (its page folder's recipe.json: dpi, main file, switches, and
    # the files it read with their digest) still holds over the copy and the machine now, and no file came that it
    # would have read instead, after an ok last build - so its pages are what this build would make, whatever else
    # changed in the folder. The published PDF and SyncTeX must also be plain files. A build on screen without a .fls or
    # a recipe (recorder off, an older Limn) is rebuilt.
    digest_now = reads_digest(D.build, stored_reads, digest=copy_digest(D)) if stored_reads is not None else None
    # latexmk knows no file that a run looked for in vain, so a warm copy with a new one would be up to date to it.
    changed_reads = stored is not None and digest_now is not None and stored.digest != digest_now
    unread = None if stored is None else stored.unread
    came = stored_reads is not None and not changed_reads and came_in_copy(D, stored_reads, unread)
    magic = magic_mode(D)
    cold_now = cold_digest(D, () if stored is None else stored.styles, magic)
    args = latexmk_args(D, magic)
    pages = len(list(cur.glob("page-*.png")))
    holds = digest_now is not None and warm.recipe_matches(stored, cfg.dpi, main_rel, args, digest_now, cold_now)
    if not force and scan is not None and holds and not came:
        cur_reads = source_scan_queries.read_in_scan(scan, build_inputs_queries.build_inputs(D, cur.name))
        seen = source_scan_queries.fingerprint_of(source_scan_queries.without_apart(D, scan, cur_reads))
        if (
            pages
            and signature(cur / D.pdf_name) is not None
            and signature(cur / (D.main.stem + ".synctex.gz")) is not None
            and warm.made_last(build_history_store.load_builds(D), cur.name)
        ):
            compiled_at = max(compiled_at, source_scan_queries.newest_read_apart(D, scan, cur_reads))
            head = keep_head(D, built_head)
            D.freshness.forget()  # the copy moved on without new pages
            return BuildUnchanged(round(time.time() - t0, 1), pulled, compiled_at, seen, head, cur.name, pages)

    # Go cold on a recipe-level change: what latexmk does not track - an rc file, the toolchain PATH gives, a side tool's
    # style file - differs from the build on screen (or that build left no recipe), so the kept byproducts may not meet
    # this run: latexmk would find its targets up to date and keep the old PDF.
    # Only a copy that kept byproducts holds any: without them (the manuscript ships a file of a byproduct's name, a
    # main.bbl or main.dvi), the copy step removed every file the manuscript lacks, and that file is the manuscript's.
    # The same when the text prints a picture of the PDF's name: TeX would find the last build's PDF before it.
    good, given_back = D.good.take(), False
    if not force and keep:
        if (
            stored is None
            or warm.goes_cold(stored, cold_now)
            or prints_its_own_name(D, stored_reads)
            or good is None
            and _left_unfinished(D, cur)
        ):
            clear_byproducts(D)
        elif good is None:
            hold(D, keep, stored.styles, stored.cold, taken)
        elif good.taken != taken and good.cold == cold_digest(D, good.styles, magic):
            give_back(D, good.files, keep)
            give_back(D, good.files, _kept(D))  # its chapters, which the main file's .aux names
            given_back = True

    names = [D.main.stem + suffix for suffix in (".pdf", ".synctex.gz", ".log", ".aux", ".fls", ".bbl", ".ilg", ".blg")]
    # What the outputs were before latexmk: the copy can hold the last build's (warm), so "written by this run" is a
    # changed file, not a recent mtime - a build that fails a second after the last one must not pass its PDF off.
    before = {name: _signature_below(D, name) for name in names}

    document_store.state_update(D, phase="latex")
    # latexmk can skip hashing a source whose size and whole-second mtime match its database. Limn's recorded-input
    # digest compares the copy's bytes, so a changed digest must force rules even for that metadata collision. Without
    # trusted reads (recorder off or a shipped .fls), the same shortcut is unproven and must also force rules. -g keeps
    # warm byproducts; dpi-only rebuilds with unchanged trusted reads still reuse the PDF without compiling. latexmk does
    # not track SyncTeX either: a warm copy that lost it would be up to date to latexmk and the run would end no_synctex,
    # so a missing SyncTeX also forces rules.
    lost_synctex = before[D.main.stem + ".synctex.gz"] is None
    rerun = ["-g"] if digest_now is None or changed_reads or came or lost_synctex else []
    began = run_mark(D)

    # A single document runs in the build root as before; a --doc document runs in the folder holding its main .tex (Doc.out).
    # Without a standard input TeX ends when it is interrupted, where it would ask a terminal what to do.
    def latexmk(*force_rules: str) -> tuple[int | None, str, bool]:
        """Run latexmk on the copy: its exit code, what it printed, and whether it ran out of time."""
        return run_logged(
            ["latexmk", *args, *force_rules, main_argument(D.main.name)],
            D.out,
            cfg.timeout,
            env=latexmk_env(D),
            stdin=subprocess.DEVNULL,
            give_up=waiting,
        )

    def vouches(printed: str, rc: int | None, timed_out: bool, pdf_now: tuple[int, int, int] | None) -> bool:
        """What latexmk printed vouches for the PDF that was in the copy before the run (warm.vouched)."""
        return warm.vouched(
            printed, D.main.stem, bool(keep), rc, timed_out, before[D.main.stem + ".pdf"], pdf_now, is_file_in(D.out)
        )

    rc, out, timed_out = latexmk(*rerun)
    # A latexmk that compiled nothing and does not say of what in words known here (4.67 names no target at all) is asked
    # to compile: then the PDF is this run's or there is none.
    idle = bool(keep) and not rerun and rc == 0 and not timed_out and not warm.ran_a_rule(out)
    if idle and not waiting.ended and not vouches(out, rc, timed_out, _signature_below(D, D.main.stem + ".pdf")):
        rc, out, timed_out = latexmk("-g")
    if waiting.ended:
        return _MadeWay()

    def written(f: Path) -> bool:
        """f is a plain file this latexmk run wrote (it is new or changed since before the run)."""
        now = outputs.signatures.get(f.name)
        return now is not None and now != before[f.name]

    def told() -> _RunSaid:
        """What the latexmk that just ended says of itself, read from what was taken of it."""
        return _RunSaid(
            printed=out,
            log=texlog if written(texlog) else None,
            recorder=build_inputs_queries.read_recorder(fls) if written(fls) else None,
            bibliography=read_text(blg) if written(blg) else None,
            entries=read_text(bbl) if bbl.name in outputs.signatures else None,
        )

    # From here on every output is read where the manuscript's code cannot put a link in its place.
    outputs = _take_outputs(D, names)
    pdf, syn, texlog, aux, fls, bbl, ilg, blg = (outputs.folder / name for name in names)
    said = told()
    tex = _tex_errors(D, said)
    # The kept byproducts are another manuscript's: the .aux of a package that is gone, or a table of contents with a
    # command of its headings, is an error in one that is right. The .bbl of a .bib that is gone hides one that is wrong.
    # So a run that failed over them, that failed from those given back, or that printed such a .bbl is made once more
    # from nothing, and only what is then wrong is told.
    started_warm = before[D.main.stem + ".aux"] is not None
    old_entries = bool(keep) and before[bbl.name] is not None and tex_log_parse.lacks_a_database(out)
    misled = (given_back and rc != 0) or old_entries or _over_byproducts(D, keep, tex)
    if started_warm and misled and not timed_out:
        clear_byproducts(D)
        D.good.take()
        rc, out, timed_out = latexmk()
        if waiting.ended:
            return _MadeWay()
        outputs = _take_outputs(D, names)
        said = told()
        tex = _tex_errors(D, said)
    with contextlib.suppress(OSError):
        atomic_write(D.dir / "build.log", out)
    tail = "\n".join(out.splitlines()[-40:])[-4000:]
    if (advice := lacking_advice(out)) is not None:
        tail = "%s\n%s" % (tail, advice)
    errors = _errors_of_run(D, scan or {}, said, tex)

    # A warm copy where latexmk compiled nothing: the PDF, SyncTeX and .aux it left are the last run's, which matched the
    # manuscript then and still do. latexmk prints its up-to-date line after every successful run, so the line alone
    # proves nothing: this run must have left the PDF untouched, and latexmk's target must be exactly <main>.pdf
    # (warm.vouched; an $out_dir or -jobname names another).
    settled = vouches(out, rc, timed_out, outputs.signatures.get(pdf.name))

    def current(f: Path) -> bool:
        """f is a plain file this run wrote, or one that latexmk vouched for (settled)."""
        return written(f) or (settled and f.name in outputs.signatures)

    def as_on_screen(f: Path) -> bool:
        """f has the bytes of the file of its name published with the build on screen."""
        try:
            return f.read_bytes() == (cur / f.name).read_bytes()
        except OSError:
            return False

    # What this run read: the files of another document that the manuscript uses - a figure-set file, another LaTeX
    # document's main file - count as part of it. Only a recorder file this run wrote says so - a main.fls shipped with
    # the manuscript is the copy's, not latexmk's - and only the files the scan before latexmk had. When latexmk vouched
    # for the copy, its kept .fls counts only if it is the one published with the build on screen; otherwise none is
    # published, and the next rebuild cannot skip. Without one the run is read as a query will read its pages
    # (build_inputs_queries.unrecorded_inputs). A damaged recorder file must not fail a build that made its pages.
    recorder: Path | None = fls if written(fls) or (settled and as_on_screen(fls)) else None
    recorded: frozenset[str] = frozenset()
    if not D.apart.empty:
        try:
            recorded = (
                build_inputs_queries.recorded_inputs(D, recorder)
                if recorder is not None
                else build_inputs_queries.unrecorded_inputs(D)
            )
        except (OSError, ValueError):
            recorded = build_inputs_queries.unrecorded_inputs(D)
    src_hash = None
    if scan is not None:
        reads = source_scan_queries.read_in_scan(scan, recorded)
        compiled_at = max(compiled_at, source_scan_queries.newest_read_apart(D, scan, reads))
        src_hash = source_scan_queries.fingerprint_of(source_scan_queries.without_apart(D, scan, reads))
    else:  # no scan to take the mtimes from: those measured when the build started
        compiled_at = max([compiled_at, *(apart_mtimes[rel] for rel in recorded if rel in apart_mtimes)])

    def failed(kind: OutputFailureKind, detail: str = "") -> BuildFailed:
        """This build's failure of `kind`, with latexmk's last lines and what it compiled."""
        return BuildFailed(kind, detail, tail, errors, round(time.time() - t0, 1), pulled, compiled_at, src_hash)

    if timed_out or not current(pdf):
        return failed("timeout" if timed_out else "no_pdf")
    if not current(syn):
        return failed("no_synctex")
    extra = [syn]
    if current(aux):
        extra.append(aux)
    fls_text = build_inputs_queries.read_recorder(recorder) if recorder is not None else None
    made: warm.Reads | None = None
    late: frozenset[str] = frozenset()
    if recorder is not None and fls_text is not None:
        # what this build read, kept with its pages (build_inputs_queries.build_inputs reads it back)
        extra.append(recorder)
        made, late = build_reads(D, fls_text, began)
        # The bibliography this build printed, for a drag on an entry (built_source.references_of). Asked of the .fls and not
        # of `written`: a run that prints the last run's .bbl again starts no bibtex.
        if warm.fls_lists(fls_text, D.out, bbl.name) and bbl.name in outputs.signatures:
            extra.append(bbl)
    # How this build made its pages, for the next build: its cold digest always (a document with the recorder off stays
    # warm on .tex edits), and what it read only with its .fls (no skip without one).
    logs = [read_text(log) for log in (ilg, blg)]
    styles = resolve_styles(D, warm.log_styles(*logs), made.inside if made is not None else frozenset())
    recipe = warm.recipe(
        cfg.dpi,
        main_rel,
        args,
        made,
        reads_digest(D.build, made, late, copy_digest(D)) if made is not None else None,
        styles,
        cold_digest(D, styles, magic),
        seen_unread(D, made, began) if made is not None else None,
    )
    notes = {warm.RECIPE_NAME: json.dumps(recipe, ensure_ascii=False)}
    if current(aux):
        rows = _contents(D, aux)
        if rows:
            notes[page_folder_store.CONTENTS_NAME] = rows
    if scan is not None:
        # The lines SyncTeX numbers: the copy's files as latexmk left them, kept with the pages for later picks - the
        # manuscript's text sources this build read, and whatever else its SyncTeX names as an input.
        inputs = synctex_named(D, syn, scan)
        kept = built_source.collect(D.build, sources_read(D, scan, made), inputs)
        notes[built_source.SOURCE_NAME] = built_source.encode(kept, inputs)
    newdir = render_pages(
        D,
        pdf,
        extra,
        cfg.dpi,
        notes=notes,
        remember_geometry=cfg.remember_geometry,
        beside=lambda folder: synctex_pieces.write_pieces(syn, folder),
    )
    if isinstance(newdir, PagesNotRendered):
        return failed(newdir.kind, newdir.detail)
    # the manuscript is measured against this build's recorder file from the moment the pointer names its pages
    head_short = commit_pages(D, newdir, lambda: source_mtime_store.expire_src_mtime(D), head=built_head)
    pages = len(list(newdir.glob("page-*.png")))
    elapsed_s = round(time.time() - t0, 1)
    if errors:
        return BuildOkWithErrors(errors, tail, elapsed_s, pulled, compiled_at, src_hash, head_short, newdir.name, pages)
    return BuildOk(tail, elapsed_s, pulled, compiled_at, src_hash, head_short, newdir.name, pages)
