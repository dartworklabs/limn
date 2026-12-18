"""Reading the link state file pairs.json (spec §2 읽기): which of its four states it is in now. Never writes.

The pin store alone writes the file (limn.pins.store.PinStore.write_link, under the pin lock, before pins.md); a
reader neither repairs a damaged file nor creates a missing one, and says once on stderr that a file is damaged.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
from pathlib import Path

from limn.pins.pairing.link_parse import parse_links
from limn.pins.pairing.model import LinkDamaged, LinkFile, LinkMissing, LinkRead, LinkUnreadable
from limn.platform.diagnostics import diagnostics

LINKS_MAX = 1024 * 1024  # bytes of pairs.json read; the server writes a few hundred, so a larger file is not its own


def read_links(path: Path) -> LinkFile:
    """The link file at path now: LinkMissing when there is no such file; LinkUnreadable when it cannot be opened or
    read - permissions, an I/O error, a folder or a symbolic link in its place (the last component is opened without
    following a link), or more than LINKS_MAX bytes; else what parse_links reads in its bytes. A damaged file is
    reported on stderr once per content (limn.platform.diagnostics). Never writes."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    except FileNotFoundError:
        return LinkMissing()
    except OSError:
        return LinkUnreadable()
    try:
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(LINKS_MAX + 1)
    except OSError:
        return LinkUnreadable()
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)
    if len(data) > LINKS_MAX:
        return LinkUnreadable()
    file = parse_links(data)
    match file:
        case LinkDamaged():
            _warn(path, data)
        case LinkRead():
            pass
    return file


def _warn(path: Path, data: bytes) -> None:
    """Say on stderr, once per content, that the file at path holding data is not a limn-pairs/1 file."""
    digest = hashlib.sha256(data).hexdigest()
    diagnostics.emit(
        "damaged pairs.json:" + digest,
        lambda: (
            "warning: %s is not a limn-pairs/1 file; every translation pair reads as unlinked until the next "
            "switch rewrites it (the original is kept as a .bak)." % path
        ),
    )
