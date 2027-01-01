"""File helpers shared across the server: crash-safe replacement, and where a named path lies in the manuscript tree.

atomic_write serves every writer of the state directory (pins, people, tokens, build history): a reader - another
request, another process, an agent reading pins.md - must only ever see the old file or the new one, never a
half-written file. What gets written is the caller's business. store_lock serialises one read-modify-write of a
state file across processes (the server and the `limn member` / `limn token` commands). A killed process leaves the
file it was still writing beside the real one; unfinished_writes names those, for the start that removes them.

tree_part is the one rule for what belongs to the manuscript tree (under the root, symlinks resolved, under no
dot-named part such as .git or .env, and not in the state folder when --state-dir puts it inside the manuscript).
file_in_tree applies it to a path a request or SyncTeX names: the request
parsers (limn.web.parse) turn its refusals into 400 answers, the selection resolver (server.pick) into its own
message. A close's recorded changes (limn.web.parse) and a stored pin path (limn.pins.location.lookup) are judged by tree_part too.
tree_bounds resolves the tree's two folders once for a caller that judges many paths in one computation; part_within
and file_within are then tree_part and file_in_tree against those bounds - one rule, never a second copy of it.
in_state_folder is the rule's state part for a caller that judges a path of its own (a recorded change, a picture, the
startup): the state folder is told by the folder itself, never by how a path spells it. state_in_tree says at which
places of the tree it stands, for what names it instead of asking path by path (a build copy, a Git pathspec).
A file's name is the one its folder lists: resolve_below gives a path in that spelling, however Unicode composed the name
it was asked by, and every judgment here goes through it.

tex_lines is how every line number is counted when a manuscript file is read; ManuscriptFile.read_bounded reads a
small producer file (a document's verdict words) without ever holding more than its limit - read_file_bounded reads
the one file Limn reads outside the manuscript tree (the repository's document claims) the same way - and ManuscriptFile.identity
tells whether a file is still the version read before (a tree image's revalidation) by a stat that never opens it; vendor_file is the name
guard of the bundled library files the viewer loads (PDF.js, the Pretendard font).
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import os
import re
import shutil
import stat
import tempfile
import threading
import time
import unicodedata
from collections.abc import Callable, Collection, Generator, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TypeAlias

from limn.platform.effects import require_writer
from limn.platform.paragraph_parts import FILE_LIMIT, Unreadable, holds_paragraphs
from limn.platform.paragraphs import keep_lines, kept_lines, paragraph_lines
from limn.platform.text import is_utf8, manuscript_text, name_among, split_lines

SETTLED_NS = 2_000_000_000  # an identity older than this tells versions apart on a file system with a coarse clock
PATH_MAX_CHARS = 4096  # a longer name is refused before it reaches the file system
# How the files that are not in place yet are named: staged_write's (.<name>.tmp<process>.<thread>) and the working
# folder of replace_files (this start, then tempfile's eight characters).
UNFINISHED_FILE_RE = re.compile(r"\..+\.tmp[0-9]+\.[0-9]+", re.DOTALL)
WORKING_FOLDER = ".maintenance-"
WORKING_FOLDER_RE = re.compile(re.escape(WORKING_FOLDER) + "[a-z0-9_]{8}")


def staged_name(path: Path) -> Path:
    """The temporary file beside path that this thread's staged_write of path fills: it is there, whole, inside the
    block, for a caller that puts it in place in a way of its own."""
    return path.with_name(".%s.tmp%d.%d" % (path.name, os.getpid(), threading.get_ident()))


@contextlib.contextmanager
def staged_write(path: Path, text: str, mode: int | None = None) -> Generator[Callable[[], None], None, None]:
    """Write text to a temporary file beside path and hand over the step that puts it in path's place (os.replace, so
    readers only ever see the old file or the new one). What needs room on the disk has then succeeded before the
    caller changes anything else; the step itself needs none.

    With mode (e.g. 0o600 for tokens.json) the temporary file is created with that mode, so the content is never
    readable by others, even briefly. A failed write leaves the old file, and the temporary file is gone when the block
    ends, whether or not the step was taken."""
    require_writer()
    tmp = staged_name(path)
    try:
        if mode is None:
            fh = open(tmp, "w", encoding="utf-8")  # noqa: SIM115 - closed by the `with fh:` below
        else:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
            try:
                os.fchmod(fd, mode)  # the umask may have narrowed or (never) widened it
                fh = open(fd, "w", encoding="utf-8")  # noqa: SIM115 - closed by the `with fh:` below
            except BaseException:
                with contextlib.suppress(OSError):
                    os.close(fd)
                raise
        with fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        yield lambda: os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp)


def atomic_write(path: Path, text: str, mode: int | None = None, *, settled: bool = True) -> None:
    """Replace the file at path with text, created with mode when one is given (staged_write): readers only ever see
    the old file or the new one. A failed write or replacement leaves the old file and no temporary file.

    When this returns, the new file also outlives a loss of power (settle_folder), so the caller may tell a person that
    it is saved, and may change next what relied on the old file. An error of that last step alone leaves the new file
    in place, and whether it outlives one is unknown. settled=False leaves the step out, for a file that is made again
    from others or that a later settled write of the same folder covers: a loss of power may bring the old file back,
    but never a part of one."""
    with staged_write(path, text, mode) as put_in_place:
        put_in_place()
    if settled:
        settle_folder(path.parent)


SETTLED_TOGETHER = 16  # files settle_tree flushes at once: 100 page images take 0.08 s instead of 0.5 s on an SSD
# What a file system without an fsync of folders answers, and a folder that this account may write but not list.
NO_FOLDER_SYNC = frozenset({errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EBADF, errno.EACCES, errno.EPERM})


def settle_folder(folder: Path) -> None:
    """Make the names in folder outlive a loss of power: the files created in it, moved into it or removed from it so
    far. An fsync of a file keeps its content alone; the name it was moved to is the folder's. A file system that cannot
    do this keeps names in its own time, and nothing more can be done about it here. OSError when the disk fails."""
    try:
        descriptor = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError as error:
        if error.errno not in NO_FOLDER_SYNC:
            raise


def settle_tree(folder: Path) -> None:
    """Make every regular file below folder and every name in it outlive a loss of power, links not followed. For a
    folder that was filled by ordinary writes and is about to take the place of another. Several files are flushed at
    once, because a disk then writes them together. OSError when the disk fails or a file cannot be read."""

    def settle(file: str) -> None:
        """Flush one regular file; anything else at the name is left alone."""
        if not stat.S_ISREG(os.lstat(file).st_mode):
            return
        descriptor = os.open(file, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    places = [(place, names) for place, _, names in os.walk(folder)]
    with ThreadPoolExecutor(SETTLED_TOGETHER) as pool:
        for _ in pool.map(settle, [os.path.join(place, name) for place, names in places for name in names]):
            pass
    for place, _ in places:
        settle_folder(Path(place))


def unfinished_writes(folder: Path) -> tuple[Path, ...]:
    """What staged_write and replace_files have not finished directly in folder: their temporary files and working
    folders, by name and kind, never a link. A write that is still running has one too, so only a caller that keeps
    every writer of the folder out may take one for what a killed process left. A folder that is not there has none;
    one that cannot be listed raises OSError."""
    try:
        with os.scandir(folder) as entries:
            return tuple(
                Path(entry.path)
                for entry in entries
                if (UNFINISHED_FILE_RE.fullmatch(entry.name) and entry.is_file(follow_symlinks=False))
                or (WORKING_FOLDER_RE.fullmatch(entry.name) and entry.is_dir(follow_symlinks=False))
            )
    except FileNotFoundError:
        return ()


def is_away(path: Path) -> bool:
    """Of a path that cannot be opened because nothing is there: is that because the drive it is on is not mounted,
    rather than because nobody wrote the file yet? So it is for a link whose target is missing and for a file whose
    folder is."""
    return path.is_symlink() or not path.parent.is_dir()


def text_if_there(path: Path) -> str | None:
    """The text of the UTF-8 file at path, or None when nobody has written it yet. A file that is away (is_away) is
    not that: like any file that is there and cannot be read, it raises OSError. ValueError (UnicodeDecodeError) for a
    file that is not UTF-8."""
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        if is_away(path):
            raise
        return None


@contextlib.contextmanager
def store_lock(state: Path, name: str) -> Generator[None, None, None]:
    """Cross-process lock around one read-modify-write of a state file. The running server (record_person) and
    `limn member` / `limn token` may write the same file at once; a thread lock alone would let one of them
    overwrite the other's change with stale data. The lock file (.<name>.lock) stays in the state dir."""
    require_writer()
    fd = os.open(str(Path(state) / (".%s.lock" % name)), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # closing the descriptor releases the lock


class FolderHold:
    """This process's exclusive lock on one lock file (hold_exclusively): held until release() or the process ends."""

    _fd: int

    def __init__(self, fd: int) -> None:
        """Own fd, an open descriptor of the lock file whose exclusive flock this process holds."""
        self._fd = fd

    @property
    def held(self) -> bool:
        """Whether this process still holds the lock (release() has not run)."""
        return self._fd >= 0

    def release(self) -> None:
        """Close the descriptor, which releases the lock. Releasing again does nothing."""
        fd, self._fd = self._fd, -1
        if fd >= 0:
            os.close(fd)


@dataclass(frozen=True)
class HeldElsewhere:
    """Another open file - another process, or another hold in this one - holds the lock on path."""

    path: Path


def hold_exclusively(path: Path) -> FolderHold | HeldElsewhere:
    """Take the exclusive lock (flock) on the lock file at path, creating it empty (0600) when it is not there, without
    waiting: a FolderHold this process keeps until it releases it or ends, or HeldElsewhere when another open file holds
    it. The descriptor is not inherited by child processes (os.open's default), so a build's processes that outlive the
    server cannot keep the lock. Raises OSError when the file cannot be opened (its folder is missing, no permission)."""
    require_writer()
    fd = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return HeldElsewhere(path)
    except BaseException:
        os.close(fd)
        raise
    return FolderHold(fd)


@dataclass(frozen=True)
class BadPath:
    """Not a usable path: not a string, empty, longer than PATH_MAX_CHARS, containing a NUL, or a name no answer can
    tell (limn.platform.text.is_utf8)."""


@dataclass(frozen=True)
class OutsideTree:
    """The path, symlinks resolved, lies outside the tree, under a dot-named part of it or in the state folder
    (tree_part), or cannot be resolved at all."""


@dataclass(frozen=True)
class NotAFile:
    """The path lies inside the tree, but no regular file is there."""


TreePathRefusal: TypeAlias = BadPath | OutsideTree | NotAFile


@dataclass(frozen=True)
class FolderIdentity:
    """Which folder stands at a path, whatever name led there: the device it is on and its number there."""

    device: int
    number: int


# What the system answers for a path that opens nothing: no such name, a file or a loop of links on the way, a name no
# disk can hold.
_NOTHING_THERE = frozenset((errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.ENAMETOOLONG))


def _standing_at(path: Path) -> FolderIdentity | None:
    """What stands at path now - of a link, the link itself - or None when nothing does. Any other OS error propagates:
    the caller cannot tell what the path names."""
    try:
        found = os.lstat(path)
    except OSError as error:
        if error.errno in _NOTHING_THERE:
            return None
        raise
    return FolderIdentity(found.st_dev, found.st_ino)


def in_folder(folder: Path) -> Callable[[Path], bool]:
    """Whether a path - absolute, symlinks resolved, as folder is - is folder or in it, under whatever name the disk opens
    it by: spelled below it, or with what stands at the folder on its way (one lstat a part of the path). OS errors
    propagate from this call and from the question, for a caller that must stop rather than guess."""
    there = _standing_at(folder)

    def asked(path: Path) -> bool:
        """Is path the folder or in it?"""
        if path.is_relative_to(folder):
            return True
        return there is not None and any(_standing_at(at) == there for at in (path, *path.parents))

    return asked


@dataclass(frozen=True)
class LeftOut:
    """What the state folder takes from a manuscript tree: itself and everything in it, wherever in the tree it stands.

    A disk can open one folder under many names - macOS ignores letter case and how an accent is composed, Linux mounts
    a folder at a second place - so a path is in the state folder when the state folder itself stands on its way below
    the root, not when the two are spelled alike. The spelling counts too: it is all there is before the folder exists.
    A state folder above the root or beside it stands on no such way.
    """

    base: Path  # the tree's root, symlinks resolved
    held: Path  # the state folder, symlinks resolved, as the run names it
    folder: FolderIdentity | None  # None while the folder does not exist

    def holds(self, path: Path) -> bool:
        """Is path - below base, absolute, symlinks resolved - the state folder or a path in it? True too when the system
        does not say what stands on the way - except below a folder it lets nobody look into, in a tree the state folder
        is not spelled in: no name there opens a file, whoever's it is, and the tree says so as of any path of its own.
        Asks for metadata only: one lstat a part of path from base on."""
        if self.held.is_relative_to(self.base) and path.is_relative_to(self.held):
            return True
        below = len(path.parts) - len(self.base.parts)
        try:
            return self.folder is not None and any(
                _standing_at(at) == self.folder for at in (path, *path.parents[: max(below, 0)])
            )
        except OSError as error:
            return error.errno != errno.EACCES or self.held.is_relative_to(self.base)


@dataclass(frozen=True)
class StateInTree:
    """A place in a manuscript tree where its state folder stands, for a caller that leaves it out by name."""

    base: Path  # the tree's root, symlinks resolved
    parts: tuple[str, ...]  # the folder's parts below base, as the run or the system names them; none when it is base

    def listed_parts(self) -> tuple[str, ...]:
        """parts under the names their folders list them by, which a walk of the tree meets; a part no folder lists keeps
        the name it has here. OS errors propagate."""
        at = self.base
        for part in self.parts:
            at /= _listed_name(at, part)
        return at.relative_to(self.base).parts


def _listed_name(folder: Path, name: str) -> str:
    """The name under which folder lists what name opens in it, or name itself when it lists no such entry."""
    wanted = _standing_at(folder / name)
    if wanted is None:
        return name
    names = os.listdir(folder)
    return name if name in names else next((n for n in names if _standing_at(folder / n) == wanted), name)


MOUNT_TABLE = Path("/proc/self/mountinfo")  # Linux only; no other system Limn runs on mounts a folder a second time


def _mounted_below(base: Path) -> list[Path]:
    """The places below base where something is mounted, as Linux lists them; none where there is no such list."""
    try:
        rows = MOUNT_TABLE.read_bytes().splitlines()
    except OSError:
        return []
    # The fifth field is the mount point; a space, a tab, a line end and a backslash in it are octal escapes.
    points = (re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m[1], 8)]), row.split(b" ")[4]) for row in rows)
    return [at for at in map(Path, map(os.fsdecode, points)) if at != base and at.is_relative_to(base)]


