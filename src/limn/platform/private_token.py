"""Read a token file under the rules instances.sh applies (token_of): a token is used only from a regular file of this
account that nobody else can read. Also remove what an ended command left of one it was writing."""

import contextlib
import os
import re
import shlex
import stat
from dataclasses import dataclass
from pathlib import Path

from limn.platform.files import unfinished_writes

_TOKEN = re.compile(r"limn_[A-Za-z0-9_-]+")


@dataclass(frozen=True)
class NoTokenFile:
    """Nothing is at the path."""


@dataclass(frozen=True)
class StoredToken:
    """The token the file holds."""

    value: str


@dataclass(frozen=True)
class RefusedTokenFile:
    """Something is at the path that must not be used, and why; never any of its content."""

    why: str


def read_private_token(path: Path, remedy: str) -> NoTokenFile | StoredToken | RefusedTokenFile:
    """The token in `path`. The checks are made on the opened file, so it cannot be swapped between check and read.
    `remedy` tells the owner how to replace a file that cannot be used; a refusal ends with it."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return NoTokenFile()
    except OSError:
        return RefusedTokenFile("%s cannot be read as a regular file; %s" % (path, remedy))
    try:
        facts = os.fstat(descriptor)
        if not stat.S_ISREG(facts.st_mode):
            return RefusedTokenFile("%s is not a regular file; %s" % (path, remedy))
        if facts.st_uid != os.getuid():
            return RefusedTokenFile("%s does not belong to this account" % path)
        if facts.st_mode & 0o077:
            return RefusedTokenFile(
                "%s is open to group or others; fix it: chmod 600 %s" % (path, shlex.quote(str(path)))
            )
        text = os.read(descriptor, 4096).decode("ascii", "replace").rstrip("\n")
    finally:
        os.close(descriptor)
    if _TOKEN.fullmatch(text):
        return StoredToken(text)
    return RefusedTokenFile("%s does not hold one token line; %s" % (path, remedy))


def forget_unfinished_tokens(path: Path) -> None:
    """Remove the temp files of path that ended commands left: each holds a token. One of a command that still runs
    stays, and so does one that cannot be removed."""
    for left in unfinished_writes(path.parent):
        name, _, rest = left.name.rpartition(".tmp")
        writer = rest.partition(".")[0]
        if name == "." + path.name and not _runs(int(writer)):
            with contextlib.suppress(OSError):
                left.unlink()


def _runs(process: int) -> bool:
    """Whether a process of this number is there, this account's or another's."""
    try:
        os.kill(process, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True
