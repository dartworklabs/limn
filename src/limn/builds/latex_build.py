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
from typing import NamedTuple, TypeAlias, final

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
    STRAYS,
    BuildAborted,
    BuildFailed,
    BuildOk,
    BuildOkWithErrors,
    BuildUnchanged,
    CopyFailed,
    FinishedBuild,
    Json,
    LatexError,
    OutputFailureKind,
    PagesNotRendered,
)
from limn.platform import synctex_pieces
from limn.platform.files import atomic_write, folder_below, opened_below, read_below, stat_below
from limn.platform.process import run_logged
from limn.platform.text import split_lines
from limn.runtime.documents import GoodByproducts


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


def _elapsed(t0: float) -> float:
    """The seconds since t0, as an outcome tells them."""
    return round(time.time() - t0, 1)


@dataclass(frozen=True)
class _Copy:
    """The manuscript as this build took it: the record of the pull before it (None without one) and the commit checked out
    then, its mtime right before the copy (the files another document owns apart, each with its own), the signature of
    the files taken and the byproducts of the last build that the copy kept (_kept)."""

    pulled: Json | None
    head: str
    src_mtime: float
    apart_mtimes: Mapping[str, float]
    signature: bytes
    kept: tuple[str, ...]


def _take_copy(
    D: BuildDoc, cfg: BuildConfig, pull: Checkout | None, attempted: Callable[[bytes], None], t0: float
) -> _Copy | CopyFailed:
    """Pull when there is a pull, and copy the manuscript to the build folder; attempted hears the signature right before
    the copy. t0: when the build began.

    --git-pull fast-forwards to remote main before the copy step (docs/handbook/build-sync.md §pull 단계), and no other
    pull moves the checkout until the copy is made: the commit read here is the one this build compiles."""
    if pull is not None:
        document_store.state_update(D, phase="pull")
    with pull() if pull is not None else contextlib.nullcontext(None) as pulled:
        if pull is not None:
            document_store.state_update(D, phase="copy")
        if cfg.sealed and D.strays():  # the pull may have put a link there
            return CopyFailed(STRAYS, _elapsed(t0), pulled, 0.0)
        head = checked_out_head(D)
        # mtime of the manuscript this build will actually compile - after the pull if there was one (a
        # fast-forward can bump the .tex mtime), otherwise measured now (right before the copy). run_tracked()
        # commits this value to built_src_mtime/history - using the build start time (before the pull) instead
        # caused the new mtime from the pull to be misread as "not built yet", leaving the "manuscript modified"
        # badge on even right after a success.
        # The files another document owns count only once latexmk has said this build read them (_as_read), not
        # because the build on screen read them.
        src_mtime, apart_mtimes = source_mtime_store.src_mtime_reading_none_apart(D, cfg.state)
        kept = _kept(D)
        taken = copied_signature(D, cfg.state)  # before the copy: an edit during it is another input
        attempted(taken)
        try:
            copy_manuscript(D.src, D.build, cfg.state, kept, sealed=cfg.sealed)
        except ManuscriptCopyError as e:
            return CopyFailed(str(e), _elapsed(t0), pulled, src_mtime)
    return _Copy(pulled, head, src_mtime, apart_mtimes, taken, kept)


_Scan: TypeAlias = Mapping[str, source_scan_queries.ScannedSource]
"""The manuscript's files by their path below the copy."""


def _scan_copy(D: BuildDoc, cfg: BuildConfig) -> _Scan | None:
    """The files this build compiles, as the copy holds them (the original can still change meanwhile); None when they
    cannot be read. The files another document owns are among them, because which of them the build reads is only known
    after latexmk; the fingerprint and the baseline are chosen from this scan (_as_read)."""
    try:
        return source_scan_queries.scan_sources(D, D.build, cfg.state, keep_apart=True, mtimes_from=D.src)
    except OSError:
        return None


def _as_read(D: BuildDoc, scan: _Scan, reads: frozenset[str], src_mtime: float) -> tuple[float, str]:
    """The mtime and the fingerprint of the manuscript that a build which read `reads` compiled, src_mtime being the
    newest of the manuscript's own files: a file another document owns counts only when the build read it."""
    in_scan = source_scan_queries.read_in_scan(scan, reads)
    return (
        max(src_mtime, source_scan_queries.newest_read_apart(D, scan, in_scan)),
        source_scan_queries.fingerprint_of(source_scan_queries.without_apart(D, scan, in_scan)),
    )


