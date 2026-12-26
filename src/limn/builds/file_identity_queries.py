"""What tells one state of a file from another: digest, stat signature and token, and bounded reads of its text."""

import contextlib
import hashlib
import os
import shutil
import stat
from collections.abc import Callable
from pathlib import Path


def is_file_in(folder: Path) -> Callable[[str], bool]:
    """Whether a name is a plain file in folder; a name the system cannot look up (too long) is none."""

    def is_file(name: str) -> bool:
        try:
            return (folder / name).is_file()
        except OSError:
            return False

    return is_file


def head_text(f: Path, size: int) -> str | None:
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


def stat_token(f: str) -> bytes | None:
    """f's mtime_ns and size as bytes, or None when it cannot be stat'ed - how a file outside the copy is compared."""
    try:
        st = os.stat(f)
    except OSError:
        return None
    return b"%d:%d" % (st.st_mtime_ns, st.st_size)


TEXT_CAP = 1 << 20  # the most a latexmkrc, .ilg or .blg read here may hold


def small_regular(f: Path, cap: int = TEXT_CAP) -> bytes | None:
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


def read_text(f: Path) -> str | None:
    """f's text (bytes that are not UTF-8 replaced) when it is a small plain file (small_regular), else None."""
    data = small_regular(f)
    return None if data is None else data.decode("utf-8", errors="replace")


def rc_token(f: Path) -> bytes | None:
    """How an rc file is compared: the SHA-256 of its bytes when it is a small plain file; otherwise - a symlink, a
    device, a file over TEXT_CAP - never read: its kind, the link's target and what stat says of it stand in. None when
    there is nothing there."""
    try:
        st = os.lstat(f)
    except OSError:
        return None
    data = small_regular(f)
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


def tool_token(name: str) -> bytes:
    """Which program PATH gives for name now, and its version as its stat tells it."""
    found = shutil.which(name)
    real = os.path.realpath(found) if found else ""
    return b"%s=%s;" % (os.fsencode(real), stat_token(real) or b"-")


def signature(f: Path) -> tuple[int, int, int] | None:
    """(mtime_ns, size, inode) of f when it is a plain file (not a symlink), else None."""
    try:
        st = os.lstat(f)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino) if stat.S_ISREG(st.st_mode) else None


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