def state_in_tree(base: Path, held: Path) -> tuple[StateInTree, ...]:
    """Every place in the tree with root `base` where the state folder `held` (both with symlinks resolved) stands: below
    base, or base itself; none when it stands elsewhere, above base too - then it takes nothing away from the tree. The
    root, and then each folder mounted below it, is looked for on the way up from held by what stands there, so a state
    folder reached through another spelling of the root, or mounted into the tree, from outside or from the tree itself,
    is found at each place. held need not exist. Reads metadata and the system's list of mounts; OS errors propagate. A
    caller that asks about paths takes in_state_folder, which reads no such list."""
    found = [held.relative_to(base).parts] if held.is_relative_to(base) else []
    ways = [(_standing_at(above), above) for above in (held, *held.parents)]
    for root in _mounted_below(base) if found else (base, *_mounted_below(base)):
        stands = _standing_at(root)
        above = next((at for standing, at in ways if standing is not None and standing == stands), None)
        if above is not None:
            found.append((root / held.relative_to(above)).relative_to(base).parts)
    return tuple(StateInTree(base, parts) for parts in dict.fromkeys(found))


def state_in_source(src: Path, state: Path) -> tuple[tuple[str, ...], ...]:
    """The parts of the state folder below the folder src, both with symlinks resolved, at each place where it stands
    strictly inside src (state_in_tree), named as src's folders list them - the names a walk or a copy of src meets,
    however the option spelled them; none when it lies elsewhere or a path cannot be resolved (then it is not in src's
    walk). When the system does not say what stands there, the spelling decides."""
    try:
        base, held = src.resolve(), state.resolve()
    except (OSError, RuntimeError):
        return ()
    try:
        places = [inside.listed_parts() for inside in state_in_tree(base, held)]
    except OSError:
        places = [held.relative_to(base).parts] if held.is_relative_to(base) else []
    return tuple(parts for parts in dict.fromkeys(places) if parts)


