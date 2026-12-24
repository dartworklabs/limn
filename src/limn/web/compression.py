"""gzip for an answer that may leave compressed: whether the client takes it, and the packed bytes.

Only a route's say-so (limn.web.reply.Reply.compress) sends an answer through here, and only the viewer's own text files
say so: every client reads the same bytes in them. An answer that holds people's text next to what the request itself
carried is never compressed, since its length on the wire would then tell an onlooker what the two have in common."""

import functools
import gzip
import re
from collections.abc import Iterable

# A weight as RFC 9110 §12.4.2 writes it: 0 to 1 with at most three decimals.
_WEIGHT_RE = re.compile(r"q=(0(?:\.[0-9]{0,3})?|1(?:\.0{0,3})?)", re.ASCII | re.IGNORECASE)
# zlib's own default: on the viewer's script a sixth smaller than level 1 and within a hundredth of level 9. The time
# it takes is paid once per file and run (gzip_body).
_LEVEL = 6
# The bodies whose packed form is kept: every text file of the viewer (about a dozen), and a few to spare.
_KEPT = 16


def accepts_gzip(headers: Iterable[str]) -> bool:
    """Does a request whose Accept-Encoding lines are headers take a gzip answer? Several lines read as one list, a
    coding named outweighs "*", and x-gzip is gzip's old name (RFC 9110 §8.4.1.3, §12.5.3). No header at all is a no:
    the RFC would allow any coding, but a client that never asked may not unpack one. So is a weight of zero and
    anything that is not a weight. Pure."""
    named = star = None
    for item in ",".join(headers).split(","):
        coding, *parameters = (part.strip(" \t") for part in item.split(";"))
        wanted = all((m := _WEIGHT_RE.fullmatch(p)) is not None and float(m[1]) > 0 for p in parameters)
        if coding.lower() in ("gzip", "x-gzip"):
            named = wanted
        elif coding == "*":
            star = wanted
    return bool(star if named is None else named)


@functools.lru_cache(maxsize=_KEPT)
def gzip_body(body: bytes) -> bytes:
    """body packed with gzip, without a time stamp so that equal bodies pack to equal bytes. The packed form of the last
    _KEPT bodies is kept: a file is compressed for the first client that asks and copied to every later one."""
    return gzip.compress(body, _LEVEL, mtime=0)