@dataclass(frozen=True)
class _OnScreen:
    """The build on screen, as its page folder tells of it: the folder, its recipe (None: it left none, as an older Limn
    did) and the files it read (None also without its .fls: the recorder was off)."""

    folder: Path
    stored: warm.Recipe | None
    reads: warm.Reads | None


def _on_screen(D: BuildDoc) -> _OnScreen:
    """The build whose pages D shows now."""
    folder = document_store.cur_pages(D)
    stored = stored_recipe(folder)
    recorded = (folder / (D.main.stem + ".fls")).is_file()
    return _OnScreen(folder, stored, stored.reads if stored is not None and recorded else None)


def _held_digest(D: BuildDoc, screen: _OnScreen) -> str | None:
    """The digest of the files the build on screen read, when the copy holds them as that build read them and no file came
    that it would have read instead; None when that is not so, or not known.

    latexmk cannot tell by itself: it knows no file that a run looked for in vain, so a warm copy with a new one would be
    up to date to it, and it can skip hashing a source whose size and whole-second mtime match its database."""
    if screen.stored is None or screen.reads is None:
        return None
    digest = reads_digest(D.build, screen.reads, digest=copy_digest(D))
    if digest != screen.stored.digest or came_in_copy(D, screen.reads, screen.stored.unread):
        return None
    return digest


@dataclass(frozen=True)
class _Setup:
    """What latexmk runs with besides the manuscript's text: the engine line of the main file (magic_mode), its switches,
    and the cold_digest of what it does not track."""

    magic: int | None
    args: tuple[str, ...]
    cold: str


def _setup(D: BuildDoc, stored: warm.Recipe | None) -> _Setup:
    """The setup of a latexmk that ran on the copy now, with the side tools' styles of the stored recipe."""
    magic = magic_mode(D)
    cold = cold_digest(D, () if stored is None else stored.styles, magic)
    return _Setup(magic, latexmk_args(D, magic), cold)


def _main_rel(D: BuildDoc) -> PurePosixPath:
    """The main file below the build root, as a recipe names it."""
    return PurePosixPath(D.main_rel.as_posix())


def _page_count(folder: Path) -> int:
    """How many page pictures a page folder holds."""
    return len(list(folder.glob("page-*.png")))


def _still_stands(D: BuildDoc, dpi: int, screen: _OnScreen, setup: _Setup, held: str) -> bool:
    """Whether the pages on screen are what this build would make, whatever else changed in the folder: the recipe of the
    build on screen (dpi, main file, switches, and the files it read, whose digest `held` is) holds over the copy and
    the machine now, that build was the last one and ok, and its PDF and SyncTeX are plain files. A build on screen
    without a .fls or a recipe is rebuilt."""
    return (
        warm.recipe_matches(screen.stored, dpi, _main_rel(D), setup.args, held, setup.cold)
        and any(screen.folder.glob("page-*.png"))
        and signature(screen.folder / D.pdf_name) is not None
        and signature(screen.folder / (D.main.stem + ".synctex.gz")) is not None
        and warm.made_last(build_history_store.load_builds(D), screen.folder.name)
    )


def _keep_pages(
    D: BuildDoc, copy: _Copy, scan: _Scan, screen: _OnScreen, src_mtime: float, t0: float
) -> BuildUnchanged:
    """Leave the pages on screen standing for the commit and the manuscript of this copy."""
    built_mtime, seen = _as_read(D, scan, build_inputs_queries.build_inputs(D, screen.folder.name), src_mtime)
    head = keep_head(D, copy.head)
    D.freshness.forget()  # the copy moved on without new pages
    return BuildUnchanged(
        _elapsed(t0), copy.pulled, built_mtime, seen, head, screen.folder.name, _page_count(screen.folder)
    )


def _meet_byproducts(D: BuildDoc, good: GoodByproducts | None, copy: _Copy, screen: _OnScreen, setup: _Setup) -> bool:
    """Make the byproducts the copy kept fit to start from; whether those of the last good build (`good`, None when the last
    build was it) were given back to it.

    Go cold on a recipe-level change: what latexmk does not track - an rc file, the toolchain PATH gives, a side tool's
    style file - differs from the build on screen (or that build left no recipe), so the kept byproducts may not meet
    this run: latexmk would find its targets up to date and keep the old PDF. The same when the text prints a picture of
    the PDF's name: TeX would find the last build's PDF before it.
    Only for a copy that kept byproducts: without them (the manuscript ships a file of a byproduct's name, a main.bbl or
    main.dvi), the copy step removed every file the manuscript lacks, and that file is the manuscript's."""
    stored = screen.stored
    if (
        stored is None
        or warm.goes_cold(stored, setup.cold)
        or prints_its_own_name(D, screen.reads)
        or good is None
        and _left_unfinished(D, screen.folder)
    ):
        clear_byproducts(D)
        return False
    if good is None:
        hold(D, copy.kept, stored.styles, stored.cold, copy.signature)
        return False
    if good.taken == copy.signature or good.cold != cold_digest(D, good.styles, setup.magic):
        return False
    give_back(D, good.files, copy.kept)
    give_back(D, good.files, _kept(D))  # its chapters, which the main file's .aux names
    return True