@dataclass(frozen=True)
class StateNames:
    """The names a commit of the manuscript may hold the state folder under, for a reader of git, where no disk tells
    which folder a name opens. Whether an accent or a syllable is composed never counts: each system writes its own way,
    and git changes it on macOS."""

    names: tuple[str, ...] = ()  # POSIX, relative to the folder they were asked for; none: it is not in there
    any_case: bool = False  # the disk opens the folder in any letter case, so a commit may have it in another

    def hold(self, name: str) -> bool:
        """Is the POSIX path name - relative to the same folder - one of the names or below one? Pure."""
        return self.folder_of(name) is not None

    def folder_of(self, name: str) -> str | None:
        """The part of the POSIX path name that is the state folder, as name spells it; None when name is not in the
        folder. Pure."""
        parts = name.split("/")
        for held in self.names:
            lead = "/".join(parts[: held.count("/") + 1])
            if self._compared(lead) == self._compared(held):
                return lead
        return None

    def _compared(self, name: str) -> str:
        """name in the form two names are compared in."""
        return unicodedata.normalize("NFC", unicodedata.normalize("NFD", name).casefold() if self.any_case else name)


NO_STATE_NAMES = StateNames()


def state_names(base: Path, state: Path) -> StateNames:
    """The names, relative to base (symlinks resolved), a commit of the tree may hold the state folder `state` under: as
    its folders list it, as the run or the system names it (state_in_tree), and as state is spelled, in any letter case
    unless the disk tells two folders apart by it. None for a folder outside base, and none for base itself, which holds
    no document (limn.runtime.startup.state_placement)."""
    found = [state.relative_to(base).parts] if state.is_relative_to(base) else []
    with contextlib.suppress(OSError, RuntimeError):  # no telling what stands there: the spelling is what there is
        for inside in state_in_tree(base, state.resolve()):
            found += [inside.parts, inside.listed_parts()]
    names = tuple(dict.fromkeys("/".join(parts) for parts in found if parts))
    return StateNames(names, any(_opens_in_any_case(base, name) for name in names))


