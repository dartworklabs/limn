"""The build copy of a LaTeX manuscript: taken with rsync or copytree, and the signature of what it takes."""

import contextlib
import hashlib
import os
import re
import shutil
import stat
import subprocess
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from limn.builds.document_store import BuildDoc
from limn.builds.sealed_copy_service import sealed_copy
from limn.builds.source_list_queries import BUILD_EXCLUDE_DIRS
from limn.platform.files import in_folder, state_in_source
from limn.platform.json_parse import is_list
from limn.platform.process import ends_with_limn


def _rsync_literal(name: str) -> str:
    """name as an rsync pattern that matches only itself: rsync reads a backslash as an escape only in a pattern that
    holds a wildcard (*, ?, [), so a name with one gets every wildcard and backslash escaped, and any other name is
    already literal."""
    if not any(c in name for c in "*?["):
        return name
    return re.sub(r"([*?\[\\])", r"\\\1", name)


class ManuscriptCopyError(Exception):
    """The build copy of the manuscript is incomplete or stale; the message says why (exit code, last error line)."""


def copy_manuscript(src: Path, dest: Path, state: Path, keep: tuple[str, ...] = (), *, sealed: bool = False) -> None:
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

    sealed: the copy of a paper that must reach nothing but its own files. It is made without rsync, and has neither a
    repository nor a link that leads out of src (limn.builds.sealed_copy_service).
    """
    copy_once = _sealed_once if sealed else _copy_once
    gone = copy_once(src, dest, state, keep)
    for _ in range(COPY_ATTEMPTS - 1):
        if not gone:
            break
        gone = copy_once(src, dest, state, keep)
    lost = [name for name in gone if ".git" not in PurePosixPath(name).parts]
    if lost:
        raise ManuscriptCopyError("files kept vanishing while they were copied: %s" % ", ".join(lost[:3]))
    if not sealed:  # a sealed copy is made with these modes
        _own_copy(dest)


def _own_copy(dest: Path) -> None:
    """Let this account write in every folder and file of the copy: a copy has the modes of its original, and in a
    manuscript kept read-only LaTeX could write no .aux, BibTeX not replace a committed .bbl, and the next copy remove
    nothing. Links are left alone, since what they lead to may be the manuscript's. Best effort: what stays closed fails
    where it is written."""
    for folder, folders, files in os.walk(dest):
        for name in (".", *folders, *files):
            path = os.path.join(folder, name)
            with contextlib.suppress(OSError):
                mode = os.lstat(path).st_mode
                wanted = stat.S_IRWXU if stat.S_ISDIR(mode) else stat.S_IRUSR | stat.S_IWUSR
                if mode & wanted != wanted and (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                    os.chmod(path, stat.S_IMODE(mode) | wanted)


COPY_ATTEMPTS = 3
COPY_TIMEOUT_S = 300  # seconds one pass may take
TOO_LONG = "%d초 안에 끝나지 않았습니다. 원고가 쓰지 않는 큰 파일(데이터, 모델, 영상)은 원고 폴더 밖으로 옮기세요."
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


def _sealed_once(src: Path, dest: Path, state: Path, keep: tuple[str, ...]) -> list[str]:
    """One pass of a sealed copy_manuscript; as _copy_once."""
    try:
        return sealed_copy(src, dest, state, keep, COPY_TIMEOUT_S)
    except TimeoutError as e:
        raise ManuscriptCopyError(TOO_LONG % COPY_TIMEOUT_S) from e
    except OSError as e:
        raise ManuscriptCopyError(str(e)) from e


def _copy_once(src: Path, dest: Path, state: Path, keep: tuple[str, ...]) -> list[str]:
    """One pass of copy_manuscript: the files, below src, that were listed and gone when their turn came. The rest of
    the copy is whole then, and what src no longer has is out of dest."""
    _own_copy(dest)  # the last copy's modes, or those of a pass that broke off, must not close it to this one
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
                # The first line names the file and what is wrong with it, the last only counts.
                lines = said.replace(str(src) + "/", "").strip().splitlines() or ["(no message)"]
                raise ManuscriptCopyError("rsync exit %d: %s" % (code, "\n".join(dict.fromkeys((lines[0], lines[-1])))))
        else:  # must still work without rsync
            if dest.is_dir():
                _clear_except(dest, (), frozenset(keep))
            ignore = _copy_ignore(src, state, frozenset(keep))
            links: dict[str, str] = {}

            def without_links(folder: str, names: list[str]) -> set[str]:
                """The names of folder that ignore skips, and its links into the copy, which `links` keeps."""
                out = ignore(folder, names)
                own = {n: text for n in names if n not in out and (text := _link_inside(src, Path(folder, n)))}
                links.update((os.path.relpath(os.path.join(folder, n), src), text) for n, text in own.items())
                return out | set(own)

            try:
                shutil.copytree(src, dest, ignore=without_links, dirs_exist_ok=True)
            except shutil.Error as e:
                gone = _gone_from(e.args, src)
                if gone is None:
                    raise
                return gone
            _own_copy(dest)
            for place, text in links.items():
                os.symlink(text, dest / place)
        return []
    except subprocess.TimeoutExpired as e:
        raise ManuscriptCopyError(TOO_LONG % COPY_TIMEOUT_S) from e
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
        case (rows,) if is_list(rows):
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


def _link_inside(src: Path, entry: Path) -> str | None:
    """What a link of the manuscript says when it leads, by a relative way through the folder src, to something the copy
    holds: the copy without rsync keeps such a link, as rsync does, so that a file read by two names stays one file there
    and a place on the page finds it by either. None for anything else, whose content is copied."""
    try:
        text = os.readlink(entry)
    except OSError:
        return None
    base, at = os.path.realpath(src), os.path.realpath(entry)
    way = os.path.normpath(os.path.join(os.path.relpath(entry.parent, src), text))
    held = Path(at).relative_to(base).parts if at.startswith(base + os.sep) else ()
    if os.path.isabs(text) or not held or way.split(os.sep)[0] == os.pardir or not os.path.exists(at):
        return None
    if at.endswith(".synctex.gz") or any(part in BUILD_EXCLUDE_DIRS for part in held):
        return None
    return text if os.path.realpath(os.path.join(base, way)) == at else None


def _copy_ignore(src: Path, state: Path, keep: frozenset[str]) -> Callable[[str, list[str]], set[str]]:
    """shutil.copytree's ignore for copy_manuscript without rsync: BUILD_EXCLUDE_DIRS and *.synctex.gz by name, what is
    in the state folder, and the kept paths (keep, POSIX below src) at their place, so a source file of a kept name is
    never copied over the build's. Each entry is judged with symlinks resolved: copytree copies what most links lead to, so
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