class _Ended(NamedTuple):
    """How a latexmk ended: its exit code, what it printed, and whether it ran out of time."""

    rc: int | None
    printed: str
    timed_out: bool


@dataclass(frozen=True)
class _Latexmk:
    """latexmk on one build's copy, with the switches and the time that build gives it. A single document runs in the build
    root; a --doc document runs in the folder holding its main .tex (Doc.out)."""

    doc: BuildDoc
    args: tuple[str, ...]
    timeout: int
    waiting: _Waiting

    def __call__(self, *force_rules: str) -> _Ended:
        """Run it. Without a standard input TeX ends when it is interrupted, where it would ask a terminal what to do."""
        return _Ended(
            *run_logged(
                ["latexmk", *self.args, *force_rules, main_argument(self.doc.main.name)],
                self.doc.out,
                self.timeout,
                env=latexmk_env(self.doc),
                stdin=subprocess.DEVNULL,
                give_up=self.waiting,
            )
        )


_Signature: TypeAlias = tuple[int, int, int]
"""A file's mtime in nanoseconds, its size and its inode (signature)."""

_OUTPUT_SUFFIXES = (".pdf", ".synctex.gz", ".log", ".aux", ".fls", ".bbl", ".ilg", ".blg")


@dataclass(frozen=True)
class _Start:
    """What the copy held when latexmk began: whether it kept byproducts, and the signature of each output of the main file
    by its suffix (None: there was none). The copy can hold the last build's (warm), so "written by this run" is a
    changed file, not a recent mtime - a build that fails a second after the last one must not pass its PDF off."""

    warm_copy: bool
    outputs: Mapping[str, _Signature | None]


def _vouched(D: BuildDoc, start: _Start, ended: _Ended, pdf_now: _Signature | None) -> bool:
    """What latexmk printed vouches for the PDF that was in the copy before the run (warm.vouched)."""
    return warm.vouched(
        ended.printed,
        D.main.stem,
        start.warm_copy,
        ended.rc,
        ended.timed_out,
        start.outputs[".pdf"],
        pdf_now,
        is_file_in(D.out),
    )


@dataclass(frozen=True)
class _RunOutputs:
    """What a latexmk run left of the main file, by suffix (_OUTPUT_SUFFIXES), against what the copy held before it.

    settled: a warm copy where latexmk compiled nothing. The PDF, SyncTeX and .aux in it are the last run's, which matched
    the manuscript then and still do. latexmk prints its up-to-date line after every successful run, so the line alone
    proves nothing: this run must have left the PDF untouched, and latexmk's target must be exactly <main>.pdf
    (warm.vouched; an $out_dir or -jobname names another)."""

    stem: str
    before: Mapping[str, _Signature | None]
    taken: Outputs
    settled: bool

    def file(self, suffix: str) -> Path:
        """Where the output is, or would be: taken out of the copy, so the manuscript's code cannot put a link in its place."""
        return self.taken.folder / (self.stem + suffix)

    def has(self, suffix: str) -> bool:
        """Whether the copy held the output after the run."""
        return self.stem + suffix in self.taken.signatures

    def wrote(self, suffix: str) -> bool:
        """Whether the output is a plain file this run wrote: new, or changed since before the run."""
        now = self.taken.signatures.get(self.stem + suffix)
        return now is not None and now != self.before[suffix]

    def current(self, suffix: str) -> bool:
        """Whether the output is a plain file this run wrote, or one that latexmk vouched for (settled)."""
        return self.wrote(suffix) or (self.settled and self.has(suffix))


@dataclass(frozen=True)
class _Run:
    """A latexmk run that ended by itself or by its time: how, what it left, what it says of itself, and TeX's own errors
    in that."""

    ended: _Ended
    outputs: _RunOutputs
    said: _RunSaid
    tex: list[tex_log_parse.LoggedError]