def _opens_in_any_case(base: Path, name: str) -> bool:
    """Whether the folder at name below base also opens with the letter case of the name turned round: of its ASCII
    letters, which every disk pairs alike, or of the others when it has none. True as well when the system does not tell
    or nothing stands there: a name too many is left out rather than one too few."""
    turned = re.sub("[A-Za-z]+", lambda letters: letters[0].swapcase(), name)
    try:
        stands = _standing_at(base / name)
        return stands is None or _standing_at(base / (turned if turned != name else name.swapcase())) == stands
    except OSError:
        return True


def in_state_folder(base: Path, held: Path) -> Callable[[Path], bool]:
    """Whether a path below base is in the state folder `held` (both resolved), as a question a module without file
    access can be handed: never, when the folder stands outside the tree (LeftOut). OS errors propagate from this call;
    the question itself answers yes when the system does not tell."""
    return LeftOut(base, held, _standing_at(held)).holds


# Characters HFS+ leaves out when it compares names, so that a name starting with them can open a dot-named entry: the
# zero-width joiners and marks, the direction marks, the deprecated format marks and the byte order mark.
_UNSEEN_IN_NAMES = "".join(map(chr, (*range(0x200C, 0x2010), *range(0x202A, 0x202F), *range(0x206A, 0x2070), 0xFEFF)))


def dot_named(part: str) -> bool:
    """Whether one part of a path names a dot-named entry on any disk: it starts with '.', after characters a disk may
    leave out. Pure."""
    return part.lstrip(_UNSEEN_IN_NAMES).startswith(".")


@dataclass(frozen=True, init=False)
class TreeBounds:
    """The limits of one manuscript tree with their symlinks resolved once; only tree_bounds creates instances.

    Judging a path against the tree (part_within, file_within) resolves the root and the state folder, and both
    answers are the same for every path judged in one pass over many pins. A caller that judges many paths takes
    the bounds once and passes them on, so each further judgment resolves only the path itself. The bounds describe
    the tree at the moment they were taken: a caller keeps them for one computation (one listing, one rendering,
    one re-sync) and never across requests, or a root or state folder replaced by a link would go unseen. They are
    no permission to read: a file is still read through ManuscriptFile, which walks to it with no-follow
    descriptors and judges it against the tree again at that moment.
    """

    root: Path  # the root as the run names it; a judged file is shown as root / <its part>
    base: Path  # root with symlinks resolved
    held: Path  # the state folder with symlinks resolved
    left_out: LeftOut  # what that folder takes from this tree

    def __init__(self) -> None:
        """Reject direct construction; use tree_bounds, which resolves both folders itself."""
        raise TypeError("use tree_bounds to obtain a tree's bounds")


_held_roots: set[Path] = set()  # manuscript folders that are to stay where they are (hold_root)


def hold_root(root: Path) -> None:
    """Settle for the life of this process that the manuscript folder root, named without links, is there and nowhere
    else: once a link leads it elsewhere no file belongs to its tree (tree_bounds). A home's server calls it for its
    paper, before anything is read: whoever can push to the paper's repository can put a link there, and this account
    can read the other papers."""
    _held_roots.add(root)


def _held(folder: Path) -> bool:
    """Whether folder is, or is named below, a manuscript folder that is to stay where it is (hold_root)."""
    return any(folder.is_relative_to(root) for root in _held_roots)


def _place_held(folder: Path) -> Path:
    """Where folder, in a manuscript that is to stay where it is, is now, the links on the way followed. OSError when that
    is out of the manuscript or in what git keeps of it; a folder of it may have moved within it and left a link."""
    try:
        real = folder.resolve()
    except RuntimeError as error:  # a circle of links, before Python 3.13
        raise OSError(errno.ELOOP, os.strerror(errno.ELOOP), str(folder)) from error
    below = [real.relative_to(root).parts for root in _held_roots if real.is_relative_to(root)]
    if not below or any(".git" in map(str.casefold, parts) for parts in below):
        raise OSError(errno.ENOTDIR, "a link leads out of the manuscript", str(folder))
    return real


def led_elsewhere(folder: Path) -> bool:
    """Whether a link leads folder, in a manuscript that is to stay where it is (hold_root), out of it now. A program that
    was given such a folder by name asks this after it ran: what it read may be another paper's."""
    if _held(folder):
        try:
            _place_held(folder)
        except OSError:
            return True
    return False


def tree_bounds(root: Path, state: Path) -> TreeBounds | None:
    """The bounds of the manuscript tree `root` whose state folder is `state`, both resolved now, or None when
    either cannot be resolved or root is not where it was settled to be (hold_root) - then no path belongs to the tree
    (tree_part answers None for every path). Reads file metadata only."""
    try:
        base, held = root.resolve(), state.resolve()
        if root in _held_roots and base != root:
            return None
        left_out = LeftOut(base, held, _standing_at(held))
    except (ValueError, OSError, RuntimeError):
        return None
    bounds = object.__new__(TreeBounds)
    object.__setattr__(bounds, "root", root)
    object.__setattr__(bounds, "base", base)
    object.__setattr__(bounds, "held", held)
    object.__setattr__(bounds, "left_out", left_out)
    return bounds


def listed_path(base: Path, rel: Path) -> Path:
    """rel, a path below the folder base, with each part spelled as its folder lists it: a name typed composed (NFC)
    names the file a disk holds taken apart (NFD), and the other way round. A part its folder lists just so is kept, so
    two files that differ only in spelling stay two; one that means neither of them (name_among), that nothing there
    has, or whose folder cannot be listed stays as it is. An ASCII name has one spelling and its folder is not listed.
    Reads folder listings only, and follows no link rel does not name."""
    if str(rel).isascii():
        return rel
    at = base
    for part in rel.parts:
        if not part.isascii():
            with contextlib.suppress(OSError):
                part = name_among(part, os.listdir(at)) or part
        at /= part
    return at.relative_to(base)


