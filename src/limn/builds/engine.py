"""Manuscript copy, LaTeX or Typst compilation and PDF page rendering for one build."""

import contextlib
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Set as AbstractSet
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from itertools import repeat
from pathlib import Path, PurePosixPath
from typing import BinaryIO, NamedTuple, TypeAlias, final

from limn.builds import (
    build_history_store,
    build_inputs_queries,
    built_source,
    document_store,
    engine_ask_parse,
    holds,
    mistake_parse,
    page_folder_store,
    png,
    source_list_queries,
    source_mtime_store,
    source_parse,
    source_scan_queries,
    tex_log_parse,
    typst_parse,
    warm,
)
from limn.builds.build_history_parse import PAGES_DIR_RE
from limn.builds.compiler_run import CompilerFailed, CompilerLate, CompilerRun, Produced
from limn.builds.document_store import BuildConfig, BuildDoc, Doc
from limn.builds.engine_ask_parse import EngineName, magic_pdf_mode
from limn.builds.source_list_queries import BUILD_EXCLUDE_DIRS
from limn.builds.tex_container_service import lacking_advice
from limn.builds.values import (
    BuildAborted,
    BuildBusy,
    BuildFailed,
    BuildOk,
    BuildOkWithErrors,
    BuildStarted,
    BuildUnchanged,
    CopyFailed,
    FinishedBuild,
    Json,
    LatexError,
    LineMapPhase,
    OutputFailureKind,
    PagesDrawn,
    PagesNotRendered,
)
from limn.platform import synctex, synctex_pieces, tex_names
from limn.platform.files import (
    atomic_write,
    folder_below,
    in_folder,
    opened_below,
    read_below,
    settle_tree,
    stat_below,
    state_in_source,
)
from limn.platform.git import run_git
from limn.platform.pdf import Box, page_report, paper_areas, special_pages
from limn.platform.process import ends_with_limn, run_logged
from limn.platform.text import split_lines
from limn.platform.tool_route import run_tool
from limn.runtime.documents import Doc as Manuscript, FileStamp, KeptFile

# The --git-pull step of a LaTeX build (the sync capability's checkout, injected by the composition root): entering it
# pulls and gives the pull record; until it is left, no other pull moves the checkout.
Checkout: TypeAlias = Callable[[], AbstractContextManager[Json]]


def _reads_none(_name: str) -> bool:
    """IsRead of a log whose TeX is not known to have read any file."""
    return False


def latex_errors(
    lines: Iterable[str],
    is_read: tex_log_parse.IsRead = _reads_none,
    manuscript: mistake_parse.Manuscript | None = None,
) -> list[LatexError]:
    """The first 5 errors of a TeX log's lines, each at the place in the manuscript it comes from (limn.builds.mistake_parse).
    Takes no more of lines than that needs."""
    errors = tex_log_parse.tex_errors(lines, is_read)
    return mistake_parse.mistakes(errors, manuscript or mistake_parse.Manuscript({}))


LOG_LINE = 1024  # bytes read of one line of TeX's log: an error keeps 200 characters
LOG_BLOCK = 1 << 20  # bytes of TeX's log searched for the next error at a time
_NUMBERED = re.compile(rb":\d+: ")
_RUNAWAY = "Runaway "  # begins the lines before an error in which TeX shows an argument it read on and on


def _first_error_in(text: bytes, is_read: tex_log_parse.IsRead) -> int | None:
    """Where the first line of text that begins an error, or what TeX shows before one, begins. Such a line stands behind a
    line end within text."""
    found = [at for sign in (b"\n! ", b"\n" + _RUNAWAY.encode()) if (at := text.find(sign)) >= 0]
    first = min(found, default=len(text))
    for number in _NUMBERED.finditer(text, 0, first):
        begins = text.rfind(b"\n", max(0, number.start() - LOG_LINE), number.start())
        if begins >= 0 and is_read(text[begins + 1 : number.start()].decode("utf-8", "replace")):
            return begins + 1
    return first + 1 if found else None


def _to_next_error(log: BinaryIO, is_read: tex_log_parse.IsRead) -> bool:
    """Move log from the start of a line to the start of the next line that begins an error, that one included. Whether
    there is one."""
    kept = b"\n"  # the unfinished line in front of the block, with the line end before it; b"" when it is too long to
    at = log.tell() - 1  # begin an error. at: where kept and the block begin in the log
    while block := log.read(LOG_BLOCK):
        text = kept + block
        found = _first_error_in(text, is_read)
        if found is not None:
            log.seek(at + found)
            return True
        last = text.rfind(b"\n")
        kept = text[last:] if last >= 0 and len(text) - last <= LOG_LINE else b""
        at += len(text) - len(kept)
    return False


def error_lines(log: Path, is_read: tex_log_parse.IsRead = _reads_none) -> Iterator[str]:
    """The lines of TeX's log that tex_errors has a use for, the first LOG_LINE bytes of each: every line that begins an
    error or shows a runaway argument, and the lines after it up to the first that its number cannot be in. Read as they
    are asked for: the log of a manuscript stuck in a printing loop is many GB long, and may be one line. Raises OSError."""
    with open(log, "rb") as f:
        left = 0
        while left or _to_next_error(f, is_read):
            piece = f.readline(LOG_LINE)
            if not piece:
                return
            text = piece.decode("utf-8", "replace")
            begins = text.startswith(_RUNAWAY) or tex_log_parse.error_at(text, is_read) is not None
            left = tex_log_parse.ERROR_LINE_WITHIN + 1 if begins else left - 1
            yield text
            while piece and not piece.endswith(b"\n"):
                piece = f.readline(LOG_LINE)


def _rsync_literal(name: str) -> str:
    """name as an rsync pattern that matches only itself: rsync reads a backslash as an escape only in a pattern that
    holds a wildcard (*, ?, [), so a name with one gets every wildcard and backslash escaped, and any other name is
    already literal."""
    if not any(c in name for c in "*?["):
        return name
    return re.sub(r"([*?\[\\])", r"\\\1", name)


class ManuscriptCopyError(Exception):
    """The build copy of the manuscript is incomplete or stale; the message says why (exit code, last error line)."""


def copy_manuscript(src: Path, dest: Path, state: Path, keep: tuple[str, ...] = ()) -> None:
    """Mirror the manuscript folder into the build folder, skipping BUILD_EXCLUDE_DIRS, *.synctex.gz and the state
    folder `state` when --state-dir puts it inside src (state_in_source).

    The state folder holds people.json, tokens.json (hashes), audit.jsonl and events.jsonl - not manuscript - and
    usually the build folder itself, which a copy would nest one level deeper on every build.
    keep are paths below dest (POSIX, limn.builds.warm.kept_paths) that the copy neither deletes nor overwrites: the
    last build's LaTeX byproducts and PDF, so latexmk runs warm, and a committed PDF of the same name never lands on the
    build's. Uses rsync -a --checksum --delete when it is installed (keep as anchored excludes; --checksum because a
    same-size edit within the second of the last copy passes rsync's size-and-mtime check, and the copy - now kept
    between builds - would keep the old text), otherwise rebuilds dest as a fresh tree copy around the kept files.

    Files that vanish while they are copied - an editor saving, a person's own git tidying .git up - are no failure of
    the copy: it is made again, COPY_ATTEMPTS times at most, and then has what took their place. When files of .git
    still vanish at the last one, the manuscript itself is whole and the copy stands.

    Raises ManuscriptCopyError when the copy cannot be trusted: rsync exits non-zero for another reason
    (a partial transfer exits 23 and skips --delete, leaving removed files behind), times out, the copy hits
    an OS error, or files of the manuscript go on vanishing. The caller must not compile dest after that.
    """
    gone = _copy_once(src, dest, state, keep)
    for _ in range(COPY_ATTEMPTS - 1):
        if not gone:
            return
        gone = _copy_once(src, dest, state, keep)
    lost = [name for name in gone if ".git" not in PurePosixPath(name).parts]
    if lost:
        raise ManuscriptCopyError("files kept vanishing while they were copied: %s" % ", ".join(lost[:3]))


COPY_ATTEMPTS = 3
COPY_TIMEOUT_S = 300  # seconds one pass of rsync may take
RSYNC_VANISHED = 24  # rsync's exit status when all that went wrong is that files it had listed were gone


def _run_rsync(command: list[str]) -> tuple[int, str]:
    """Run rsync for at most COPY_TIMEOUT_S: its exit status and what it wrote on standard error. It ends with the server
    (ends_with_limn): one that a stopped server left behind would go on writing an older manuscript into the folder the
    next server compiles. Raises subprocess.TimeoutExpired, and OSError when it cannot be started."""
    with ends_with_limn(
        lambda: subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
            start_new_session=True,
        )
    ) as process:
        _, said = process.communicate(timeout=COPY_TIMEOUT_S)
    return process.returncode, said


def _copy_once(src: Path, dest: Path, state: Path, keep: tuple[str, ...]) -> list[str]:
    """One pass of copy_manuscript: the files, below src, that were listed and gone when their turn came. The rest of
    the copy is whole then, and what src no longer has is out of dest."""
    rs = shutil.which("rsync")
    held = state_in_source(src, state)
    try:
        if rs:
            excl: list[str] = []
            for d in BUILD_EXCLUDE_DIRS:
                excl += ["--exclude", d + "/"]
            for parts in held:  # anchored at the transfer root: only that folder, never a same-named one elsewhere
                excl += ["--exclude", "/" + "/".join(_rsync_literal(part) for part in parts) + "/"]
            for rel in keep:  # anchored too: an excluded file is neither sent nor deleted
                excl += ["--exclude", "/" + "/".join(_rsync_literal(part) for part in rel.split("/"))]
            command = [rs, "-a", "--checksum", "--delete", *excl, "--exclude", "*.synctex.gz"]
            code, said = _run_rsync([*command, str(src) + "/", str(dest) + "/"])
            if code == RSYNC_VANISHED:
                return _vanished(said, src)
            if code != 0:
                last = (said.strip().splitlines() or ["(no message)"])[-1]
                raise ManuscriptCopyError("rsync exit %d: %s" % (code, last))
        else:  # must still work without rsync
            if dest.is_dir():
                _clear_except(dest, (), frozenset(keep))
            try:
                shutil.copytree(src, dest, ignore=_copy_ignore(src, state, frozenset(keep)), dirs_exist_ok=True)
            except shutil.Error as e:
                gone = _gone_from(e.args, src)
                if gone is None:
                    raise
                return gone
        return []
    except subprocess.TimeoutExpired as e:
        raise ManuscriptCopyError(
            "%d초 안에 끝나지 않았습니다. 원고가 쓰지 않는 큰 파일(데이터, 모델, 영상)은 원고 폴더 밖으로 옮기세요."
            % COPY_TIMEOUT_S
        ) from e
    except OSError as e:
        raise ManuscriptCopyError(str(e)) from e


def _vanished(said: str, src: Path) -> list[str]:
    """The files below src that rsync said had vanished, or its last words when it named none. rsync writes the letters
    of a path its locale cannot print as numbers, so src is taken off by its number of folders."""
    names = [line.split('"')[1] for line in said.splitlines() if ' has vanished: "' in line]
    below = ["/".join(PurePosixPath(name).parts[len(src.parts) :]) for name in names]
    return below or [(said.strip().splitlines() or ["(no message)"])[-1]]


def _gone_from(failed: tuple[object, ...], src: Path) -> list[str] | None:
    """The files and folders below src that copytree listed and did not find when their turn came, from what its
    shutil.Error is made of (its args): a list of (source, target, reason). None when anything else went wrong as well - a link that
    leads nowhere fails with the same reason, and is there."""
    gone: list[str] = []
    match failed:
        case (rows,) if source_parse.is_list(rows):
            pass
        case tuple():
            return None
    for row in rows:
        match row:
            case (str() as name, str(), str() as why) if why.startswith("[Errno 2]") and not os.path.islink(name):
                gone.append(os.path.relpath(name, src))
            case object():
                return None
    return gone


def _clear_except(folder: Path, rel: tuple[str, ...], keep: frozenset[str]) -> None:
    """Remove everything in folder (rel: its parts below the build copy) but the kept files (keep, POSIX paths below
    the build copy) and the folders that lead to them - the copy without rsync, before the fresh tree copy."""
    for entry in os.scandir(folder):
        parts = rel + (entry.name,)
        path = "/".join(parts)
        if entry.is_dir(follow_symlinks=False):
            if any(k.startswith(path + "/") for k in keep):
                _clear_except(Path(entry.path), parts, keep)
            else:
                shutil.rmtree(entry.path)
        elif path not in keep or not entry.is_file(follow_symlinks=False):
            os.unlink(entry.path)