def _run_of(D: BuildDoc, start: _Start, ended: _Ended) -> _Run:
    """The run that ended so, read from its outputs, which are taken out of the copy first."""
    stem = D.main.stem
    taken = _take_outputs(D, [stem + suffix for suffix in _OUTPUT_SUFFIXES])
    settled = _vouched(D, start, ended, taken.signatures.get(stem + ".pdf"))
    outputs = _RunOutputs(stem, start.outputs, taken, settled)
    said = _RunSaid(
        printed=ended.printed,
        log=outputs.file(".log") if outputs.wrote(".log") else None,
        recorder=build_inputs_queries.read_recorder(outputs.file(".fls")) if outputs.wrote(".fls") else None,
        bibliography=read_text(outputs.file(".blg")) if outputs.wrote(".blg") else None,
        entries=read_text(outputs.file(".bbl")) if outputs.has(".bbl") else None,
    )
    return _Run(ended, outputs, said, _tex_errors(D, said))


def _run_once(D: BuildDoc, latexmk: _Latexmk, start: _Start, proven: bool) -> _Ended:
    """Run latexmk over the copy as it is, from its byproducts where they serve. proven: the copy is known to hold what the
    build on screen read (_held_digest).

    When it does not, a file changed in a way latexmk may not see, so its rules are forced: -g keeps warm byproducts, and
    dpi-only rebuilds with unchanged trusted reads still reuse the PDF without compiling. latexmk does not track SyncTeX
    either: a warm copy that lost it would be up to date to latexmk and the run would end no_synctex, so a missing SyncTeX
    also forces rules. A latexmk that compiled nothing and does not say of what in words known here (4.67 names no target
    at all) is asked to compile: then the PDF is this run's or there is none."""
    if not proven or start.outputs[".synctex.gz"] is None:
        return latexmk("-g")
    ended = latexmk()
    idle = start.warm_copy and ended.rc == 0 and not ended.timed_out and not warm.ran_a_rule(ended.printed)
    if idle and not latexmk.waiting.ended and not _vouched(D, start, ended, _signature_below(D, D.main.stem + ".pdf")):
        return latexmk("-g")
    return ended


def _was_misled(D: BuildDoc, copy: _Copy, start: _Start, run: _Run, given_back: bool) -> bool:
    """Whether the byproducts a run started from are another manuscript's, so that its errors or its pages may be theirs:
    the .aux of a package that is gone, or a table of contents with a command of its headings, is an error in one that is
    right. The .bbl of a .bib that is gone hides one that is wrong. So it is a run that failed over them, that failed
    from those given back, or that printed such a .bbl. A run whose time is up is not asked for another."""
    if start.outputs[".aux"] is None or run.ended.timed_out:
        return False
    old_entries = (
        start.warm_copy and start.outputs[".bbl"] is not None and tex_log_parse.lacks_a_database(run.ended.printed)
    )
    return (given_back and run.ended.rc != 0) or old_entries or _over_byproducts(D, copy.kept, run.tex)


def _run_latexmk(
    D: BuildDoc, latexmk: _Latexmk, copy: _Copy, start: _Start, proven: bool, given_back: bool
) -> _Run | _MadeWay:
    """Compile the copy: the run whose outputs count. One that its byproducts misled (_was_misled) is made once more from
    nothing, and only what is then wrong is told. given_back: the byproducts are those of the last good build."""
    ended = _run_once(D, latexmk, start, proven)
    if latexmk.waiting.ended:
        return _MadeWay()
    run = _run_of(D, start, ended)
    if not _was_misled(D, copy, start, run, given_back):
        return run
    clear_byproducts(D)
    D.good.take()
    ended = latexmk()
    return _MadeWay() if latexmk.waiting.ended else _run_of(D, start, ended)


def _last_lines(printed: str) -> str:
    """The last lines of what latexmk printed, as an outcome carries them, with the advice on what the TeX container lacks."""
    tail = "\n".join(printed.splitlines()[-40:])[-4000:]
    advice = lacking_advice(printed)
    return tail if advice is None else "%s\n%s" % (tail, advice)


def _recorder_of(outputs: _RunOutputs, screen: _OnScreen) -> Path | None:
    """The recorder file that says what this run read, or None. Only one this run wrote does - a main.fls shipped with the
    manuscript is the copy's, not latexmk's. When latexmk vouched for the copy, its kept .fls counts only if it has the
    bytes of the one published with the build on screen; otherwise none is published, and the next rebuild cannot skip."""
    fls = outputs.file(".fls")
    if outputs.wrote(".fls"):
        return fls
    try:
        kept = outputs.settled and fls.read_bytes() == (screen.folder / fls.name).read_bytes()
    except OSError:
        return None
    return fls if kept else None