def _part_below(real: Path, base: Path) -> Path:
    """real relative to the folder base, both resolved; base's own name may be spelled another way in real, when the
    disk holds one folder of that name (listed_path). ValueError when real is not below base."""
    if real.is_relative_to(base) or str(base).isascii():
        return real.relative_to(base)
    top = Path(base.anchor)
    return listed_path(top, real.relative_to(top)).relative_to(listed_path(top, base.relative_to(top)))


def resolve_below(p: Path, base: Path) -> Path:
    """p with its symlinks resolved, below the resolved folder base, under the names the folders of base list
    (listed_path): the one name of the file however p spelled it. p need not exist. ValueError when p leads outside
    base; other errors of resolving propagate."""
    real = p.resolve()
    named = base / listed_path(base, _part_below(real, base))
    # A name found in another spelling may be a link, which resolving p by the name it was asked by did not meet.
    return named if named == real else base / _part_below(named.resolve(), base)


def part_within(p: Path, bounds: TreeBounds) -> Path | None:
    """p relative to the tree of bounds, p's symlinks resolved now, when p belongs to that tree; else None. Its parts
    are spelled as the tree's folders list them (resolve_below).

    This is tree_part's rule with the root and the state folder already resolved (bounds): outside the root, under
    a dot-named part below it, or in the state folder is None, and so is a path that cannot be resolved. Reads file
    metadata only; p need not exist."""
    try:
        real = resolve_below(p, bounds.base)
        rel = real.relative_to(bounds.base)
    except (ValueError, OSError, RuntimeError):
        return None
    if any(map(dot_named, rel.parts)) or bounds.left_out.holds(real):
        return None
    return rel


def tree_part(p: Path, root: Path, state: Path) -> Path | None:
    """p relative to the manuscript tree `root`, both with symlinks resolved, when p belongs to the tree; else None.

    The tree is what lies under root minus every dot-named part below it and minus the instance's state folder
    `state`. .git, .env, .ssh, .latexmkrc and the like hold repository or machine secrets, and a state folder that
    --state-dir puts inside the manuscript holds people.json, tokens.json (hashes), audit.jsonl and events.jsonl -
    never manuscript text, and a route that reads a named file (snippets, overlaps, a pin's first line in pins.md)
    must not quote them. Only parts below root are judged, after resolving, so a normal name that is a link into .git
    or the state folder is refused, a root that itself lies under ~/.local is fine, and a state folder above or beside
    root takes nothing away (a state folder that is root itself takes everything). Both parts hold however p spells the
    name on a disk that opens one entry under several (LeftOut, dot_named). None too when a path cannot be
    resolved. Reads file metadata only; p need not exist.

    The root and the state folder are resolved on every call. A caller that judges many paths against one tree in
    one computation takes tree_bounds once and asks part_within, the same rule."""
    bounds = tree_bounds(root, state)
    return None if bounds is None else part_within(p, bounds)


def executable_in_tree(rel: Path, root: Path, state: Path) -> Path | None:
    """The real path of the executable regular file that rel - a path relative to the manuscript tree `root` - names,
    or None: when rel is absolute, when, symlinks resolved, it leaves the tree (tree_part: outside root, under a
    dot-named part or in the state folder `state`), or when what it names is not a regular file this process may run
    (missing, a folder, no execute permission). Reads file metadata only; the answer holds only until the file
    changes, so a caller that runs it checks again right before it does."""
    if rel.is_absolute():
        return None
    try:
        real_root = root.resolve()
    except (OSError, RuntimeError):
        return None
    part = tree_part(real_root / rel, real_root, state)
    if part is None or not part.parts:
        return None
    real = real_root / part
    try:
        st = os.stat(real)
    except OSError:
        return None
    return real if stat.S_ISREG(st.st_mode) and os.access(real, os.X_OK) else None


def file_in_tree(p: object, root: Path, state: Path) -> ManuscriptFile | TreePathRefusal:
    """The real file inside the tree `root` that p names (absolute, or relative to root) as root / <relative path>, or
    why not. Anything outside the tree (tree_part: outside root, under a dot-named part or in the state folder `state`)
    is refused - its first line would otherwise leak into pins.md. Resolving symlinks and checking the file read file
    metadata only, never contents. The root and the state folder are resolved on every call; file_within is the same
    judgment for a caller that holds the tree's bounds."""
    return file_within(p, tree_bounds(root, state))


def file_within(p: object, bounds: TreeBounds | None) -> ManuscriptFile | TreePathRefusal:
    """file_in_tree against bounds already taken (tree_bounds): the real file inside that tree that p names (absolute,
    or relative to the root) as root / <relative path>, or why not. None for bounds - a tree whose root or state
    folder could not be resolved - refuses every usable path as OutsideTree. p's own symlinks are resolved now, on
    every call; only the two folders of bounds are as they were when the bounds were taken. Reads file metadata
    only, never contents."""
    if not isinstance(p, str) or not p or "\x00" in p or len(p) > PATH_MAX_CHARS or not is_utf8(p):
        return BadPath()
    if bounds is None:
        return OutsideTree()
    q = Path(p)
    if not q.is_absolute():
        q = bounds.root / q
    rel = part_within(q, bounds)
    if rel is None:
        return OutsideTree()
    out = bounds.root / rel
    try:
        resolved = out.resolve()
        if part_within(resolved, bounds) is None:
            return OutsideTree()
        if not resolved.is_file():
            return NotAFile()
    except (OSError, RuntimeError, ValueError):
        return OutsideTree()
    checked = object.__new__(ManuscriptFile)
    object.__setattr__(checked, "path", out)
    object.__setattr__(checked, "_resolved", resolved)
    object.__setattr__(checked, "root", bounds.base)
    object.__setattr__(checked, "state", bounds.held)
    return checked