def _copy_ignore(src: Path, state: Path, keep: frozenset[str]) -> Callable[[str, list[str]], set[str]]:
    """shutil.copytree's ignore for copy_manuscript without rsync: BUILD_EXCLUDE_DIRS and *.synctex.gz by name, what is
    in the state folder, and the kept paths (keep, POSIX below src) at their place, so a source file of a kept name is
    never copied over the build's. Each entry is judged with symlinks resolved: copytree copies what a link leads to, so
    a link to the state folder or to a file of it, however it spells the way and wherever the folder stands, copies
    nothing of it. A state folder that src itself lies in takes nothing away, as in the tree rule. OS errors propagate,
    from the copy too: an entry the system does not answer for is never left out as if it were known."""
    by_name = shutil.ignore_patterns(*BUILD_EXCLUDE_DIRS, "*.synctex.gz")
    base = os.path.realpath(src)
    in_state = in_folder(state.resolve())
    src_in_state = in_state(Path(base))

    def ignore(folder: str, names: list[str]) -> set[str]:
        """The names of folder to skip."""
        out = set(by_name(folder, names))
        rel = Path(os.path.relpath(os.path.realpath(folder), base)).parts
        here = () if rel == (".",) else rel
        out.update(n for n in names if "/".join(here + (n,)) in keep)
        if not src_in_state:
            asked = [n for n in names if n not in out]
            out.update(n for n in asked if in_state(Path(os.path.realpath(os.path.join(folder, n)))))
        return out

    return ignore


# latexmk's switches after the ones that choose how a PDF is made (latexmk_args); with them, part of every build's recipe
LATEXMK_SWITCHES = ("-synctex=1", "-interaction=nonstopmode", "-file-line-error")
# The switches every build ran with before the cold digest named them (_cold_digest): a build with exactly these keeps
# the digest it had. Any other - another engine, a project rc's -e code, a changed LATEXMK_SWITCHES - is in the digest.
PLAIN_SWITCHES = ("-pdf", "-synctex=1", "-interaction=nonstopmode")
# What runs after the rc files of a manuscript that holds its own latexmkrc (after_rc): a PDF the way that rc chose with
# $pdf_mode (4 lualatex, 5 xelatex, 2 and 3 through DVI), by the main file's engine line or pdflatex when it set no mode,
# none of the outputs that are not a PDF, as -pdf turns them off, and every output in the folder latexmk runs in under
# the main file's name: an $out_dir, $aux_dir, $out2_dir or $jobname of the rc would put the PDF, its SyncTeX and the
# recorder file where the build does not look for them.
PDF_UNLESS_CHOSEN = "unless ($pdf_mode) { $pdf_mode = %d; } $dvi_mode = $hnt_mode = $postscript_mode = $xdv_mode = 0;"
OUTPUT_HERE = "$out_dir = $aux_dir = $out2_dir = $jobname = '';"
# Only the first MAGIC_HEAD bytes of the main file are read for its engine line (magic_pdf_mode), whatever its size, and the
# latexmk switches of each $pdf_mode it can name.
MAGIC_HEAD = 64 * 1024
# -pdfxe leaves an $xdv_mode a machine's rc set; -xdv- turns it off, as -pdf and -pdflua do themselves.
MODE_SWITCHES = {1: ("-pdf",), 4: ("-pdflua",), 5: ("-pdfxe", "-xdv-")}
# The system rc such a build runs latexmk with (latexmk_env): it reads the machine's and the manuscript's rc files as
# latexmk does, and sets the output modes back to unset between them.
ENGINE_RC_FILE = Path(__file__).with_name("limn_latexmkrc.pl")
# Where ENGINE_RC_FILE finds the server's own LATEXMKRCSYS, which it reads in that variable's place.
MACHINE_RCSYS = "LIMN_LATEXMKRCSYS"
# How wide TeX makes a line of its log and of what it prints. It breaks a longer one anywhere, 79 letters by default: a
# file's name, a line number or a message then goes on in the next line, and nothing says that it does.
LOG_WIDTH = "max_print_line"
LOG_WIDTH_WHOLE = "10000"


def _is_file_in(folder: Path) -> Callable[[str], bool]:
    """Whether a name is a plain file in folder; a name the system cannot look up (too long) is none."""

    def is_file(name: str) -> bool:
        try:
            return (folder / name).is_file()
        except OSError:
            return False

    return is_file


def _project_rc(D: BuildDoc, root: Path | None = None) -> Path | None:
    """The latexmkrc latexmk reads from the folder it runs in for D, or would in the tree root (_rc_paths), or None."""
    return dict(_rc_paths(D, root)).get("project")