def _apart_reads(D: BuildDoc, recorder: Path | None) -> frozenset[str]:
    """The files this run read of those another document owns, among others: a figure-set file, another LaTeX document's
    main file count as part of the manuscript that uses them. None when nothing is set apart.

    Without a recorder file the run is read as a query will read its pages (build_inputs_queries.unrecorded_inputs). A
    damaged one must not fail a build that made its pages."""
    if D.apart.empty:
        return frozenset()
    if recorder is not None:
        with contextlib.suppress(OSError, ValueError):
            return build_inputs_queries.recorded_inputs(D, recorder)
    return build_inputs_queries.unrecorded_inputs(D)


@dataclass(frozen=True)
class _Compiled:
    """What every outcome after latexmk tells: when the build began, the pull before it and the commit it compiled,
    latexmk's last lines, the errors of the run, and the mtime and the fingerprint (None: the copy could not be scanned)
    of the manuscript compiled."""

    t0: float
    pulled: Json | None
    head: str
    tail: str
    errors: list[LatexError]
    src_mtime: float
    src_hash: str | None

    def failed(self, kind: OutputFailureKind, detail: str = "") -> BuildFailed:
        """This build's failure of `kind`."""
        return BuildFailed(
            kind, detail, self.tail, self.errors, _elapsed(self.t0), self.pulled, self.src_mtime, self.src_hash
        )

    def published(self, head: str, folder: Path) -> BuildOk | BuildOkWithErrors:
        """This build's success: its pages are in `folder`, whose head.txt names `head`."""
        pages = _page_count(folder)
        elapsed_s = _elapsed(self.t0)
        if self.errors:
            return BuildOkWithErrors(
                self.errors,
                self.tail,
                elapsed_s,
                self.pulled,
                self.src_mtime,
                self.src_hash,
                head,
                folder.name,
                pages,
            )
        return BuildOk(self.tail, elapsed_s, self.pulled, self.src_mtime, self.src_hash, head, folder.name, pages)


@dataclass(frozen=True)
class _Recorded:
    """What the run's recorder file says: the file, its text, the files the build read, and those of them outside the copy
    that were saved while it ran."""

    file: Path
    text: str
    reads: warm.Reads
    late: frozenset[str]


def _recorded(D: BuildDoc, recorder: Path | None, began: int) -> _Recorded | None:
    """What the recorder file says of the run that started at the change time `began` (run_mark); None without one, or for
    one that cannot be read."""
    text = None if recorder is None else build_inputs_queries.read_recorder(recorder)
    if recorder is None or text is None:
        return None
    reads, late = build_reads(D, text, began)
    return _Recorded(recorder, text, reads, late)


def _files_beside(D: BuildDoc, outputs: _RunOutputs, recorded: _Recorded | None) -> list[Path]:
    """The outputs kept with the pages, besides the PDF: SyncTeX, the .aux, what this build read
    (build_inputs_queries.build_inputs reads it back), and the bibliography it printed, for a drag on an entry
    (built_source.references_of). That one is asked of the .fls and not of what the run wrote: a run that prints the last
    run's .bbl again starts no bibtex."""
    files = [outputs.file(".synctex.gz")]
    if outputs.current(".aux"):
        files.append(outputs.file(".aux"))
    if recorded is not None:
        files.append(recorded.file)
        if outputs.has(".bbl") and warm.fls_lists(recorded.text, D.out, D.main.stem + ".bbl"):
            files.append(outputs.file(".bbl"))
    return files


def _recipe_of(
    D: BuildDoc, dpi: int, setup: _Setup, outputs: _RunOutputs, recorded: _Recorded | None, began: int
) -> dict[str, object]:
    """How this build made its pages, for the next build: its cold digest always (a document with the recorder off stays
    warm on .tex edits), and what it read only with its .fls (no skip without one)."""
    logs = [read_text(outputs.file(suffix)) for suffix in (".ilg", ".blg")]
    made = None if recorded is None else recorded.reads
    styles = resolve_styles(D, warm.log_styles(*logs), frozenset() if made is None else made.inside)
    return warm.recipe(
        dpi,
        _main_rel(D),
        setup.args,
        made,
        None if recorded is None else reads_digest(D.build, recorded.reads, recorded.late, copy_digest(D)),
        styles,
        cold_digest(D, styles, setup.magic),
        None if made is None else seen_unread(D, made, began),
    )


