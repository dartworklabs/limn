"""Input names recorded by TeX, shared by build snapshots and forward lookups."""

import gzip
import os
import re
import stat
import zlib
from pathlib import Path

from limn.platform.text import SyncTeXInputName

# The bytes of a SyncTeX file, decompressed, that are scanned for its inputs; a longer one names none. A manuscript of
# a few hundred pages writes tens of MB, scanned in a fraction of a second.
SYNCTEX_MAX_BYTES = 256 * 1024 * 1024
# The bytes of a line still unfinished at the end of a block that the scan carries into the next block. SyncTeX's lines
# are short; with more than this the file is not SyncTeX's, and the scan stops and names nothing.
SYNCTEX_LINE_MAX_BYTES = 1024 * 1024
_SYNCTEX_INPUT = re.compile(rb"^Input:\d+:(.+)$", re.MULTILINE)


def synctex_inputs(path: Path) -> tuple[SyncTeXInputName, ...] | None:
    """The files the SyncTeX file at path (gzip) lists as its inputs - every "Input:<tag>:<name>" line, which TeX
    writes for each file it reads as input whatever the suffix - as the names stand there, each once, in the order
    listed. These are all the files a SyncTeX answer of that build can name.

    None when the path is not a plain file (a link is not followed), is not gzip, cannot be read, leaves more than
    SYNCTEX_LINE_MAX_BYTES of an unfinished line at the end of a block (the file is read in 1 MiB blocks), or
    decompresses to more than SYNCTEX_MAX_BYTES: the caller then knows of no input."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    names: dict[bytes, None] = {}
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            return None
        with os.fdopen(descriptor, "rb", closefd=False) as packed, gzip.GzipFile(fileobj=packed) as stream:
            seen = 0
            rest = b""
            while chunk := stream.read(1024 * 1024):
                seen += len(chunk)
                data = rest + chunk
                cut = data.rfind(b"\n") + 1
                rest = data[cut:]
                if seen > SYNCTEX_MAX_BYTES or len(rest) > SYNCTEX_LINE_MAX_BYTES:
                    return None
                for found in _SYNCTEX_INPUT.finditer(data[:cut]):
                    names.setdefault(found.group(1), None)
            for found in _SYNCTEX_INPUT.finditer(rest):
                names.setdefault(found.group(1), None)
    except (OSError, EOFError, zlib.error):
        return None
    finally:
        os.close(descriptor)
    return tuple(SyncTeXInputName(os.fsdecode(name)) for name in names)
