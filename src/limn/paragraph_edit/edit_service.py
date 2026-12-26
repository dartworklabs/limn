"""One change to a document file on disk: nobody else's work is lost, and the file is whole at every moment."""

import contextlib
import errno
import fcntl
import hashlib
import os
import shutil
import tempfile
from collections.abc import Generator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TypeAlias

from limn.paragraph_edit.document_edit_service import edited
from limn.paragraph_edit.edit_values import (
    CannotChange,
    Edit,
    NoSuchParagraph,
    ParagraphNumber,
    ReadsOtherwise,
    Refusal,
)
from limn.platform.files import settle_folder
from limn.platform.lock_files import lock_names

NAME_BYTES = 150  # of the document's name in that of a copy; a file name holds 255
KEPT = 20  # the copies kept of one document


@dataclass(frozen=True)
class OtherNames:
    """The hard links a changed file had. They keep the old text, because a new file took its place. beside are those in
    the document's folder; elsewhere counts the rest, which only a search of the whole disk would find."""

    beside: tuple[Path, ...]
    elsewhere: int


@dataclass(frozen=True)
class Changed:
    """The file is changed. number is the paragraph changed, added or taken out; copy is the file as it was."""

    number: ParagraphNumber
    copy: Path
    others: OtherNames


@dataclass(frozen=True)
class OpenElsewhere:
    """A word processor has the file open, as the file `mark` beside it says: saving there would undo the change."""

    mark: Path


@dataclass(frozen=True)
class ChangedMeanwhile:
    """Someone wrote the file while the change was made; it is left as they wrote it."""


Outcome: TypeAlias = Changed | OpenElsewhere | ChangedMeanwhile | Refusal


def copies_folder(document: Path) -> Path:
    """Where the copies of one document are kept."""
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    name = hashlib.sha256(os.fsencode(document)).hexdigest()[:16]
    return cache / "limn" / "para-backup" / name


def change_file(path: Path, edit: Edit) -> Outcome:
    """Make the change in the file at path, through a link when it is one. Raises Unreadable for a document that
    cannot be read and OSError when a file cannot be written; the document is then as it was."""
    document = path.resolve(strict=True)
    for mark in lock_names(document.name):
        beside = document.with_name(mark)
        if os.path.isfile(beside):  # False for a name that is too long, where Path.is_file can raise
            return OpenElsewhere(beside)
    if not os.access(document, os.W_OK):
        raise PermissionError(errno.EACCES, "the file is read-only", str(document))
    folder = copies_folder(document)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with _alone(folder):
        raw = document.read_bytes()
        match edited(document.name, raw, edit):
            case (data, number):
                pass
            case (NoSuchParagraph() | ReadsOtherwise() | CannotChange()) as refused:
                return refused
        copy = _keep(folder, document.name, raw)
        with _beside(document, data) as fresh:
            if document.read_bytes() != raw:
                return ChangedMeanwhile()
            others = _other_names(document)
            os.replace(fresh, document)
            settle_folder(document.parent)
        return Changed(number, copy, others)


def _other_names(document: Path) -> OtherNames:
    """The other names of the file as it is now."""
    file = document.stat()
    if file.st_nlink == 1:
        return OtherNames((), 0)
    beside: list[Path] = []
    with contextlib.suppress(OSError):  # a folder whose names this account may not list
        for name in sorted(os.listdir(document.parent)):
            entry = document.with_name(name)
            with contextlib.suppress(OSError):  # gone meanwhile
                if name != document.name and os.path.samestat(entry.lstat(), file):
                    beside.append(entry)
    return OtherNames(tuple(beside), max(0, file.st_nlink - 1 - len(beside)))


@contextlib.contextmanager
def _alone(folder: Path) -> Generator[None]:
    """Let one command at a time change the document whose copies are in folder."""
    with (folder / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _keep(folder: Path, name: str, raw: bytes) -> Path:
    """Keep raw as the newest copy and drop the oldest ones. A copy that cannot be written whole does not stay, and one
    that is given back outlives a loss of power: the document is replaced next."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    stem, suffix = os.path.splitext(name)
    short = os.fsencode(stem)[:NAME_BYTES].decode("utf-8", "ignore")
    copy = folder / ("%s-%s%s" % (stamp, short, suffix))
    with copy.open("xb") as out:
        try:
            os.fchmod(out.fileno(), 0o600)
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            copy.unlink(missing_ok=True)
            raise
    settle_folder(folder)
    copies = sorted(kept for kept in folder.iterdir() if kept.name != "lock")
    for old in copies[:-KEPT]:
        old.unlink(missing_ok=True)
    return copy


@contextlib.contextmanager
def _beside(document: Path, data: bytes) -> Generator[Path]:
    """A file with data next to the document, open to the same people, gone afterwards unless it was moved. The one a
    killed change of this document left is removed first: the caller holds the lock of its changes (_alone)."""
    mark = ".limn-%s-" % copies_folder(document).name
    for left in document.parent.iterdir():
        if left.name.startswith(mark):
            left.unlink(missing_ok=True)
    handle, name = tempfile.mkstemp(dir=document.parent, prefix=mark, suffix=document.suffix)
    fresh = Path(name)
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
            out.flush()
            _open_to_the_same(document, fresh)
            os.fsync(out.fileno())
        yield fresh
    finally:
        fresh.unlink(missing_ok=True)


def _open_to_the_same(document: Path, fresh: Path) -> None:
    """Give fresh the document's group, permissions, access list and other attributes, as far as the system lets this
    account and Python set them, and the time of now."""
    now = document.stat()
    with contextlib.suppress(OSError):  # a group this account is not in
        os.chown(fresh, -1, now.st_gid)
    with contextlib.suppress(OSError):
        shutil.copystat(document, fresh)
    os.chmod(fresh, now.st_mode & 0o7777)
    os.utime(fresh)