def _source_lines(D: BuildDoc, outputs: _RunOutputs, scan: _Scan, made: warm.Reads | None) -> str:
    """The lines SyncTeX numbers, for later picks: the copy's files as latexmk left them - the manuscript's text sources
    this build read (`made`), and whatever else its SyncTeX names as an input."""
    inputs = synctex_named(D, outputs.file(".synctex.gz"), scan)
    kept = built_source.collect(D.build, sources_read(D, scan, made), inputs)
    return built_source.encode(kept, inputs)


def _publish(
    D: BuildDoc,
    cfg: BuildConfig,
    outputs: _RunOutputs,
    files: list[Path],
    notes: Mapping[str, str],
    compiled: _Compiled,
) -> BuildOk | BuildOkWithErrors | BuildFailed:
    """Render the run's PDF into a new page folder with `files` and `notes` and swap the pointer to it."""
    syn = outputs.file(".synctex.gz")
    newdir = render_pages(
        D,
        outputs.file(".pdf"),
        files,
        cfg.dpi,
        notes=notes,
        remember_geometry=cfg.remember_geometry,
        beside=lambda folder: synctex_pieces.write_pieces(syn, folder),
    )
    if isinstance(newdir, PagesNotRendered):
        return compiled.failed(newdir.kind, newdir.detail)
    # the manuscript is measured against this build's recorder file from the moment the pointer names its pages
    head = commit_pages(D, newdir, lambda: source_mtime_store.expire_src_mtime(D), head=compiled.head)
    return compiled.published(head, newdir)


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
    match _take_copy(D, cfg, pull, attempted, t0):
        case CopyFailed() as failed:
            return failed
        case _Copy() as copy:
            pass
    scan = _scan_copy(D, cfg)
    src_mtime = (
        copy.src_mtime if scan is None else source_scan_queries.newest_copied(D, scan, cfg.state, copy.src_mtime)
    )

    screen = _on_screen(D)
    held = _held_digest(D, screen)
    setup = _setup(D, screen.stored)
    if not force and scan is not None and held is not None and _still_stands(D, cfg.dpi, screen, setup, held):
        return _keep_pages(D, copy, scan, screen, src_mtime, t0)

    good, given_back = D.good.take(), False
    if copy.kept and not force:
        given_back = _meet_byproducts(D, good, copy, screen, setup)
    start = _Start(bool(copy.kept), {suffix: _signature_below(D, D.main.stem + suffix) for suffix in _OUTPUT_SUFFIXES})
    document_store.state_update(D, phase="latex")
    began = run_mark(D)
    latexmk = _Latexmk(D, setup.args, cfg.timeout, _Waiting(D, cfg.state, copy.src_mtime, patience_s))
    match _run_latexmk(D, latexmk, copy, start, held is not None, given_back):
        case _MadeWay() as made_way:
            return made_way
        case _Run() as run:
            pass
    with contextlib.suppress(OSError):
        atomic_write(D.dir / "build.log", run.ended.printed)

    errors = _errors_of_run(D, scan or {}, run.said, run.tex)
    outputs = run.outputs
    recorder = _recorder_of(outputs, screen)
    apart = _apart_reads(D, recorder)
    if scan is None:  # no scan to take the mtimes from: those measured when the build started
        newest = max([src_mtime, *(copy.apart_mtimes[rel] for rel in apart if rel in copy.apart_mtimes)])
        src_hash = None
    else:
        newest, src_hash = _as_read(D, scan, apart, src_mtime)
    compiled = _Compiled(t0, copy.pulled, copy.head, _last_lines(run.ended.printed), errors, newest, src_hash)
    if run.ended.timed_out or not outputs.current(".pdf"):
        return compiled.failed("timeout" if run.ended.timed_out else "no_pdf")
    if not outputs.current(".synctex.gz"):
        return compiled.failed("no_synctex")

    recorded = _recorded(D, recorder, began)
    notes = {warm.RECIPE_NAME: json.dumps(_recipe_of(D, cfg.dpi, setup, outputs, recorded, began), ensure_ascii=False)}
    if outputs.current(".aux") and (rows := _contents(D, outputs.file(".aux"))):
        notes[page_folder_store.CONTENTS_NAME] = rows
    if scan is not None:
        notes[built_source.SOURCE_NAME] = _source_lines(D, outputs, scan, None if recorded is None else recorded.reads)
    return _publish(D, cfg, outputs, _files_beside(D, outputs, recorded), notes, compiled)