def _head_text(f: Path, size: int) -> str | None:
    """f's whole lines within its first size bytes as text (bytes that are not UTF-8 replaced) when it is a plain file
    - a link to one counts, a folder, FIFO or device does not and is never read - else None. A line the limit cuts is
    left out, so a cut name never reads as a shorter one."""
    try:
        fd = os.open(f, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(fd, "rb", closefd=False) as fh:
            data = fh.read(size + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    if len(data) > size:
        data = data[: data.rfind(b"\n", 0, size + 1) + 1]
    return data.decode("utf-8", errors="replace")


def magic_mode(D: BuildDoc) -> int | None:
    """magic_pdf_mode of D's main file as the copy holds it before latexmk runs, or None when it cannot be read. A build
    reads it once: an rc may rewrite the copied file while latexmk runs, and the switches and the recipe must name the
    same engine."""
    text = _head_text(D.out / D.main.name, MAGIC_HEAD)
    return magic_pdf_mode(text) if text is not None else None


def asked_engine(main: str, rc: str) -> EngineName | None:
    """The engine a manuscript asks for by the text of its main file and of the latexmkrc latexmk reads in that file's
    folder ("" without one), as its build here would choose it but for what only Perl can read in the rc
    (engine_ask_parse). None when neither says anything; the build is pdfLaTeX's then. Pure."""
    runs = warm.tool_names([rc])["pdflatex"]
    return engine_ask_parse.asked_engine(magic_pdf_mode(main), engine_ask_parse.rc_pdf_mode(rc), runs)


def after_rc(mode: int) -> str:
    """The -e code for a build with a project rc: PDF_UNLESS_CHOSEN with mode for a mode the rc left unset, then
    OUTPUT_HERE."""
    return (PDF_UNLESS_CHOSEN % mode) + " " + OUTPUT_HERE


def latexmk_args(D: BuildDoc, magic: int | None, root: Path | None = None) -> tuple[str, ...]:
    """The switches latexmk runs D's build with - with root, those a build of that tree would have. latexmk reads its rc
    files (system, user, then the project's in the folder it runs in) before its switches, so -pdf undoes the engine a
    manuscript's latexmkrc chose. Without a project rc the switches are -pdf and LATEXMK_SWITCHES, as they always were -
    or -pdfxe or -pdflua when the main file's engine line (magic, as magic_mode read it) names XeLaTeX or LuaLaTeX. With
    one, after_rc's -e code takes -pdf's place, its mode for an rc that sets none from that line too, and latexmk_env has
    latexmk read its rc files through
    ENGINE_RC_FILE, so the machine's $pdf_mode never chooses the engine (a system rc with $pdf_mode = 4 would otherwise
    build every such manuscript on the machine with LuaLaTeX)."""
    mode = magic or 1
    if _project_rc(D, root) is None:
        return (*MODE_SWITCHES[mode], *LATEXMK_SWITCHES)
    return ("-e", after_rc(mode), *LATEXMK_SWITCHES)


def latexmk_env(D: BuildDoc) -> dict[str, str]:
    """The environment latexmk runs D's build in: the server's own, with the lines of TeX's log left whole. With a project
    rc also LATEXMKRCSYS naming ENGINE_RC_FILE, and the server's LATEXMKRCSYS, if it has one, moved to MACHINE_RCSYS."""
    env = {**os.environ, LOG_WIDTH: LOG_WIDTH_WHOLE}
    if _project_rc(D) is None:
        return env
    env.pop(MACHINE_RCSYS, None)
    if "LATEXMKRCSYS" in env:
        env[MACHINE_RCSYS] = env["LATEXMKRCSYS"]
    env["LATEXMKRCSYS"] = str(ENGINE_RC_FILE)
    return env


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
    and BuildUnchanged, and a build that raises, clears them afterwards, so the next build is cold (docs/handbook/build-sync.md §따뜻한 LaTeX와 변경
    없는 재빌드).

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
            raise
        finally:
            shutil.rmtree(D.dir / OUTPUTS_DIR, ignore_errors=True)
        match res:
            case _MadeWay():
                clear_byproducts(D)
                patience_s *= 2
                document_store.state_update(D, phase="copy")
                continue
            case BuildOk() | BuildUnchanged():
                pass
            case BuildFailed():
                read_outside(
                    _build_reads(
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
    and the signature each file had in the copy (_signature)."""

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


def _published_head(D: BuildDoc) -> str:
    """The short commit D's manuscript has checked out now, or '-' outside git."""
    try:
        head = run_git(["-C", str(D.src), "rev-parse", "--short", "HEAD"], D.src, 10)
        return head.stdout.strip() or "-"
    except (OSError, subprocess.SubprocessError):
        return "-"


def checked_out_head(D: BuildDoc) -> str:
    """The short commit D's manuscript has checked out now ('-' outside git): what head.txt records when pages are
    published or kept, and what a figure document's startup compares it with (run.command_due_at_startup)."""
    return _published_head(D)


def keep_head(D: BuildDoc, head: str | None = None) -> str:
    """Record that the pages on screen stand for commit head (head.txt; None: the one D's manuscript has checked out
    now), and answer that short commit ('-' outside git): what a build that kept its pages - an unchanged rebuild -
    publishes. A figure build command gives the commit its run started from (limn.builds.figure._import_built)."""
    short = _published_head(D) if head is None else head
    atomic_write(D.dir / "head.txt", short)
    return short


def file_digest(f: Path) -> bytes | None:
    """The SHA-256 of f's bytes when it is (or links to) a plain file, or None when it is missing, cannot be read, or is
    anything else - a folder, a FIFO, a device such as /dev/zero, which is never read."""
    h = hashlib.sha256()
    try:
        fd = os.open(f, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(fd, "rb", closefd=False) as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return None
    finally:
        os.close(fd)
    return h.digest()


def _links_as_the_manuscript(D: BuildDoc, rel: str) -> bool:
    """Does the build copy's file at rel lie in the copy, or where the manuscript's own link of that name leads? A run
    may put a link of its own there, and what that one leads to is no part of the manuscript."""
    real = os.path.realpath(D.build / rel)
    return Path(real).is_relative_to(os.path.realpath(D.build)) or real == os.path.realpath(D.src / rel)


def _copy_digest(D: BuildDoc) -> Callable[[Path], bytes | None]:
    """file_digest for files of D's build copy. One that a link of the run's own leads out of the copy is not opened:
    its stat stands for it."""

    def digest(f: Path) -> bytes | None:
        """The digest of the copy's file f."""
        own = _links_as_the_manuscript(D, f.relative_to(D.build).as_posix())
        return file_digest(f) if own else _stat_token(str(f))

    return digest


def _stat_token(f: str) -> bytes | None:
    """f's mtime_ns and size as bytes, or None when it cannot be stat'ed - how a file outside the copy is compared."""
    try:
        st = os.stat(f)
    except OSError:
        return None
    return b"%d:%d" % (st.st_mtime_ns, st.st_size)


def reads_digest(
    root: Path,
    reads: warm.Reads,
    late: Collection[str] = (),
    digest: Callable[[Path], bytes | None] = file_digest,
) -> str:
    """warm.reads_digest of what reads names, as root - the build copy, or the manuscript itself - and the machine hold
    it now: each file inside root by its bytes (digest), each file outside it by its mtime_ns and size - a TeX Live
    update or a .sty on TEXINPUTS changes them, and a stat costs far less than a read. The files of late stand for no
    content at all, so nothing the manuscript may hold later has this digest."""
    inside = [(r, b"late" if r in late else digest(root / r)) for r in sorted(reads.inside)]
    outside = [(f, b"late" if f in late else _stat_token(f)) for f in sorted(reads.outside)]
    return warm.reads_digest(inside, outside)


TEXT_CAP = 1 << 20  # the most a latexmkrc, .ilg or .blg read here may hold
# latexmk 4.87 (latexmk.pl, the UNIX branch): the system rc is the first that exists of these, LatexMk names first.
SYSTEM_RC_FILES = tuple(
    "%s/%s" % (folder, name)
    for name in ("LatexMk", "latexmkrc")
    for folder in ("/etc", "/opt/local/share/latexmk", "/usr/local/share/latexmk", "/usr/local/lib/latexmk")
)


def _small_regular(f: Path, cap: int = TEXT_CAP) -> bytes | None:
    """f's bytes when it is a plain file - not a symlink (the open does not follow one), a folder or a device - of at
    most cap bytes, read bounded; None otherwise. A latexmkrc linked to /dev/zero is never read."""
    try:
        fd = os.open(f, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > cap:
            return None
        with os.fdopen(fd, "rb", closefd=False) as fh:
            data = fh.read(cap + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    return None if len(data) > cap else data


def _read_text(f: Path) -> str | None:
    """f's text (bytes that are not UTF-8 replaced) when it is a small plain file (_small_regular), else None."""
    data = _small_regular(f)
    return None if data is None else data.decode("utf-8", errors="replace")


def _rc_token(f: Path) -> bytes | None:
    """How an rc file is compared: the SHA-256 of its bytes when it is a small plain file; otherwise - a symlink, a
    device, a file over TEXT_CAP - never read: its kind, the link's target and what stat says of it stand in. None when
    there is nothing there."""
    try:
        st = os.lstat(f)
    except OSError:
        return None
    data = _small_regular(f)
    if data is not None:
        return hashlib.sha256(data).digest()
    target = b""
    if stat.S_ISLNK(st.st_mode):
        with contextlib.suppress(OSError):
            target = os.fsencode(os.readlink(f))
    try:
        seen = os.stat(f)  # follows a link; asks nothing of a device
    except OSError:
        seen = st
    return b"special:%o:%d:%d:" % (seen.st_mode, seen.st_mtime_ns, seen.st_size) + target


def _first_existing(paths: list[str]) -> str | None:
    """The first of paths that exists and is no folder (a link to a file counts), as latexmk's
    read_first_rc_file_in_list picks it: it warns of a folder of an rc file's name and goes on."""
    return next((f for f in paths if f and os.path.exists(f) and not os.path.isdir(f)), None)


def _perl_true(value: str) -> bool:
    """Is value true as Perl tests a string: neither empty nor "0"."""
    return value not in ("", "0")


def _in_tree(D: BuildDoc, f: Path, root: Path) -> Path:
    """f, a file or folder of the build copy, as it lies in root, a tree laid out like the copy; f itself elsewhere."""
    return root / f.relative_to(D.build) if f.is_relative_to(D.build) else f


def _rc_paths(D: BuildDoc, root: Path | None = None) -> list[tuple[str, Path | None]]:
    """The latexmkrc files latexmk 4.87 reads for D, in its reading order, as (role, file or None when it reads none):
    the system one ($LATEXMKRCSYS when set, else the first of SYSTEM_RC_FILES that exists), the user's (the first of
    $XDG_CONFIG_HOME/latexmk/latexmkrc and ~/.latexmkrc), and the project's in the folder it runs in (the first of
    .latexmkrc and latexmkrc) - and, as the warm copy keeps it alike, the build root's chosen the same way. The names
    come from the environment as latexmk takes them: $HOME (else $USERPROFILE; with neither, no user rc at all),
    $XDG_CONFIG_HOME as given even when empty (unset, ~/.config when that folder exists), each candidate only when
    Perl takes its folder for true (not empty, not "0"), and a relative name from the folder latexmk runs in. Which
    file is chosen is part of the digest: a file appearing ahead of the one read changes it. root is the tree the
    project's files are looked for in: the build copy, or the manuscript, whose next build would copy them."""
    env = os.environ
    root = D.build if root is None else root
    run = _in_tree(D, D.out, root)
    sysrc = env.get("LATEXMKRCSYS")
    system = _first_existing([os.path.join(run, sysrc)] if sysrc is not None else list(SYSTEM_RC_FILES))
    home = env.get("HOME", env.get("USERPROFILE", ""))
    if "XDG_CONFIG_HOME" in env:
        xdg = env["XDG_CONFIG_HOME"]
    else:
        xdg = home + "/.config" if home and os.path.isdir(os.path.join(run, home + "/.config")) else ""
    user_rc = [
        f for f, folder in ((xdg + "/latexmk/latexmkrc", xdg), (home + "/.latexmkrc", home)) if _perl_true(folder)
    ]
    user = _first_existing([os.path.join(run, f) for f in user_rc]) if home else None
    chosen: list[tuple[str, str | None]] = [("system", system), ("user", user)]
    for role, folder in (("project", run), ("root", root)):
        if role == "root" and folder == run:
            continue
        chosen.append((role, _first_existing([str(folder / ".latexmkrc"), str(folder / "latexmkrc")])))
    return [(role, Path(f) if f else None) for role, f in chosen]


def copied_signature(D: BuildDoc, state: Path) -> bytes:
    """Names and stat signatures of everything a LaTeX build copies (copy_manuscript), and of what a link in it leads
    to: any file of the folder may be the one a failed run had missed, whatever its suffix. No content is read. A folder
    that cannot be listed counts as empty."""
    digest = hashlib.sha256()
    held = state_in_source(D.src, state)
    folders: list[tuple[str, ...]] = [()]
    while folders:
        parts = folders.pop()
        try:
            entries = sorted(os.scandir(D.src.joinpath(*parts)), key=lambda e: e.name)
        except OSError:
            continue
        for e in entries:
            here = (*parts, e.name)
            if e.is_dir(follow_symlinks=False):
                if e.name not in BUILD_EXCLUDE_DIRS and e.name != ".git" and here not in held:
                    folders.append(here)
                continue
            if e.name.endswith(".synctex.gz"):
                continue
            for follow in (False, True) if e.is_symlink() else (False,):
                with contextlib.suppress(OSError):
                    st = e.stat(follow_symlinks=follow)
                    digest.update(repr((here, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)).encode())
    return digest.digest()


def tool_token(name: str) -> bytes:
    """Which program PATH gives for name now, and its version as its stat tells it."""
    found = shutil.which(name)
    real = os.path.realpath(found) if found else ""
    return b"%s=%s;" % (os.fsencode(real), _stat_token(real) or b"-")


KPSEWHICH_S = 10.0  # seconds kpsewhich may take to name its lists


def latex_tools(D: BuildDoc, outside: Iterable[str]) -> bytes:
    """A signature of what compiles D on this machine now, besides its own files: the rc files and tools of the cold
    digest as D's last copy chose them, the lists TeX looks its files up in (ls-R, which installing a package writes
    anew), and the files outside the manuscript named in `outside`. Runs kpsewhich when there is one."""
    lists: list[str] = []
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        found = subprocess.run(["kpsewhich", "-all", "ls-R"], capture_output=True, timeout=KPSEWHICH_S, check=False)
        lists = os.fsdecode(found.stdout).split("\n")
    digest = hashlib.sha256(_cold_digest(D, [], magic_mode(D)).encode())
    for name in (*lists, *sorted(outside)):
        digest.update(os.fsencode(name) + b"\0" + (_stat_token(name) or b"-") + b"\0")
    return digest.digest()


def _resolve_styles(D: BuildDoc, spelled: list[str], tracked: frozenset[str]) -> list[str]:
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
    """Limn 0.4.84 to 0.5.1: the registration hashed together with everything else."""
    pathless: str
    """Before 0.4.84: no registration."""


def _cold_digests(D: BuildDoc, styles: list[str], magic: int | None, root: Path | None = None) -> _ColdDigests:
    """warm.cold_digest of every latexmkrc latexmk may read (_rc_paths) by its bytes,
    with ENGINE_RC_FILE when a project rc has latexmk read them through it; latexmk and each tool the rc files name (warm.tool_names) by the real path PATH gives and that file's stat; and
    styles - side tools' style files - by their bytes inside the copy, their stat outside it. latexmk itself sees only
    the copy under the document key, so the registered root and main are bound to the digest (source_scan_queries.registration).
    Only startup reads the two older forms. With root, the manuscript's own folder, its rc files and styles are read
    there and named as their copies are: what the digest of a build started now would be."""
    root = D.build if root is None else root

    def as_copied(f: Path) -> Path:
        """The name f has in the build copy."""
        return D.build / f.relative_to(root) if f.is_relative_to(root) else f

    def style_token(f: str) -> bytes | None:
        """A style file's bytes in root - in the copy when only the copy has it: a run made it - or its stat elsewhere."""
        if not f.startswith(copy + os.sep):
            return _stat_token(f)
        rel = f[len(copy) + 1 :]
        return (file_digest(root / rel) if root != D.build else None) or _copy_digest(D)(D.build / rel)

    chosen = _rc_paths(D, root)
    rc = [("%s=%s" % (role, as_copied(f) if f else "-"), _rc_token(f) if f else None) for role, f in chosen]
    paths: list[tuple[str, bytes | None]] = [(f"root={D.src}", None), (f"main={D.main}", None)]
    run: list[tuple[str, bytes | None]] = []
    if dict(chosen).get("project") is not None:
        run.append(("engine=%s" % ENGINE_RC_FILE.name, _rc_token(ENGINE_RC_FILE)))
    # Switches other than the plain -pdf ones (latexmk_args: another engine, the -e code of a project rc) are part of
    # the recipe: latexmk's database does not track them, and it would find the targets other switches made up to date.
    # A manuscript built with -pdf leaves them out, so its digest stays what it was.
    args = latexmk_args(D, magic, root)
    if args != PLAIN_SWITCHES:
        run.append(("latexmk=%s" % json.dumps(list(args)), None))
    other_engine = magic not in (None, 1)
    texts = [t for t in (_read_text(f) for _role, f in chosen if f is not None) if t is not None]
    extra = warm.ENGINE_TOOL_VARS if other_engine or dict(chosen).get("project") is not None else ()
    names = {"latexmk": "latexmk", **warm.tool_names(texts, extra)}
    tools: list[tuple[str, bytes | None]] = []
    for var, prog in sorted(names.items()):
        found = shutil.which(prog)
        real = os.path.realpath(found) if found else None
        tools.append(("%s=%s" % (var, real or "-"), _stat_token(real) if real else None))
    copy = os.path.normpath(D.build)
    style_tokens = [(f, style_token(f)) for f in styles]
    pathless = warm.cold_digest([*rc, *run], tools, style_tokens)
    return _ColdDigests(
        source_parse.bind_registration(source_scan_queries.registration(D), pathless),
        warm.cold_digest([*rc, *paths, *run], tools, style_tokens),
        pathless,
    )


def _cold_digest(D: BuildDoc, styles: list[str], magic: int | None) -> str:
    """The cold digest a build of D records and the next one compares (_cold_digests)."""
    return _cold_digests(D, styles, magic).bound


def manuscript_cold_digest(D: BuildDoc, styles: list[str]) -> str:
    """The cold digest a build of the manuscript as it is now would have, before any copy is made."""
    text = _head_text(D.main, MAGIC_HEAD)
    return _cold_digests(D, styles, magic_pdf_mode(text) if text is not None else None, D.src).bound


class _RunReads(NamedTuple):
    """The files a run read, and those of them saved while it ran: which of their contents it read is not known."""

    reads: warm.Reads
    late: frozenset[str]


def _build_reads(D: BuildDoc, fls_text: str, began: int | None = None) -> _RunReads:
    """What a build read, from its recorder file's text and the copy's .fdb_latexmk (bibtex's, biber's and makeindex's
    sources, which the .fls never lists). began is the change time every file of the copy had passed when latexmk
    started (_run_mark). Inside the copy only the manuscript's own files count, whether or not it still has them: a file
    the run wrote (an epstopdf conversion, the .aux of a chapter) is made anew by every build, also when the manuscript
    holds an old one of that name. A file the run reached outside the copy, through a link or a search path, and
    that was saved after began is late; TeX's own caches (texmf-var) are not, as the run itself fills them. A link that
    the run put in the copy itself (_links_as_the_manuscript) is not followed: what it leads to counts as a file
    outside, and the manuscript's file it took the place of as late."""
    roots = (str(D.build), str(D.build.resolve()))
    fdb = build_inputs_queries.read_recorder(D.out / (D.main.stem + ".fdb_latexmk"))
    found = warm.union(
        warm.fls_reads(fls_text, str(D.out), roots),
        warm.fdb_sources(fdb, str(D.out), roots) if fdb is not None else warm.NO_READS,
    )
    copy = D.build.resolve()
    made = {_below(D, name) for name in warm.byproduct_names(D.main.stem)}
    inside: set[str] = set()
    outside = set(found.outside)
    late: set[str] = set()
    for rel in found.inside:
        # os.path.isfile, not Path.is_file: before Python 3.14 the latter raises for a name longer than the file system
        # takes
        file = str(D.build / rel)
        if not os.path.isfile(file) or (rel in made and not os.path.isfile(D.src / rel)):
            continue
        if not _links_as_the_manuscript(D, rel):
            outside.add(os.path.realpath(file))
            if not os.path.isfile(D.src / rel):
                continue
            late.add(rel)
        elif began is not None and _changed_after(file, began):
            if Path(os.path.realpath(file)).is_relative_to(copy):
                continue
            late.add(rel)
        inside.add(rel)
    if began is not None:
        late |= {f for f in outside if "texmf-var" not in Path(f).parts and _changed_after(f, began)}
    return _RunReads(warm.Reads(frozenset(inside), frozenset(outside)), frozenset(late))


def _changed_after(file: str, when: int) -> bool:
    """Was file, or a link of its name, written or put where it is after the change time `when`? False when it is gone."""
    for look in (os.lstat, os.stat):
        try:
            if look(file).st_ctime_ns > when:
                return True
        except OSError:
            return False
    return False


RUN_MARK = ".run-mark"
CLOCK_TICK_S = 2.5  # longer than the coarsest file system clock takes to move


def _run_mark(D: BuildDoc) -> int:
    """A change time that every file written so far has reached and every file written from now on passes. It is the
    file system's own: its clock moves in steps of some milliseconds, and the wall clock may differ from it."""
    mark = D.dir / RUN_MARK
    try:
        mark.write_bytes(b"")
        first = mark.stat().st_ctime_ns
        until = time.monotonic() + CLOCK_TICK_S
        while mark.stat().st_ctime_ns == first and time.monotonic() < until:
            time.sleep(0.001)
            mark.write_bytes(b"x")
        return first
    finally:
        mark.unlink(missing_ok=True)


def sought_files(
    D: BuildDoc, reads: warm.Reads, texts: Iterable[tex_names.Names | None]
) -> Mapping[str, frozenset[str]] | None:
    """Which files a build that read `reads` would have read instead, were they there (tex_names.sought), given what
    the texts among them ask for (texts_of); None when they are too many to look for."""
    run_folder = D.out.relative_to(D.build).as_posix()
    if run_folder == ".":
        run_folder = ""
    wanted = tex_names.sought((names for names in texts if names is not None), run_folder, reads.inside, reads.outside)
    if wanted is None:
        return None
    own = {D.pdf_name, *warm.byproduct_names(D.main.stem)}  # what the copy keeps of the last run is no such file
    return {folder: names - own if folder == run_folder else names for folder, names in wanted.items()}


def texts_of(reads: warm.Reads) -> list[str]:
    """The files of a build that are searched for names, in order."""
    return sorted(rel for rel in reads.inside if rel.lower().endswith(tex_names.TEXT_SUFFIXES))


def _copy_texts(D: BuildDoc, reads: warm.Reads) -> Iterator[tex_names.Names | None]:
    """What the texts of D's build copy that a build read ask for, read as _copy_digest reads them."""
    return (text_names(D.build / rel) for rel in texts_of(reads) if _links_as_the_manuscript(D, rel))


def _sought_in_copy(D: BuildDoc, reads: warm.Reads) -> Mapping[str, frozenset[str]] | None:
    """sought_files by the texts of D's build copy."""
    return sought_files(D, reads, _copy_texts(D, reads))


def _prints_its_own_name(D: BuildDoc, reads: warm.Reads | None) -> bool:
    """Do the texts that the build of `reads` read, as the copy holds them now, print a picture named as D's PDF?"""
    pictures = {tex_names.Asked("picture", name) for name in (D.main.stem, D.pdf_name)}
    texts = _copy_texts(D, reads) if reads is not None else ()
    return any(names is not None and not pictures.isdisjoint(names.asked) for names in texts)


def _there_in_copy(
    D: BuildDoc, wanted: Mapping[str, frozenset[str]], until: int | None = None
) -> dict[str, tuple[int, int]]:
    """files_there of D's build copy, without what a run made: only files the manuscript has too. One that a link leads
    to from there and not, or not so, from the copy is given as the manuscript has it."""
    found: dict[str, tuple[int, int]] = {}
    for rel, seen in files_there(D.build, wanted, until).items():
        own = file_there(D.src / rel)
        if own is not None:
            found[rel] = seen if _links_as_the_manuscript(D, rel) else own
    return found


def _seen_unread(D: BuildDoc, made: warm.Reads, began: int) -> warm.FilesThere | None:
    """Which files the run that read `made` would have read, had it looked for nothing before them, were in the copy
    when it began at the change time `began`: the manuscript's, none that a run made. None when they are too many to
    look for."""
    wanted = _sought_in_copy(D, made)
    return None if wanted is None else _there_in_copy(D, wanted, until=began)


def _came_in_copy(D: BuildDoc, reads: warm.Reads, unread: warm.FilesThere | None) -> bool:
    """Does the build copy hold a file that the build of `reads` would have read, had it been there, and that it did
    not see (unread)? True also when that is not known: a build is right then, too."""
    wanted = None if unread is None else _sought_in_copy(D, reads)
    return unread is None or wanted is None or bool(new_files(unread, _there_in_copy(D, wanted)))


def text_names(f: Path) -> tex_names.Names | None:
    """The names of files the text at f asks for, or None when it is no small text file."""
    text = _head_text(f, TEXT_CAP)
    return None if text is None else tex_names.names_in(text)


def files_there(root: Path, wanted: Mapping[str, frozenset[str]], until: int | None = None) -> warm.FilesThere:
    """Those of the wanted files (sought_files) that lie below root; with until, only those there and unchanged since
    that change time (_run_mark). One listing for each folder asks for them, however many names there are."""
    found: dict[str, tuple[int, int]] = {}
    for folder, names in wanted.items():
        if any(part in BUILD_EXCLUDE_DIRS or part == ".git" for part in folder.split("/")):
            continue
        try:
            here = names.intersection(os.listdir(root / folder))
        except (OSError, ValueError):
            continue
        for name in here:
            rel = "%s/%s" % (folder, name) if folder else name
            seen = file_there(root / rel)
            if seen is not None and not (until is not None and _changed_after(str(root / rel), until)):
                found[rel] = seen
    return found


def file_there(f: Path) -> tuple[int, int] | None:
    """The size and the mtime in whole seconds of the file at f, or of a link there that leads to none; else None."""
    try:
        st = os.stat(f) if os.path.exists(f) else os.lstat(f)
    except OSError:
        return None
    return None if stat.S_ISDIR(st.st_mode) else (st.st_size, int(st.st_mtime))


def new_files(before: warm.FilesThere, now: warm.FilesThere) -> frozenset[str]:
    """The files of now that a build which left them unread had not seen: those that were not there, and the changed
    ones that TeX does not read itself, since a program the manuscript starts may have (tex_names.TEX_READS)."""
    return frozenset(
        rel
        for rel, seen in now.items()
        if rel not in before
        or (before[rel] != seen and os.path.splitext(rel)[1].lower() not in (*tex_names.TEX_READS, ""))
    )


SETTLED_S = 2.0  # a file changed less than this long ago is read again: a second save may leave the same stamp


def _stamp(f: Path) -> FileStamp | None:
    """What changes whenever the file f leads to is written or replaced; None when there is no plain file."""
    try:
        st = os.stat(f)
    except (OSError, ValueError):
        return None
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns) if stat.S_ISREG(st.st_mode) else None


def _kept_file(D: BuildDoc, f: Path) -> KeptFile | None:
    """The digest of f and the names of files it asks for, read only when its stamp changed (D.freshness); None when it
    cannot be read."""
    stamp = _stamp(f)
    if stamp is None:
        return None
    kept = D.freshness.file(str(f))
    if kept is not None and kept.stamp == stamp:
        return kept
    digest = file_digest(f)
    if digest is None:
        return None
    now = KeptFile(stamp, digest, text_names(f) if f.name.lower().endswith(tex_names.TEXT_SUFFIXES) else None)
    if abs(time.time() - stamp[4] / 1e9) > SETTLED_S and _stamp(f) == stamp:
        D.freshness.keep_file(str(f), now)
    return now


def _files_came(D: BuildDoc, pages: Path, reads: warm.Reads, unread: warm.FilesThere | None) -> bool | None:
    """Is there a file in the manuscript now that the build of `pages` would have read, had it been there? That build
    recorded which of them it saw (unread). Without the record - the pages are an older Limn's - the files that changed
    since the pages were made count. None when there are too many to look for."""
    kept = (_kept_file(D, D.src / rel) for rel in texts_of(reads))
    texts = tuple(None if file is None else file.names for file in kept)
    wanted = D.freshness.sought(pages.name, texts, lambda: sought_files(D, reads, texts))
    if wanted is None:
        return None
    there = files_there(D.src, wanted)
    if unread is not None:
        return bool(new_files(unread, there))
    try:
        made = (pages / warm.RECIPE_NAME).stat().st_ctime_ns
    except OSError:
        return True
    return any(_changed_after(str(D.src / rel), made) for rel in there)


def outdated(D: BuildDoc, pages: Path) -> bool | None:
    """Does the manuscript of D differ now, in anything the build of page folder `pages` read, from what that build
    read (docs/handbook/build-sync.md §원고 변화 감지)? None when that build does not say what it read, or asks for more
    files than are looked for.

    The build left one digest of its reads (warm.reads_digest) and one of how latexmk ran; both are made again over the
    manuscript itself. So a deleted, renamed or replaced file counts whatever time it bears, and a file no build read
    does not. Then the files are asked for that TeX would have found first. The build copy is not asked: it may be a
    later build's, one that failed, was ended or is under way.

    A Typst, HWP or Word build makes no such record; this process remembers what the pages were made from."""
    if D.has_line_map:
        made = D.freshness.made_from(pages.name)
        return None if made is None else _mapped_outdated(D, made)
    if not (pages / (D.main.stem + ".fls")).is_file():
        return None
    stored = stored_recipe(pages)
    reads = warm.stored_reads(stored)
    if reads is None or not source_parse.is_object(stored):
        return None

    def digest(f: Path) -> bytes | None:
        """The digest of f's bytes."""
        kept = _kept_file(D, f)
        return None if kept is None else kept.digest

    D.freshness.keep_only({str(D.src / rel) for rel in reads.inside})
    if reads_digest(D.src, reads, digest=digest) != stored.get("digest"):
        return True
    if manuscript_cold_digest(D, warm.stored_styles(stored)) != warm.stored_cold(stored):
        return True
    return _files_came(D, pages, reads, warm.stored_unread(stored))


def _mapped_outdated(D: BuildDoc, made: Mapping[str, bytes]) -> bool:
    """Does the manuscript of a Typst, HWP or Word document hold other files now than `made`, those its pages were made
    from? A snapshot takes no file through a link, so one that became a link counts as gone. HWP and Word read all the
    files there are for them, so a font that came counts; Typst has no way to ask for a file that may be missing."""
    if D.numbers_paragraphs and set(made) != {
        name for name, _entry in source_list_queries.iter_sources(D, D.src, D.dir)
    }:
        return True
    root = os.path.realpath(D.src)
    D.freshness.keep_only({str(D.src / name) for name in made})
    for name, digest in made.items():
        kept = _kept_file(D, D.src / name)
        if kept is None or kept.digest != digest or os.path.realpath(D.src / name) != os.path.join(root, name):
            return True
    return False


def _sources_read(
    D: BuildDoc, scan: Mapping[str, source_scan_queries.ScannedSource], made: warm.Reads | None
) -> list[str]:
    """The manuscript files whose lines this build's source record may keep (built_source.collect chooses among them
    by suffix and size), as 'a/b.tex' below the build copy: of the files the scan before latexmk had - plain files of
    the copy reached through no link, outside dot folders and the state folder - those the build read. A file read
    through a linked folder is named by where it really lies in the copy, the name the scan and a pick know it by.
    Every file of the scan when what the build read is unknown (made is None: no recorder file) or the copy's root
    cannot be resolved."""
    if made is None:
        return list(scan)
    try:
        base = D.build.resolve()
    except (OSError, RuntimeError):
        return list(scan)
    read: set[str] = set()
    for rel in made.inside:
        try:
            read.add((D.build / rel).resolve().relative_to(base).as_posix())
        except (ValueError, OSError, RuntimeError):
            continue
    return [rel for rel in scan if rel in read]


class _RunSaid(NamedTuple):
    """What a latexmk run says of itself: what it printed, TeX's log and recorder file, the report of BibTeX or biber
    and the .bbl made by them; None for what this run did not write, or the copy does not hold."""

    printed: str
    log: Path | None
    recorder: str | None
    bibliography: str | None
    entries: str | None


def _below(D: BuildDoc, name: str) -> str:
    """The path below the build copy of a file that TeX names so, '../…' for one outside it."""
    return os.path.relpath(os.path.normpath(D.out / name), D.build)


def _errors_of_run(
    D: BuildDoc, scan: Mapping[str, source_scan_queries.ScannedSource], said: _RunSaid
) -> list[LatexError]:
    """The errors of TeX and of the bibliography's tool in a latexmk run, each at its place in the manuscript.

    A bibliography that failed leaves a PDF whose citations are question marks, and latexmk stops at it, so it is an
    error of the build as TeX's own are. scan: the manuscript's files as the run found them."""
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
        tex = tex_log_parse.tex_errors(
            said.printed.splitlines() if said.log is None else error_lines(said.log, is_read), is_read
        )
    except OSError:
        tex = tex_log_parse.tex_errors(said.printed.splitlines(), is_read)
    bibliography = tex_log_parse.bibliography_errors(said.bibliography or "")
    if said.entries is None:
        bibliography += tex_log_parse.missing_databases(said.printed)
    if not tex and not bibliography:
        return []
    made = _build_reads(D, said.recorder).reads if said.recorder is not None else None
    named = {rel for error in tex if error.file is not None for rel in [_below(D, error.file)] if rel in scan}
    named |= {rel for rel in scan if rel.lower().endswith(".bib")} | {D.main_rel.as_posix()}
    sources = {*_sources_read(D, scan, made), *named}
    manuscript = mistake_parse.Manuscript(
        built_source.lines_of(D.build, sorted(sources)),
        main=D.main_rel.as_posix(),
        roots=(str(D.build), str(D.build.resolve())),
        folder=str(D.out),
        made={} if said.entries is None else {D.main.stem + ".bbl": split_lines(said.entries)},
    )
    return mistake_parse.mistakes(mistake_parse.bibliography_first(tex, bibliography), manuscript)


def _synctex_named(D: BuildDoc, syn: Path, scanned: Iterable[str] = ()) -> dict[str, source_parse.InputNames]:
    """The manuscript files this build's SyncTeX file syn names as its inputs (synctex.synctex_inputs), as
    'a/b.tikz' below the build copy: every file a SyncTeX answer of this build can point at, whatever its suffix - a
    .tikz, .pgf, .txt or .ltx read with \\input, a listing printed from its file - which the suffixes of the scan
    (_sources_read) leave out. A name is taken from the folder latexmk ran in when it is relative, and kept when it
    lies inside the copy - named by where it really lies there, the name a pick knows it by - and the manuscript has a
    plain file at that path. So a file latexmk or a tool made in the copy alone (an .aux, a .toc) is left out; one the
    checkout also holds (the leftovers of a compile run there) is named, as a pick on it is answered from that file.
    Empty when the SyncTeX file names nothing that can be read (synctex.synctex_inputs) or the copy's root cannot
    be resolved; the record then holds the scan's files alone."""
    listed = synctex.synctex_inputs(syn)
    if not listed:
        return {}
    try:
        base = D.build.resolve()
    except (OSError, RuntimeError):
        return {}
    # Path.resolve can retain input casing on a case-insensitive volume. The scan has the directory spelling.
    keys: dict[tuple[int, int], str] = {}
    for key in scanned:
        ident = built_source.identity(base / key)
        if ident is not None:
            keys.setdefault(ident, key)
    named: dict[str, source_parse.InputNames] = {}
    for name in listed:
        try:
            path = (D.out / name).resolve()
            rel = path.relative_to(base).as_posix()
        except (ValueError, OSError, RuntimeError):
            continue
        ident = built_source.identity(path)
        if ident is None:
            continue
        key = keys.get(ident, rel)
        if _signature(D.src / key) is None:
            continue
        entry = named.setdefault(key, source_parse.InputNames(()))
        if not entry.overflow and source_parse.valid_name(name):
            named[key] = (
                source_parse.InputNames((), True)
                if len(entry.names) == source_parse.FORWARD_NAMES_MAX
                else source_parse.InputNames((*entry.names, name))
            )
    return named


RECIPE_CAP = (
    2 * build_inputs_queries.RECORDER_MAX_BYTES
)  # it names the files of a recorder file, and of the bibliography's tools


def stored_recipe(folder: Path) -> object:
    """The recipe a page folder holds (warm.RECIPE_NAME) as parsed JSON, or None when it has none, it is not a small plain
    file, or it is not JSON."""
    data = _small_regular(folder / warm.RECIPE_NAME, RECIPE_CAP)
    if data is None:
        return None
    try:
        return json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        return None


@dataclass(frozen=True)
class RegisteredPages:
    """The published pages were made from the registered source, or there are none to judge: startup shows what there
    is, and --no-build keeps it."""

    restated: str | None = None
    """The digest to record for these pages when the one they hold does not name this registration (an older Limn's, or
    the same PDF's under another path). Without it, the next change to the tools or the text would leave the pages
    unattributed until a build succeeds."""


@dataclass(frozen=True)
class OutdatedPages:
    """The published pages were made from the registered source, but something no watch would report changed while the
    server was down: how latexmk runs (an rc file, a tool, a side tool's style), or the text of a Typst manuscript,
    whose watch starts from what it finds. Startup shows them and builds, with --no-build too. An edited LaTeX text
    alone is not this: --no-build leaves it to the person, who sees that the manuscript is newer."""


@dataclass(frozen=True)
class UnattributedPages:
    """Nothing shows that the published pages were made from the registered source: startup withholds them."""


StartupPages: TypeAlias = RegisteredPages | OutdatedPages | UnattributedPages


def _attribute_pages(doc: Manuscript, pages: Path, state: Path) -> StartupPages:
    """Were the pages published in `pages` made from the source doc is registered with now?

    Each build binds the registered root and main file to one digest it records (source_parse.bind_registration): a
    LaTeX build to its recipe's cold digest, a Typst or view-only one to its src_hash in the history. So the answer
    does not depend on what may change while the document stays the same - its text, a half-written PDF, the tools -
    nor on a later failure. A digest recorded before that binding answers only when it can be matched whole: Typst's
    and LaTeX's with nothing changed since, the oldest LaTeX recipe with the last successful build's text as well."""
    history = build_history_store.load_builds(doc)
    registered = source_scan_queries.registration(doc)
    if doc.view_only:
        # Equal bytes are the same document wherever they lie, and all that a digest without a registration can prove.
        if source_parse.published_for(history, pages.name, registered):
            return RegisteredPages()
        digest = file_digest(doc.main)
        if digest is None or digest != file_digest(pages / doc.pdf_name):
            return UnattributedPages()
        return RegisteredPages(source_parse.bind_registration(registered, digest.hex()[:32]))
    main = doc.main_rel.as_posix()
    if doc.has_line_map:
        if main not in build_inputs_queries.build_reads(doc, pages.name):
            return UnattributedPages()
        # One scan for both forms: an edit saved between two would be recorded as what the pages show.
        scan = source_scan_queries.scan_sources(doc, doc.src, state, build_inputs_queries.build_inputs(doc))
        bound = source_scan_queries.fingerprint_of(scan, mapped=doc)
        if source_parse.publication_matches(history, pages.name, bound):
            return RegisteredPages()
        # Only Typst builds were recorded before the binding.
        mixed = source_scan_queries.mixed_typst_fingerprint(doc, scan) if doc.uses_typst else None
        if mixed is not None and source_parse.publication_matches(history, pages.name, mixed):
            return RegisteredPages(bound)
        return OutdatedPages() if source_parse.published_for(history, pages.name, registered) else UnattributedPages()
    stored = stored_recipe(pages)
    if not source_parse.is_object(stored) or stored.get("main") != main:
        return UnattributedPages()
    cold = warm.stored_cold(stored)
    now = _cold_digests(doc, warm.stored_styles(stored), magic_mode(doc))
    if cold == now.bound:
        return RegisteredPages()
    if cold == now.mixed:
        return RegisteredPages(now.bound)
    if source_parse.names_registration(cold, registered):
        return OutdatedPages()
    if cold == now.pathless and warm.keeps_pages(history, pages.name, source_scan_queries.doc_fingerprint(doc, state)):
        return RegisteredPages(now.bound)
    return UnattributedPages()


def restate_publication(doc: Manuscript, shown: StartupPages) -> None:
    """Record the digest check_startup_publication proved for the pages on screen (RegisteredPages.restated) where a
    build of doc records its own: the LaTeX recipe's cold digest in the page folder, any other document's src_hash in
    the history. Call it once seed_builds has put the build in the history, which may have been lost. A failed write
    only warns; the pages are shown either way."""
    match shown:
        case RegisteredPages(restated=str() as digest):
            pages = document_store.published_pages(doc)
        case RegisteredPages() | OutdatedPages() | UnattributedPages():
            return
    try:
        if doc.view_only or doc.has_line_map:
            build_history_store.restate_fingerprint(doc, pages.name, digest)
            return
        _restate_recipe(pages, "cold", digest)
    except (OSError, ValueError) as e:  # ValueError: a name or a damaged field that UTF-8 cannot hold
        print("warning: failed to restate the build on screen: %s" % e, file=sys.stderr)


def _restate_recipe(pages: Path, field: str, value: str | None) -> None:
    """Write value in one field of the recipe page folder pages holds; without a recipe there is nothing to write."""
    stored = stored_recipe(pages)
    if source_parse.is_object(stored):
        atomic_write(pages / warm.RECIPE_NAME, json.dumps({**stored, field: value}, ensure_ascii=False))


_PAGE_IMAGE = re.compile(r"page-([0-9]+)\.png")


def shows_whole_papers(D: BuildDoc, cfg: BuildConfig) -> bool:
    """Whether a page image on screen shows the whole paper of a page of which a viewer shows a part (its CropBox), as
    Limn drew every page up to 0.5.2. Coordinates are measured on that part, so drags and marks miss on such an image.

    The image's own size tells, beside the boxes pdfinfo reads in the PDF published with it: nothing recorded says by
    which rule it was drawn. Asked once, at startup - only another run can have drawn it - and the report is handed on
    (cfg.remember_geometry), so the first drag on these pages need not ask for it. False when it cannot be told: no
    such PDF or no pdfinfo."""
    pages = document_store.cur_pages(D)
    pdf = pages / D.pdf_name
    if not pdf.is_file():
        return False
    try:
        done = page_report(pdf, 10)
    except (OSError, subprocess.TimeoutExpired):
        return False
    if done.returncode != 0:
        return False
    if cfg.remember_geometry is not None:
        cfg.remember_geometry(pdf, done.stdout)
    cropped = {page: boxes for page, boxes in special_pages(done.stdout).items() if boxes.cropped}
    if not cropped:
        return False
    images = page_folder_store.read_folder_pages(pages)
    dpi = images.dpi or cfg.dpi
    for name, width, height in images.sized:
        image = _PAGE_IMAGE.fullmatch(name)
        boxes = cropped.get(int(image[1])) if image else None
        if boxes is not None:
            sides = (height, width) if boxes.turn in (90, 270) else (width, height)
            if _drawn_at(boxes.paper, sides, dpi) and not _drawn_at(boxes.shown, sides, dpi):
                return True
    return False


def _drawn_at(box: Box, sides: tuple[int, int], dpi: int) -> bool:
    """Whether an image of this many pixels a side shows box at dpi. pdftoppm rounds a side up to whole pixels, and
    pdfinfo prints the box to a hundredth of a point."""
    left, bottom, right, top = box
    points = (right - left, top - bottom)
    return all(abs(side - length * dpi / 72) < 1.5 for side, length in zip(sides, points, strict=True))


def forget_drawing(D: BuildDoc) -> None:
    """Make the next build of D, a LaTeX document or a view-only PDF, draw its pages although D did not change: the
    recipe of the pages on screen no longer names a resolution (warm.recipe_matches), so the PDF latexmk finds up to
    date is drawn again, and no PDF counts as drawn (pdf_changed). Typst draws at every build. An older Limn reads
    either as pages to make again. A failed write only warns: the old pages stay."""
    try:
        if D.watches_files:
            (D.dir / "pdf_sig.txt").unlink(missing_ok=True)
        else:
            _restate_recipe(document_store.cur_pages(D), "dpi", None)
    except (OSError, ValueError) as e:
        print("warning: the pages on screen are not drawn again: %s" % e, file=sys.stderr)


def check_startup_publication(
    doc: Manuscript, state: Path, *, figure_matches: Callable[[BuildDoc, Path], bool]
) -> StartupPages:
    """Before seeding history or starting a build, withhold a different registration's pages for this run, and say
    what the pages on screen are. The caller records what was proved (restate_publication).

    The figure importer checks its published map and PDF together. A failed replacement leaves the old
    publication intact for a restart with the old settings. The unversioned
    pages/ of an original single-document instance has no recipe and keeps its existing migration path."""
    pages = document_store.published_pages(doc)
    if not pages.is_dir() or (doc.legacy and pages.name == "pages"):
        return RegisteredPages()
    found: StartupPages = UnattributedPages()
    try:
        if _signature(pages / doc.pdf_name) is not None:
            if not doc.has_element_map:
                found = _attribute_pages(doc, pages, state)
            elif figure_matches(doc, pages):
                found = RegisteredPages()
    except (OSError, ValueError):
        pass  # The old publication cannot be attributed to this registration.
    if found == UnattributedPages():
        # Normally the empty legacy path means "no pages". If a previous generation still occupies it, choose an
        # unused name whose zero timestamp can never collide with a publication. No directory is created.
        empty = doc.dir / "pages"
        if empty.exists():
            empty = doc.dir / _new_build_name(doc, "00000000000000")
        doc.withheld_pages = (pages.name, empty)
    return found


def _signature(f: Path) -> tuple[int, int, int] | None:
    """(mtime_ns, size, inode) of f when it is a plain file (not a symlink), else None."""
    try:
        st = os.lstat(f)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino) if stat.S_ISREG(st.st_mode) else None


def _signature_below(D: BuildDoc, name: str) -> tuple[int, int, int] | None:
    """_signature of the file `name` in the folder latexmk runs in, following no link below the build copy."""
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
        stored_reads = warm.stored_reads(stored) if (cur / (D.main.stem + ".fls")).is_file() else None
        attempted(copied_signature(D, cfg.state))  # before the copy: an edit during it is another input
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
    digest_now = reads_digest(D.build, stored_reads, digest=_copy_digest(D)) if stored_reads is not None else None
    # latexmk knows no file that a run looked for in vain, so a warm copy with a new one would be up to date to it.
    changed_reads = source_parse.is_object(stored) and digest_now is not None and stored.get("digest") != digest_now
    came = stored_reads is not None and not changed_reads and _came_in_copy(D, stored_reads, warm.stored_unread(stored))
    magic = magic_mode(D)
    cold_now = _cold_digest(D, warm.stored_styles(stored), magic)
    args = latexmk_args(D, magic)
    pages = len(list(cur.glob("page-*.png")))
    holds = digest_now is not None and warm.recipe_matches(stored, cfg.dpi, main_rel, args, digest_now, cold_now)
    if not force and scan is not None and holds and not came:
        cur_reads = source_scan_queries.read_in_scan(scan, build_inputs_queries.build_inputs(D, cur.name))
        seen = source_scan_queries.fingerprint_of(source_scan_queries.without_apart(D, scan, cur_reads))
        if (
            pages
            and _signature(cur / D.pdf_name) is not None
            and _signature(cur / (D.main.stem + ".synctex.gz")) is not None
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
    if not force and keep and (warm.goes_cold(stored, cold_now) or _prints_its_own_name(D, stored_reads)):
        clear_byproducts(D)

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
    began = _run_mark(D)
    # A single document runs in the build root as before; a --doc document runs in the folder holding its main .tex (Doc.out).
    # Without a standard input TeX ends when it is interrupted, where it would ask a terminal what to do.
    rc, out, timed_out = run_logged(
        ["latexmk", *args, *rerun, D.main.name],
        D.out,
        cfg.timeout,
        env=latexmk_env(D),
        stdin=subprocess.DEVNULL,
        give_up=waiting,
    )
    if waiting.ended:
        return _MadeWay()
    with contextlib.suppress(OSError):
        atomic_write(D.dir / "build.log", out)
    tail = "\n".join(out.splitlines()[-40:])[-4000:]
    if (advice := lacking_advice(out)) is not None:
        tail = "%s\n%s" % (tail, advice)
    # From here on every output is read where the manuscript's code cannot put a link in its place.
    outputs = _take_outputs(D, names)
    pdf, syn, texlog, aux, fls, bbl, ilg, blg = (outputs.folder / name for name in names)

    def written(f: Path) -> bool:
        """f is a plain file this latexmk run wrote (it is new or changed since before the run)."""
        now = outputs.signatures.get(f.name)
        return now is not None and now != before[f.name]

    errors = _errors_of_run(
        D,
        scan or {},
        _RunSaid(
            printed=out,
            log=texlog if written(texlog) else None,
            recorder=build_inputs_queries.read_recorder(fls) if written(fls) else None,
            bibliography=_read_text(blg) if written(blg) else None,
            entries=_read_text(bbl) if bbl.name in outputs.signatures else None,
        ),
    )

    # A warm copy where latexmk compiled nothing: the PDF, SyncTeX and .aux it left are the last run's, which matched the
    # manuscript then and still do. latexmk prints its up-to-date line after every successful run, so the line alone
    # proves nothing: this run must have left the PDF untouched, and latexmk's target must be exactly <main>.pdf
    # (warm.vouched; an $out_dir or -jobname names another).
    settled = warm.vouched(
        out,
        D.main.stem,
        bool(keep),
        rc,
        timed_out,
        before[pdf.name],
        outputs.signatures.get(pdf.name),
        _is_file_in(D.out),
    )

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
        extra.append(
            recorder
        )  # what this build read, kept with its pages (build_inputs_queries.build_inputs reads it back)
        made, late = _build_reads(D, fls_text, began)
        # The bibliography this build printed, for a drag on an entry (built_source.references_of). Asked of the .fls and not
        # of `written`: a run that prints the last run's .bbl again starts no bibtex.
        if warm.fls_lists(fls_text, D.out, bbl.name) and bbl.name in outputs.signatures:
            extra.append(bbl)
    # How this build made its pages, for the next build: its cold digest always (a document with the recorder off stays
    # warm on .tex edits), and what it read only with its .fls (no skip without one).
    logs = [_read_text(log) for log in (ilg, blg)]
    styles = _resolve_styles(D, warm.log_styles(*logs), made.inside if made is not None else frozenset())
    recipe = warm.recipe(
        cfg.dpi,
        main_rel,
        args,
        made,
        reads_digest(D.build, made, late, _copy_digest(D)) if made is not None else None,
        styles,
        _cold_digest(D, styles, magic),
        _seen_unread(D, made, began) if made is not None else None,
    )
    notes = {warm.RECIPE_NAME: json.dumps(recipe, ensure_ascii=False)}
    if current(aux):
        rows = _contents(D, aux)
        if rows:
            notes[page_folder_store.CONTENTS_NAME] = rows
    if scan is not None:
        # The lines SyncTeX numbers: the copy's files as latexmk left them, kept with the pages for later picks - the
        # manuscript's text sources this build read, and whatever else its SyncTeX names as an input.
        inputs = _synctex_named(D, syn, scan)
        kept = built_source.collect(D.build, _sources_read(D, scan, made), inputs)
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


RENDER_WORKERS_MAX = 8  # pdftoppm processes one render runs at once, at most
RENDER_TIMEOUT_S = 600  # one render's whole budget; each page gets what is left of it
# In a PDF of more than RUN_FROM pages one pdftoppm draws RUN_PAGES neighbours. Before it draws anything it walks the
# PDF's pages up to the one it is asked for, so in a book the start of a process costs up to twice the page itself.
# A shorter document starts fast and keeps a process per page, which spreads its pages over the processors better.
RUN_FROM = 100
RUN_PAGES = 4
RUN_BYTES = 32 << 20  # what the images of one run may take in memory; a larger page is drawn on its own
PART_DIR_RE = re.compile(r"\.pages-.*\.part")  # a page folder being drawn: no client may ask for it (valid_build_name)


def available_cpus() -> int:
    """The CPUs this process may run on: its affinity set where the platform has one (Linux - a container or a
    taskset narrows it), else os.cpu_count(), and one when neither is known.

    os.sched_getaffinity is looked up when called, not named statically: macOS and Windows lack it, and typeshed
    declares it only for the other platforms, so a static reference fails the type check as macOS while the Linux
    run passes."""
    affinity = getattr(os, "sched_getaffinity", None)
    try:
        if affinity is not None:
            return max(1, len(affinity(0)))
    except (AttributeError, OSError):
        pass
    return os.cpu_count() or 1


def render_workers() -> int:
    """How many pages one render draws at once: min(RENDER_WORKERS_MAX, available_cpus())."""
    return min(RENDER_WORKERS_MAX, available_cpus())


def _last_line(err: bytes) -> str:
    """A tool's last non-empty stderr line, for a failure's detail ("" when it said nothing)."""
    lines = err.decode("utf-8", "replace").strip().splitlines()
    return lines[-1].strip()[:200] if lines else ""


def count_pages(pdf: Path, timeout: float) -> tuple[int, bytes] | str:
    """The number of pages pdfinfo reads in pdf, with its report (page_report), or why there is none (a detail for
    PagesNotRendered render)."""
    try:
        r = page_report(pdf, timeout)
    except FileNotFoundError:
        return "pdfinfo not found"
    except subprocess.TimeoutExpired:
        return "pdfinfo timed out"
    if r.returncode != 0:
        return "pdfinfo exit %d: %s" % (r.returncode, _last_line(r.stderr))
    m = re.search(rb"^Pages:\s+(\d+)\s*$", r.stdout, re.MULTILINE)
    if m is None:
        return "pdfinfo gave no page count"
    n = int(m.group(1))
    return (n, r.stdout) if n else "the PDF has no pages"


def draw_page(pdf: Path, page: int, dpi: int, dest: Path, deadline: float, cropped: bool = False) -> str | None:
    """Draw page `page` of pdf at dpi with its own pdftoppm (a PPM on stdout) and write it to dest as a PNG
    (limn.builds.png): its whole paper, or its CropBox when it is cropped (limn.platform.pdf.PageBoxes) - what the
    viewer's pdf.js shows. None when the page is written; otherwise why not (the page, and pdftoppm's last message)."""
    left = deadline - time.monotonic()
    if left <= 0:
        return _out_of_time(page)
    try:
        part = ["-cropbox"] if cropped else []
        r = run_tool(
            ["pdftoppm", "-r", str(dpi), "-f", str(page), "-l", str(page), "-singlefile", *part, str(pdf)], left
        )
    except FileNotFoundError:
        return "pdftoppm not found"
    except subprocess.TimeoutExpired:
        return _out_of_time(page)
    if r.returncode != 0:
        return "page %d: pdftoppm exit %d: %s" % (page, r.returncode, _last_line(r.stderr))
    return _keep_page(r.stdout, page, dpi, dest)


def _out_of_time(page: int) -> str:
    """What is said when the render's time ended at page: the limit, and what shortens the drawing."""
    return "%d쪽에서 쪽 그림의 시간 한도(%d초)가 끝났습니다. 서버를 시작할 때 --dpi 를 낮추면 빨리 그립니다." % (
        page,
        RENDER_TIMEOUT_S,
    )


def _keep_page(image: bytes | memoryview, page: int, dpi: int, dest: Path) -> str | None:
    """Write the PPM pdftoppm drew of page to dest as a PNG; None when it is written, otherwise why not."""
    img = png.parse_ppm(image)
    if img is None:
        return "page %d: pdftoppm wrote no PPM image" % page
    try:
        dest.write_bytes(png.png_from_ppm(img, dpi))
    except OSError as e:
        return "page %d: %s" % (page, e)
    return None


def draw_run(pdf: Path, run: range, dpi: int, deadline: float, cropped: bool) -> list[memoryview] | None:
    """The images of the neighbouring pages of run, drawn by one pdftoppm as draw_page has each drawn, or None when it
    did not draw every one of them. It says no page then: draw_page asked for each tells which cannot be drawn."""
    left = deadline - time.monotonic()
    if left <= 0:
        return None
    part = ["-cropbox"] if cropped else []
    first, last = str(run[0]), str(run[-1])
    try:
        r = run_tool(["pdftoppm", "-r", str(dpi), "-f", first, "-l", last, *part, str(pdf)], left)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return png.split_ppms(r.stdout, len(run)) if r.returncode == 0 else None


def page_runs(n: int, report: bytes, cropped: AbstractSet[int], dpi: int) -> list[range]:
    """Pages 1..n as the runs one pdftoppm draws each, in order: a page a run up to RUN_FROM pages; past that up to
    RUN_PAGES neighbours that are all cropped or all not and whose images take RUN_BYTES together at the most. A page
    whose size the report does not tell is a run of its own."""
    if n <= RUN_FROM:
        return [range(page, page + 1) for page in range(1, n + 1)]
    areas = paper_areas(report)
    runs: list[range] = []
    held = 0.0
    for page in range(1, n + 1):
        size = areas[page] * (dpi / 72) ** 2 * 3 if page in areas else float(RUN_BYTES)
        run = runs[-1] if runs else range(0)
        if 0 < len(run) < RUN_PAGES and held + size <= RUN_BYTES and (page in cropped) == (run[0] in cropped):
            runs[-1], held = range(run.start, page + 1), held + size
        else:
            runs.append(range(page, page + 1))
            held = size
    return runs


def draw_pages(
    pdf: Path,
    folder: Path,
    dpi: int,
    workers: int,
    on_drawn: Callable[[PagesDrawn], None] | None = None,
    on_report: Callable[[bytes], None] | None = None,
) -> str | None:
    """Draw every page of pdf into folder as page-<n>.png, n zero-padded to the page count's digits as
    `pdftoppm -png` names them, with at most `workers` pdftoppm processes at once, page 1 first. None when every page
    is written; otherwise the first failure's detail - the pages not yet started are not drawn. A process draws one page
    or, in a long PDF, a few neighbours (page_runs); where such a run fails its pages are drawn one at a time.

    on_drawn, when given, hears the count: PagesDrawn(0, n) once pdfinfo has counted n pages, then one more for each
    page written, in the order pages finish. The calls are serialized, so the counts it hears only grow; a PDF without
    a page count gets none, and a failed page stops them short of n. on_report, when given, gets the pdfinfo report the
    pages were counted in (page_report)."""
    deadline = time.monotonic() + RENDER_TIMEOUT_S
    counted = count_pages(pdf, max(0.001, deadline - time.monotonic()))
    if isinstance(counted, str):
        return counted
    n, report = counted
    if on_report is not None:
        on_report(report)
    cropped = {page for page, boxes in special_pages(report).items() if boxes.cropped}
    width = len(str(n))
    stop = threading.Event()
    counting = threading.Lock()
    drawn = 0
    if on_drawn is not None:
        on_drawn(PagesDrawn(0, n))

    def one(page: int, image: memoryview | None) -> str | None:
        """Keep one page's image, drawing it when there is none, unless another page already failed, and count it once
        written."""
        nonlocal drawn
        if stop.is_set():
            return None
        dest = folder / ("page-%0*d.png" % (width, page))
        if image is None:
            why = draw_page(pdf, page, dpi, dest, deadline, page in cropped)
        else:
            why = _keep_page(image, page, dpi, dest)
        if why is not None:
            stop.set()
            return why
        with counting:
            drawn += 1
            if on_drawn is not None:
                on_drawn(PagesDrawn(drawn, n))
        return None

    def several(run: range) -> str | None:
        """Draw the pages of one run; the first failure's detail when one of them cannot be drawn."""
        together = len(run) > 1 and not stop.is_set()
        images = draw_run(pdf, run, dpi, deadline, run[0] in cropped) if together else None
        for page, image in zip(run, images or repeat(None), strict=False):
            why = one(page, image)
            if why is not None:
                return why
        return None

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = [pool.submit(several, run) for run in page_runs(n, report, cropped, dpi)]
        failures = [why for why in (f.result() for f in futures) if why is not None]
    return failures[0] if failures else None


def _new_build_name(D: BuildDoc, stamp: str | None = None) -> str:
    """A free page folder name at stamp (default now): pages-<YYYYmmddHHMMSS>, with the first free -<n> suffix when that folder
    exists or the build history still names it - a name is never given to two builds, so a URL that names a build
    always means the same images."""
    used = set(build_history_store.load_builds(D)["by"])
    bid = stamp or time.strftime("%Y%m%d%H%M%S")
    name = "pages-" + bid
    k = 1
    while (D.dir / name).exists() or name in used:
        name = "pages-%s-%d" % (bid, k)
        k += 1
    return name


@dataclass(frozen=True)
class _PdfSnapshot:
    """The fingerprint of staged bytes and the version signature of their opened source file."""

    src_hash: str
    signature: str


def _stage_pdf(source: Path, target: Path, below: Path) -> _PdfSnapshot:
    """Copy one opened PDF into staging and hash exactly those bytes; propagate read, write or metadata errors.

    source is a regular file named below the folder `below`, and no link below that folder is followed (opened_below).

    The signature is taken from that open descriptor before copying, so an atomic source replacement cannot
    make the captured PDF inherit the replacement's signature. The staged file keeps the opened source's
    mode and timestamps; later rendering and publication use only this private copy.
    """
    digest = hashlib.sha256()
    with opened_below(below, source) as opened, os.fdopen(opened, "rb", closefd=False) as original:
        captured = os.fstat(opened)
        with target.open("wb") as staged:
            for chunk in iter(lambda: original.read(1 << 20), b""):
                staged.write(chunk)
                digest.update(chunk)
    target.chmod(stat.S_IMODE(captured.st_mode))
    os.utime(target, ns=(captured.st_atime_ns, captured.st_mtime_ns))
    return _PdfSnapshot(digest.hexdigest()[:32], stat_signature(captured))


def render_pages(
    D: BuildDoc,
    pdf: Path,
    extra: list[Path],
    dpi: int,
    workers: int | None = None,
    notes: Mapping[str, str] | None = None,
    on_snapshot: Callable[[_PdfSnapshot], None] | None = None,
    remember_geometry: Callable[[Path, bytes], None] | None = None,
    beside: Callable[[Path], object] | None = None,
    below: Path | None = None,
) -> Path | PagesNotRendered:
    """Stage one immutable PDF input, render its pages and publish it with companions and notes.

    The PDF is a regular file, not a link; with `below`, a folder above it, no folder between the two is one either.

    The PDF is copied into the hidden folder before pdfinfo and every page worker open that same copy. Extra
    companions (SyncTeX, .aux, a figure map) and notes (text files by name: recipe.json, the source record
    source.json) join it before publication, and so does what `beside` writes into the hidden folder it is given: it runs
    on a thread of its own while the pages are drawn, and what it raises is raised here. on_snapshot, when supplied, receives the staged fingerprint and opened-source signature.
    D's build state turns to phase render with no count, then holds the count of pages drawn (draw_pages) under
    "drawn"; state_snapshot answers it as `progress` while the build runs (document_store.render_progress).
    Pages are drawn in parallel (draw_pages, at most `workers` at once, render_workers() by default) into a hidden
    folder (.<name>.part) that no client can name; only when every page and companion is in place does it get its
    pages-<build> name, in one rename. The screen keeps showing the old directory until commit_pages. Returns the new
    directory, or why there is none: render (a page could not be drawn; detail names it) or pdf_copy (the PDF or a
    companion could not be stored). The half-made folder is removed even when an unexpected error propagates.
    A half-made folder a killed process left is cleared first."""
    D.dir.mkdir(parents=True, exist_ok=True)
    for d in D.dir.iterdir():
        if d.is_dir() and PART_DIR_RE.fullmatch(d.name):
            shutil.rmtree(d, ignore_errors=True)
    name = _new_build_name(D)
    part = D.dir / ("." + name + ".part")
    part.mkdir(parents=True)
    try:
        document_store.state_update(D, phase="render", drawn=None)
        staged_pdf = part / D.pdf_name
        try:
            snapshot = _stage_pdf(pdf, staged_pdf, pdf.parent if below is None else below)
        except OSError as e:
            return PagesNotRendered("pdf_copy", str(e))
        if on_snapshot is not None:
            on_snapshot(snapshot)
        reports: list[bytes] = []
        with ThreadPoolExecutor(max_workers=1) as aside:
            written = None if beside is None else aside.submit(beside, part)
            why = draw_pages(
                staged_pdf,
                part,
                dpi,
                render_workers() if workers is None else workers,
                lambda c: document_store.state_update(D, drawn=c),
                reports.append if remember_geometry is not None else None,
            )
        if written is not None:
            written.result()
        if why is not None:
            return PagesNotRendered("render", why)
        try:
            for f in extra:
                shutil.copy2(f, part / f.name)
            for note, text in (notes or {}).items():
                (part / note).write_text(text, encoding="utf-8")
        except OSError as e:
            return PagesNotRendered("pdf_copy", str(e))
        newdir = D.dir / name
        try:
            settle_tree(part)  # pages.cur will outlive a loss of power, so what it names must too (commit_pages)
            os.rename(part, newdir)
        except OSError as e:
            return PagesNotRendered("render", "page folder not published: %s" % e)
        if reports and remember_geometry is not None:
            remember_geometry(newdir / D.pdf_name, reports[0])
        return newdir
    finally:
        shutil.rmtree(part, ignore_errors=True)


def commit_pages(D: BuildDoc, newdir: Path, on_swap: Callable[[], None] | None = None, head: str | None = None) -> str:
    """Swaps the pointer to the new page directory in one shot (atomically), keeps only current+previous, and writes built_at/head. head is the short hash.

    head.txt names head when it is given - a figure build command's pages stand for the commit its run started from
    (limn.builds.figure._import_built), even when a pull moved HEAD meanwhile - else the commit checked out now.

    Any other page directory is deleted unless it is held and unexpired (limn.builds.holds): a held one is slimmed
    instead (page_folder_store.slim_pages - its page images go, its PDF, SyncTeX, recorder files and source record stay), so a
    pick against it still resolves. A slimmed directory is never the current one (the pointer only ever names newdir) nor the
    previous one (build_history_store.previous_pages skips it).

    on_swap, when given, is called once, right after the pointer names the new directory and before anything else is
    done (the removal of old directories and the call to git can take seconds): the caller's caches that depend on the
    page on screen are dropped there."""
    prev = document_store.published_pages(D).name  # retain the previous folder even when startup withheld it
    atomic_write(D.dir / "pages.cur", newdir.name)  # a single atomic swap
    if on_swap is not None:
        on_swap()
    # under the holds lock, so a hold set meanwhile either sees its directory gone or is seen here (holds.retention)
    with holds.retention(D) as held:
        for d in D.dir.iterdir():  # keep only current and previous, and slim what is held
            if d.is_dir() and PAGES_DIR_RE.fullmatch(d.name) and d.name not in (newdir.name, prev):
                if d.name in held:
                    with contextlib.suppress(OSError):
                        page_folder_store.slim_pages(d)
                else:
                    shutil.rmtree(d, ignore_errors=True)
    atomic_write(D.dir / "built_at.txt", datetime.now().astimezone().isoformat(timespec="seconds"))
    head_short = _published_head(D) if head is None else head
    atomic_write(D.dir / "head.txt", head_short)
    return head_short


# ---------------------------------------------------------------- View-only PDF documents
#
# A PDF with no LaTeX source (reviewer comments, etc.) has no rebuild. Instead, when that PDF file changes
# (mtime/size/inode), the page images are re-rendered - since it goes through the same tracked build (run_tracked ->
# history/build_seq), the viewer updates the screen exactly as it would for a LaTeX rebuild.


def stat_signature(st: os.stat_result) -> str:
    """ "<mtime_ns>:<size>:<inode>" of a stat result: the version signature of every file a watch follows (a view-only
    PDF, a figure document's PDF and, as the first part of its signature, its map).

    A rewrite of the same size that lands in the same filesystem timestamp tick keeps (mtime_ns, size). The inode tells
    such a version apart when the writer replaced the file atomically (wrote a new file and renamed it over): the new
    file is created while the old one still holds its inode, so two consecutive versions differ in it. An overwrite in
    place keeps all three, which this signature cannot see (docs/handbook/build-sync.md §보기 전용 PDF 문서)."""
    return "%d:%d:%d" % (st.st_mtime_ns, st.st_size, st.st_ino)


def pdf_signature(D: BuildDoc) -> str | None:
    """stat_signature ("<mtime_ns>:<size>:<inode>") of view-only document D's PDF, or None when it cannot be read
    (missing). The document is the file registered at startup: a link that came in its place, or in a folder's on the way
    to it, leads to another file and counts as missing. pdf_sig.txt holds it as of the last render, and a value in the older "<mtime_ns>:<size>" format differs
    from every new one, so the first watch pass after an upgrade renders each view-only PDF once more."""
    try:
        return stat_signature(stat_below(D.registered_manuscript, D.registered_main))
    except OSError:
        return None


def render_pdf_doc(D: BuildDoc, cfg: BuildConfig) -> BuildOk | BuildFailed | BuildAborted:
    """The 'build' of view-only document D - renders its PDF into page images at cfg.dpi. No LaTeX, SyncTeX, or pull.
    Its fingerprint and recorded signature identify the staged input: page counting, every page renderer and the
    published companion use that same PDF even when the source advances. The signature is recorded (pdf_sig.txt)
    after a render, successful or not, so a failed version is retried only when the source changes. A missing PDF
    is BuildAborted pdf_missing naming it; a staging failure is BuildFailed pdf_copy and leaves the old pages."""
    t0 = time.time()
    sig = pdf_signature(D)
    if sig is None:
        return BuildAborted("pdf_missing", str(D.main))
    snapshot: _PdfSnapshot | None = None

    def captured(value: _PdfSnapshot) -> None:
        """Retain only facts from the PDF copy this render actually captured, its fingerprint bound to D's registration."""
        nonlocal snapshot
        snapshot = _PdfSnapshot(
            source_parse.bind_registration(source_scan_queries.registration(D), value.src_hash), value.signature
        )

    newdir = render_pages(
        D,
        D.registered_main,
        [],
        cfg.dpi,
        on_snapshot=captured,
        remember_geometry=cfg.remember_geometry,
        below=D.registered_manuscript,
    )
    src_hash = None if snapshot is None else snapshot.src_hash
    if snapshot is not None:
        sig = snapshot.signature
    if isinstance(newdir, PagesNotRendered):
        failed = BuildFailed(newdir.kind, newdir.detail, None, [], round(time.time() - t0, 1), None, None, src_hash)
        # never retries the same file every 3 seconds - re-renders only when the file changes
        with contextlib.suppress(OSError):
            atomic_write(D.dir / "pdf_sig.txt", sig)
        return failed
    head = commit_pages(D, newdir)
    with contextlib.suppress(OSError):
        atomic_write(D.dir / "pdf_sig.txt", sig)
    return BuildOk(
        "", round(time.time() - t0, 1), None, None, src_hash, head, newdir.name, len(list(newdir.glob("page-*.png")))
    )


def pdf_changed(D: BuildDoc) -> bool:
    """Has view-only document D's PDF changed since its page images were last rendered (or have they never been
    rendered)? An unreadable signature counts as absent. False when the PDF is missing."""
    sig = pdf_signature(D)
    if sig is None:
        return False
    try:
        done = (D.dir / "pdf_sig.txt").read_text().strip()
    except (OSError, UnicodeDecodeError):
        done = ""
    return sig != done


def refresh_pdf_doc(D: Doc, start: Callable[[Doc], BuildStarted | BuildBusy]) -> bool:
    """If watched document D's PDF changed (pdf_changed), start its tracked re-render with `start` (the composition
    root's background build). True when a render started; False for a document the watch does not follow (not
    D.watches_files), an unchanged or missing PDF, or a render already running (start answered BuildBusy)."""
    if not D.watches_files or not pdf_changed(D):
        return False
    return isinstance(start(D), BuildStarted)


# Builds that write a line map
SNAPSHOT_LIMIT = 256 * 1024 * 1024
PDF_LIMIT = 256 * 1024 * 1024
TYPST_WORK = ".typst-"  # how the name of a build's working folder in the document's state folder begins
INSTALL = "Install the matching limn-typst on PATH with cargo install --locked --path typst"


def mapped_signature(doc: Manuscript, state: Path) -> bytes:
    """Names and stat signatures detect edits, replacements, additions and removals without hashing contents."""
    digest = hashlib.sha256()
    for name, entry in source_list_queries.iter_sources(doc, doc.src, state, keep_apart=True):
        st = entry.stat(follow_symlinks=False)
        digest.update(repr((name, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)).encode())
    return digest.digest()


def _mapped_snapshot(doc: Manuscript, state: Path, dest: Path) -> dict[str, source_scan_queries.ScannedSource]:
    """Read through the registered root, refusing symlinks even if a parent changed after startup."""
    if doc.registered_manuscript.resolve() != doc.registered_manuscript or doc.src.resolve() != doc.registered_src:
        raise ValueError("The source root changed")
    scan: dict[str, source_scan_queries.ScannedSource] = {}
    remaining = SNAPSHOT_LIMIT
    for name, entry in source_list_queries.iter_sources(doc, doc.src, state, keep_apart=True):
        rel = (doc.registered_src / name).relative_to(doc.registered_manuscript)
        when = entry.stat(follow_symlinks=False).st_mtime
        raw = read_below(doc.registered_manuscript, rel.as_posix(), remaining)
        if raw is None:
            raise ValueError(f"Unreadable or oversized input: {name}")
        remaining -= len(raw)
        path = dest / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        scan[name] = source_scan_queries.ScannedSource(hashlib.sha256(raw).digest(), when)
    return scan


def _typst_companions(out: Path, root: Path, scan: dict[str, source_scan_queries.ScannedSource], main: str) -> Produced:
    """Check the helper protocol, source coordinates and PDF identity before rendering."""
    raw = read_below(out, typst_parse.MAP_NAME, typst_parse.MAP_LIMIT)
    pdf = read_below(out, "document.pdf", PDF_LIMIT)
    if raw is None or not pdf or not pdf.startswith(b"%PDF-"):
        raise ValueError("Missing or oversized Typst output. " + INSTALL)
    data = typst_parse.decode(raw)
    if data.get("pdf_sha256") != hashlib.sha256(pdf).hexdigest():
        raise ValueError("Typst map and PDF do not match")
    inputs = typst_parse.inputs(data.get("inputs"))
    if main not in inputs or not inputs.issubset(scan):
        raise ValueError("Invalid Typst input list")
    names = {n for n in inputs if n.lower().endswith(".typ")}
    files = built_source.collect(root, (), names)
    if names != files.keys():
        raise ValueError("Typst sources exceed the source record limit")
    ours = typst_parse.in_source_lines(data, files)
    pages, _ = typst_parse.parse(ours, files)
    return Produced(
        raw.decode() if ours is data else json.dumps(ours, ensure_ascii=False), files, pages, frozenset(inputs)
    )


# Compile the snapshot in folder `root` into `out`, whose files outlive the call: (out, root, scan) -> the run.
MapCompiler: TypeAlias = Callable[[Path, Path, dict[str, source_scan_queries.ScannedSource]], CompilerRun]


def compile_typst(
    doc: Manuscript, cfg: document_store.BuildConfig, pull: Checkout | None, attempted: Callable[[bytes], None]
) -> FinishedBuild:
    """Build a Typst document with the limn-typst helper (compile_mapped)."""

    def helper_run(out: Path, root: Path, scan: dict[str, source_scan_queries.ScannedSource]) -> CompilerRun:
        """Run the helper on the snapshot and check what it wrote."""
        tail = ""
        try:
            helper = shutil.which("limn-typst")
            if not helper or not Path(helper).is_absolute():
                raise ValueError(INSTALL)
            main = doc.main_rel.as_posix()
            rc, log, timed_out = run_logged(
                [helper, "--protocol=1", main, str(out)], root, cfg.timeout, stdin=subprocess.DEVNULL
            )
            tail = log[-8000:]
            if timed_out:
                return CompilerRun(tail, CompilerLate())
            if rc != 0:
                if rc is None or "usage: limn-typst" in log:
                    raise ValueError(INSTALL)
                named = built_source.lines_of(root, sorted(scan.keys() & typst_parse.error_files(log)))
                return CompilerRun(tail, CompilerFailed(f"exit {rc}", typst_parse.errors(log, named, main)))
            return CompilerRun(tail, _typst_companions(out, root, scan, main))
        except (OSError, ValueError, OverflowError, RecursionError) as exc:
            return CompilerRun(tail, CompilerFailed(str(exc)))

    return compile_mapped(doc, cfg, pull, attempted, "typst", helper_run)


def compile_mapped(
    doc: Manuscript,
    cfg: document_store.BuildConfig,
    pull: Checkout | None,
    attempted: Callable[[bytes], None],
    phase: LineMapPhase,
    compiler: MapCompiler,
) -> FinishedBuild:
    """The build of a document whose compiler writes a line map: snapshot, compile, check, draw, publish at once.

    Called under the normal document build lock, so a working folder found here is what a killed server left; it is
    removed first. Only the snapshot step holds the checkout. A failure keeps the pages on screen and carries the kind
    `phase`."""
    start = time.monotonic()
    doc.dir.mkdir(parents=True, exist_ok=True)
    for left in doc.dir.glob(TYPST_WORK + "*"):
        shutil.rmtree(left, ignore_errors=True)
    with tempfile.TemporaryDirectory(prefix=TYPST_WORK, dir=doc.dir) as folder:
        out = Path(folder)
        root = out / "src"
        root.mkdir()
        if pull:
            document_store.state_update(doc, phase="pull")
        with pull() if pull else contextlib.nullcontext(None) as pulled:
            document_store.state_update(doc, phase="copy")
            head = checked_out_head(doc)
            try:
                # Sample after pulling, before reading. An edit during the copy must trigger another build.
                attempted(mapped_signature(doc, cfg.state))
                scan = _mapped_snapshot(doc, cfg.state, root)
            except (OSError, ValueError) as exc:
                return BuildFailed(phase, str(exc), None, [], round(time.monotonic() - start, 1), pulled, None, None)
        when = max((f.mtime for f in scan.values()), default=0.0)
        src_hash = source_scan_queries.fingerprint_of(scan, mapped=doc)
        document_store.state_update(doc, phase=phase)
        ran = compiler(out, root, scan)
        tail = ran.log
        match ran.made:
            case Produced(pages=count, reads=reads) as produced:
                notes = {
                    typst_parse.MAP_NAME: produced.lines,
                    built_source.SOURCE_NAME: built_source.encode(produced.sources),
                    typst_parse.INPUT_NAME: json.dumps(sorted(reads)),
                }
            case CompilerLate():
                return BuildFailed("timeout", "", tail, [], round(time.monotonic() - start, 1), pulled, when, src_hash)
            case CompilerFailed(why=why, errors=errors):
                return BuildFailed(
                    phase, why, tail, [*errors], round(time.monotonic() - start, 1), pulled, when, src_hash
                )
        if len(notes[built_source.SOURCE_NAME].encode()) > built_source.RECORD_MAX_BYTES:
            late = round(time.monotonic() - start, 1)
            return BuildFailed(phase, "Oversized source record", tail, [], late, pulled, when, src_hash)
        kept = source_scan_queries.without_apart(doc, scan, reads)
        src_hash = source_scan_queries.fingerprint_of(kept, mapped=doc)
        when = max((f.mtime for f in kept.values()), default=0.0)
        new = render_pages(doc, out / "document.pdf", [], cfg.dpi, notes=notes, remember_geometry=cfg.remember_geometry)
        elapsed = round(time.monotonic() - start, 1)
        match new:
            case Path():
                pass
            case PagesNotRendered(kind, detail):
                return BuildFailed(kind, detail, tail, [], elapsed, pulled, when, src_hash)
        if len(list(new.glob("page-*.png"))) != count:
            shutil.rmtree(new)
            return BuildFailed(phase, "PDF page count mismatch", tail, [], elapsed, pulled, when, src_hash)
        made_from = scan if doc.numbers_paragraphs else {name: scan[name] for name in reads}
        doc.freshness.keep_made_from(new.name, {name: file.digest for name, file in made_from.items()})
        short = commit_pages(doc, new, lambda: source_mtime_store.expire_src_mtime(doc), head=head)
        return BuildOk(tail, elapsed, pulled, when, src_hash, short, new.name, count)