@contextlib.contextmanager
def _folder_of(resolved: Path) -> Generator[int, None, None]:
    """Yield a no-follow descriptor of the folder holding the absolute path `resolved`, walked from the filesystem root
    one no-follow descriptor at a time (a symlink or a non-folder on the way fails the walk), and close every opened
    descriptor on exit. The file itself is not opened. OS errors propagate."""
    directory = None
    try:
        directory = os.open(resolved.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        for component in resolved.parts[1:-1]:
            child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        yield directory
    finally:
        if directory is not None:
            os.close(directory)


@contextlib.contextmanager
def _leaf_of(directory: int, name: str) -> Generator[int, None, None]:
    """Yield a descriptor of the regular file `name` in the folder descriptor `directory`, opened no-follow and
    nonblocking (a FIFO put in its place cannot stall the reader), and close it on exit. A link or a file that is not
    regular is an OSError."""
    leaf = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    try:
        if not stat.S_ISREG(os.fstat(leaf).st_mode):
            raise OSError("not a regular file")
        yield leaf
    finally:
        os.close(leaf)


def _read_bounded(descriptor: int, resolved: Path, limit: int) -> BoundedBytes | OverLimit:
    """The bytes of the open regular file `descriptor` (at `resolved`) when it holds at most `limit` of them: its size
    is looked at first, then at most limit + 1 bytes are read, so a file that grows while it is read is OverLimit too.
    One fstat, made before the first byte is read, stamps both answers. OS errors propagate."""
    found = os.fstat(descriptor)
    signature = FileSignature.of(found)
    if found.st_size > limit:
        return OverLimit(signature)
    chunks: list[bytes] = []
    held = 0
    while held <= limit:
        chunk = os.read(descriptor, limit + 1 - held)
        if not chunk:
            break
        chunks.append(chunk)
        held += len(chunk)
    if held > limit:
        return OverLimit(signature)
    return BoundedBytes(b"".join(chunks), signature, found.st_mtime, FileIdentity.of(resolved, found))


def read_file_bounded(path: Path, limit: int) -> BoundedBytes | OverLimit | ReadRefused | FileAbsent:
    """The bytes of the regular file at the absolute path `path` when it holds at most `limit` of them, read as
    ManuscriptFile.read_bounded reads a manuscript file: one no-follow walk from the filesystem root, the file opened
    no-follow and nonblocking, its size looked at before a byte is read and at most limit + 1 bytes read. It is for a
    file Limn reads by a fixed name outside the manuscript tree - the repository's document claims (ADR-0058) - so no
    part of the path may be a symlink: the caller joins a fixed name to a resolved folder.

    FileAbsent when the file or a folder on the way to it does not exist; ReadRefused when the walk, the open or a read
    fails otherwise (a link, a file that is not regular, no permission). A relative path or a negative limit is the
    caller's defect (ValueError)."""
    if limit < 0:
        raise ValueError("a bounded read needs a non-negative byte limit")
    if not path.is_absolute():
        raise ValueError("a bounded read outside the manuscript needs an absolute path")
    try:
        with _folder_of(path) as directory, _leaf_of(directory, path.name) as descriptor:
            return _read_bounded(descriptor, path, limit)
    except FileNotFoundError:
        return FileAbsent()
    except (OSError, ValueError):
        return ReadRefused()


_TEX_SUFFIXES = (".tex", ".ltx", ".sty", ".cls", ".bib", ".bbl")


def text_lines(path: Path, raw: bytes) -> list[str] | None:
    """The lines of the text file at path, by its bytes in some version; None for bytes that are no text. A TeX file may
    be in an encoding of before UTF-8 (limn.platform.text.manuscript_text); any other text is UTF-8. Reads nothing."""
    if path.suffix.lower() in _TEX_SUFFIXES:
        text = manuscript_text(raw)
        return None if text is None else split_lines(text)
    try:
        return split_lines(raw.decode("utf-8"))
    except UnicodeDecodeError:
        return None


class ManuscriptReadError(OSError):
    """A checked manuscript could not be read; callers must not persist inferred anchors."""


@dataclass(frozen=True, init=False)
class ManuscriptFile:
    """A checked manuscript read capability; only file_in_tree creates instances.

    The resolved path is a display value, not permission to open it. Each snapshot
    walks from the filesystem root with no-follow descriptors, rejecting replaced
    symlinks and non-regular files before reading. No descriptor survives the call.
    """

    path: Path
    _resolved: Path
    root: Path
    state: Path

    def __init__(self) -> None:
        """Reject direct construction; use file_in_tree to establish manuscript scope."""
        raise TypeError("use file_in_tree to obtain a manuscript file")

    def __str__(self) -> str:
        """Return the checked file name for persisted/API projections, never for opening."""
        return str(self.path)

    @contextlib.contextmanager
    def _folder(self) -> Generator[int, None, None]:
        """Yield a no-follow descriptor of the folder that holds the file, walked from the filesystem root one no-follow
        descriptor at a time, and close every opened descriptor on exit. The file itself is not opened.

        Policy and OS errors propagate to the read/stat methods, which fail closed.
        """
        if tree_part(self._resolved, self.root, self.state) is None:
            raise OSError("manuscript path is no longer within scope")
        with _folder_of(self._resolved) as directory:
            yield directory

    @contextlib.contextmanager
    def _descriptor(self) -> Generator[int, None, None]:
        """Yield a regular no-follow descriptor and close every opened descriptor on exit.

        The leaf is nonblocking so replacement with a FIFO cannot stall a request.
        Policy and OS errors propagate to the read/stat methods, which fail closed.
        """
        with self._folder() as directory, _leaf_of(directory, self._resolved.name) as leaf:
            yield leaf

    def snapshot(self) -> tuple[list[str], float]:
        """Read lines and mtime, or ([], 0) for legacy display-only callers on refusal.

        Callers that may persist derived anchors must use snapshot_checked instead.
        """
        try:
            return self.snapshot_checked()
        except ManuscriptReadError:
            return [], 0.0

    def snapshot_checked(self) -> tuple[list[str], float]:
        """Read lines and mtime from one descriptor; raise ManuscriptReadError instead of fabricating empty text.

        In a HWP or Word document a paragraph takes the part of a line (limn.platform.paragraphs). A TeX file may be in
        an encoding of before UTF-8 (limn.platform.text.manuscript_text); any other text is UTF-8."""
        if holds_paragraphs(self.path):
            return self._paragraphs_checked()
        try:
            with self._descriptor() as descriptor:
                metadata = os.fstat(descriptor)
                with os.fdopen(descriptor, "rb", closefd=False) as stream:
                    lines = text_lines(self.path, stream.read())
        except (OSError, ValueError) as error:
            raise ManuscriptReadError("cannot read manuscript: %s" % self.path.name) from error
        if lines is None:
            raise ManuscriptReadError("cannot read manuscript: %s is no text" % self.path.name)
        return lines, metadata.st_mtime

    def _paragraphs_checked(self) -> tuple[list[str], float]:
        """snapshot_checked for a document file. A version whose times have settled is read once and then remembered."""
        try:
            with self._descriptor() as descriptor:
                found = os.fstat(descriptor)
                identity = FileIdentity.of(self._resolved, found)
                settled = time.time_ns() - found.st_ctime_ns > SETTLED_NS
                lines = kept_lines(identity) if settled else None
                if lines is None:
                    match _read_bounded(descriptor, self._resolved, FILE_LIMIT):
                        case OverLimit():
                            raise Unreadable("it is larger than %d MiB" % (FILE_LIMIT >> 20))
                        case BoundedBytes(data=data):
                            lines = paragraph_lines(self.path, data)
                    if settled:
                        keep_lines(identity, lines)
                return lines, found.st_mtime
        except Unreadable as error:
            raise ManuscriptReadError("cannot read manuscript: %s (%s)" % (self.path.name, error)) from error
        except (OSError, ValueError) as error:
            raise ManuscriptReadError("cannot read manuscript: %s" % self.path.name) from error

    def metadata(self) -> os.stat_result | None:
        """Stat the checked regular descriptor; never follow a replacement link for metadata."""
        try:
            with self._descriptor() as descriptor:
                return os.fstat(descriptor)
        except (OSError, ValueError):
            return None

    def identity(self) -> FileIdentity | None:
        """The file's identity now (FileIdentity), from a no-follow stat of its name in its folder (_folder's walk):
        the file itself is never opened, so asking costs no read and a FIFO put in its place cannot stall the asker.
        None when the walk or the stat fails or the name is no longer a regular file (a link, a folder, a FIFO), as
        the reads refuse them."""
        try:
            with self._folder() as directory:
                found = os.stat(self._resolved.name, dir_fd=directory, follow_symlinks=False)
        except (OSError, ValueError):
            return None
        if not stat.S_ISREG(found.st_mode):
            return None
        return FileIdentity.of(self._resolved, found)

    def read_bounded(self, limit: int) -> BoundedBytes | OverLimit | ReadRefused:
        """The file's bytes when it holds at most `limit` of them, read from one checked no-follow descriptor.

        The descriptor's size is looked at first: a file larger than limit is OverLimit without a byte read. Otherwise
        at most limit + 1 bytes are read, so a file that grows while it is read is OverLimit too and never costs more
        than that. Both answers carry the signature of the descriptor they came from, and the bytes that descriptor's
        st_mtime and identity too: one fstat, made before the first byte is read, stamps what was read, so no
        replacement of the file between a stamp and a read can pair one version's bytes with another's stamp. ReadRefused when the walk, the
        open or a read fails (the file was removed or replaced by a link, is not a regular file, cannot be read).
        A limit below zero is the caller's defect (ValueError)."""
        if limit < 0:
            raise ValueError("a bounded read needs a non-negative byte limit")
        try:
            with self._descriptor() as descriptor:
                return _read_bounded(descriptor, self._resolved, limit)
        except (OSError, ValueError):
            return ReadRefused()


@dataclass(frozen=True)
class FileSignature:
    """What tells one version of a checked file from another: its mtime in nanoseconds, its size and its inode, as the
    descriptor it was read from reported them. A file written again by atomic replacement gets a new inode, so two
    writes in one timestamp tick with the same size still differ."""

    mtime_ns: int
    size: int
    inode: int

    @classmethod
    def of(cls, found: os.stat_result) -> FileSignature:
        """The signature a stat result reports."""
        return cls(found.st_mtime_ns, found.st_size, found.st_ino)


@dataclass(frozen=True)
class FileIdentity:
    """One version of one checked file as a stat tells it, for a cache of what was read from it: the file's resolved
    path and its st_dev, st_ino, st_size, st_mtime_ns and st_ctime_ns. A write changes the size or the mtime and always
    the ctime, which no caller can set back (os.utime moves it on too); an atomic replacement changes the inode. Two
    versions written within one tick of a file system's coarse clock can still share all five, so a cache keeps an
    identity only once its ctime has settled (limn.documents.assets.AssetTags)."""

    path: str
    dev: int
    inode: int
    size: int
    mtime_ns: int
    ctime_ns: int

    @classmethod
    def of(cls, path: Path, found: os.stat_result) -> FileIdentity:
        """The identity of the file at resolved path `path` that the stat result `found` reports."""
        return cls(str(path), found.st_dev, found.st_ino, found.st_size, found.st_mtime_ns, found.st_ctime_ns)


@dataclass(frozen=True)
class BoundedBytes:
    """A bounded read's bytes - at most the limit asked for - with the signature of the descriptor they came from,
    that descriptor's st_mtime (the float os.fstat reports, the form GET /api/meta gives a file's stamp in) and its
    identity. All three come from the one fstat made on that descriptor before its first byte was read."""

    data: bytes
    signature: FileSignature
    mtime: float
    identity: FileIdentity


@dataclass(frozen=True)
class OverLimit:
    """The file holds more bytes than the limit asked for: its size said so, or it grew past it while being read."""

    signature: FileSignature


@dataclass(frozen=True)
class ReadRefused:
    """A bounded read got no bytes: the file was removed, replaced by a link, is not a regular file or cannot be read."""


@dataclass(frozen=True)
class FileAbsent:
    """read_file_bounded found no file: the file, or a folder on the way to it, does not exist."""


def tex_lines(file: ManuscriptFile) -> list[str]:
    """Read checked manuscript lines; raw paths, and anything that only looks like a ManuscriptFile, cannot reach this
    content sink."""
    if type(file) is not ManuscriptFile:
        raise TypeError("manuscript reads require file_in_tree capability")
    return file.snapshot()[0]


VENDOR_FILE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*(\.[A-Za-z0-9_-]+)+")


def vendor_file(base: Path, name: str, suffixes: Collection[str]) -> Path | None:
    """The file of the bundled-library directory `base` that GET /vendor/<library>/<name> serves, or None.

    Accepts only a single name component - letters, digits, '_' and '-' in dot-separated parts, ending in one of
    `suffixes` (each like ".mjs", compared case-sensitively) - and never points outside the directory: the pattern
    already filters out '/', '..', '%' and a leading dot, and resolve() adds a second check against escaping via
    symlinks and the like. The resolved file must lie directly in the directory and keep an admitted suffix, so a link
    to the folder's README is not served as a stylesheet. A missing directory or file is None."""
    if not VENDOR_FILE_RE.fullmatch(name) or ".." in name:
        return None
    if Path(name).suffix not in suffixes:
        return None
    try:
        base = base.resolve()
        f = (base / name).resolve()
    except (OSError, RuntimeError):
        return None
    if f.parent != base or f.suffix not in suffixes or not f.is_file():
        return None
    return f


def replace_files(replacements: Mapping[Path, str | bytes]) -> None:
    """Stage a small file set before replacing; on failure restore the originals.

    Callers hold their resource lock. Hard links retain originals until the whole pass succeeds, or copies with their
    mode and times where the file system gives no hard link. This is rollback for I/O failures, not a multi-file crash
    transaction; after a crash the next pass converges. Each replacement outlives a loss of power before the next one is
    made (settle_folder), so a crash of the machine too finds the first ones of the set and never a later one alone. A
    kill may leave the working folder (.maintenance-*) behind; nothing reads one, and the next start removes it
    (unfinished_writes).
    """
    require_writer()
    if not replacements:
        return
    first = next(iter(replacements))
    with tempfile.TemporaryDirectory(prefix=WORKING_FOLDER, dir=first.parent) as folder:
        temporary = Path(folder)
        backups: dict[Path, Path | None] = {}
        staged: dict[Path, Path] = {}
        for index, (path, text) in enumerate(replacements.items()):
            backup = temporary / (str(index) + ".old")
            if path.exists():
                try:
                    os.link(path, backup)
                except OSError:  # exFAT, many network and FUSE mounts, a file another account owns
                    shutil.copy2(path, backup)
                backups[path] = backup
            else:
                backups[path] = None
            staged[path] = temporary / str(index)
            if isinstance(text, bytes):
                with staged[path].open("wb") as output:
                    output.write(text)
                    output.flush()
                    os.fsync(output.fileno())
            else:
                atomic_write(staged[path], text, settled=False)
        committed: list[Path] = []
        try:
            for path, source in staged.items():
                os.replace(source, path)
                committed.append(path)
                settle_folder(path.parent)
        except BaseException:
            for path in reversed(committed):
                original = backups[path]
                if original is None:
                    path.unlink()
                else:
                    os.replace(original, path)
            raise


def _open_root(root: Path) -> int:
    """A descriptor of the folder root, which the caller closes. In a manuscript that is to stay where it is (hold_root) it
    is the folder in that manuscript that root leads to (_place_held), and no link that came a moment ago is followed on
    the way there; any other root is opened as its path says."""
    if not _held(root):
        return os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    with _folder_of(_place_held(root) / "it") as folder:
        return os.dup(folder)


@contextlib.contextmanager
def folder_below(root: Path, folder: Path) -> Generator[int, None, None]:
    """Yield a descriptor of `folder`, which is root or a folder below it by name, and close every opened one on exit.

    Each folder below root is opened by name from the descriptor of the one above with O_NOFOLLOW, so a link put in the
    place of one of them fails the walk however late it came; root itself is opened by _open_root. OSError for a folder
    that is not named below root, and for whatever the system refuses."""
    if ".." in folder.parts or not folder.is_relative_to(root):
        raise OSError(errno.EINVAL, "not a folder below the root", str(folder))
    opened = [_open_root(root)]
    try:
        for part in folder.relative_to(root).parts:
            opened.append(os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=opened[-1]))
        yield opened[-1]
    finally:
        for descriptor in reversed(opened):
            os.close(descriptor)


