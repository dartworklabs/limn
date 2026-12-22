"""Read an instance's token file under the rules instances.sh applies (token_of): a token is used only from a regular
file of this account that nobody else can read."""

import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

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


def read_private_token(path: Path) -> NoTokenFile | StoredToken | RefusedTokenFile:
    """The token in `path`. The checks are made on the opened file, so it cannot be swapped between check and read."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return NoTokenFile()
    except OSError:
        return RefusedTokenFile("%s cannot be read as a regular file" % path)
    try:
        facts = os.fstat(descriptor)
        if not stat.S_ISREG(facts.st_mode):
            return RefusedTokenFile("%s is not a regular file" % path)
        if facts.st_uid != os.getuid():
            return RefusedTokenFile("%s does not belong to this account" % path)
        if facts.st_mode & 0o077:
            return RefusedTokenFile("%s is open to group or others; fix it: chmod 600 %s" % (path, path))
        text = os.read(descriptor, 4096).decode("ascii", "replace").rstrip("\n")
    finally:
        os.close(descriptor)
    return StoredToken(text) if _TOKEN.fullmatch(text) else RefusedTokenFile("%s does not hold one token line" % path)