@contextlib.contextmanager
def opened_below(root: Path, path: Path) -> Generator[int, None, None]:
    """Yield a descriptor of the regular file at `path`, named below root, following no link below root (folder_below,
    _leaf_of), and close it on exit. OSError for anything else there and for what the system refuses."""
    with folder_below(root, path.parent) as directory, _leaf_of(directory, path.name) as leaf:
        yield leaf


def stat_below(root: Path, path: Path) -> os.stat_result:
    """What the system says of the regular file at `path`, named below root, following no link below root. The file is
    not opened. OSError for anything else there and for what the system refuses."""
    with folder_below(root, path.parent) as directory:
        found = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
    if not stat.S_ISREG(found.st_mode):
        raise OSError(errno.EINVAL, "not a regular file", str(path))
    return found


def read_below(root: Path, rel: str, limit: int) -> bytes | None:
    """The bytes of the plain file at rel ('a/b.tex', POSIX) below the folder root, when it holds at most limit of them.

    No symlink below root is followed (opened_below), and the file is checked on its own descriptor: it must be a
    regular file. None for an empty or absolute path, a part that is empty, '.', '..' or dot-named (the manuscript
    tree's rule for dot names), a missing file, a link, a folder, a device, a file over limit (never read) and any
    read error."""
    parts = rel.split("/")
    if not rel or any(not part or part.startswith(".") or "\x00" in part for part in parts):
        return None
    try:
        with opened_below(root, root / rel) as leaf:
            if os.fstat(leaf).st_size > limit:
                return None
            with os.fdopen(leaf, "rb", closefd=False) as stream:
                data = stream.read(limit + 1)
    except OSError:
        return None
    return None if len(data) > limit else data
