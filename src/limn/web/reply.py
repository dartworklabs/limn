"""A complete HTTP response and the shared JSON wire format."""

import json
import os
import re
import unicodedata
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple, final
from urllib.parse import quote


@final
class FileBody:
    """A response body that stays in its file and is read as it is sent, for a file too large to hold in memory once per
    reader (a book's PDF). Opened at once, so that a file replaced or removed afterwards is still sent whole; OSError
    when it cannot be opened. `stat` is that open file's, and len() its size then. Whoever sends or drops it closes it."""

    def __init__(self, path: Path) -> None:
        """Open the file at path."""
        self._file = path.open("rb", buffering=0)
        self.stat = os.fstat(self._file.fileno())

    def __len__(self) -> int:
        """The file's size when it was opened: the length the answer promises."""
        return self.stat.st_size

    def pieces(self, size: int) -> Iterator[bytes]:
        """The bytes in order, `size` at a time. OSError when the file was cut short since it was opened: the length has
        been promised by then, and the answer must break off rather than end early as if it were whole."""
        left = len(self)
        while left:
            piece = self._file.read(min(size, left))
            if not piece:
                raise OSError("the file being sent was cut short")
            left -= len(piece)
            yield piece

    def close(self) -> None:
        """Close the file. More than once is allowed."""
        self._file.close()


class Reply(NamedTuple):
    """Status, body, Content-Type, optional Cache-Control, optional ETag (a quoted entity tag), optional
    Content-Disposition (a complete header value, e.g. attachment_disposition) and, for one of Limn's HTML pages, its
    Content-Security-Policy (limn.web.csp.page_policy; None sends limn.web.csp.FRAME_ONLY) for one response. A path
    whose every response carries fixed policies registers them instead (limn.web.routes.PathPolicy). compress lets the
    handler pack the body for a client that takes gzip (limn.web.compression): only for text that is the same for
    everyone, and with a weak ETag if any, since one tag then names both forms. A file is sent
    in place of the body, which is empty then; it is never packed, and the handler closes it. once is for an answer that
    fits only the request it is given to: it goes out as Vary: *, which no cache and no service worker may store."""

    code: int
    body: bytes
    ctype: str
    cache: str | None = None
    etag: str | None = None
    disposition: str | None = None
    csp: str | None = None
    compress: bool = False
    file: FileBody | None = None
    once: bool = False


def etag_matches(header: str | None, etag: str) -> bool:
    """Does an If-None-Match header name etag? "*" names any; otherwise a comma-separated list of entity tags, compared
    weakly (a W/ prefix is ignored on either side), as RFC 9110 asks for If-None-Match. The handler sends a 200 whose
    ETag the request names as a 304; a route that can tell so before it reads anything asks the same question."""
    if header is None:
        return False
    if header.strip() == "*":
        return True
    want = etag.removeprefix("W/")
    return any(tag.strip().removeprefix("W/") == want for tag in header.split(","))


# The Content-Type of every JSON answer.
JSON_TYPE = "application/json; charset=utf-8"


def json_reply(obj: object, code: int = 200) -> Reply:
    """Encode a JSON response as UTF-8 while preserving non-ASCII characters."""
    return Reply(code, json.dumps(obj, ensure_ascii=False).encode(), JSON_TYPE)


# Characters no file system takes in a name (Windows' set, the strictest, plus controls), and the device names Windows
# refuses whatever the extension is.
_UNSAFE_NAME_RE = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]')
_RESERVED_NAME_RE = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?", re.IGNORECASE)
# What RFC 8187 calls attr-char, beyond letters and digits: the rest of a filename* value is percent-encoded.
_ATTR_CHAR_EXTRA = "!#$&+-.^_`|~"
FALLBACK_STEM = "document"


def safe_file_stem(label: str) -> str:
    """label as the stem of a file name any common file system accepts: a separator, a quote, a control character or
    another character Windows refuses becomes "_", runs of whitespace one space, leading dots and spaces and trailing
    dots and spaces go, a device name (CON, NUL, COM1...) gets a "_" before it. Letters of any script stay (NFC). A
    label with nothing left is FALLBACK_STEM. Pure."""
    text = unicodedata.normalize("NFC", _UNSAFE_NAME_RE.sub("_", " ".join(label.split())))
    text = text.strip(" .")
    if not text:
        return FALLBACK_STEM
    return "_" + text if _RESERVED_NAME_RE.fullmatch(text) else text


def attachment_disposition(label: str, suffix: str = ".pdf") -> str:
    """The Content-Disposition value that saves a response as `<label><suffix>`: `attachment; filename="<ASCII>"`, and
    when the name has anything but plain ASCII, `; filename*=UTF-8''<percent-encoded>` after it (RFC 6266, RFC 8187),
    so a browser that reads filename* keeps the label's own characters and one that does not still gets a usable name.
    The ASCII fallback keeps the printable ASCII of the name, turns every other character (and the quote, backslash,
    percent and semicolon that would break the quoted string) into "_", and falls back to FALLBACK_STEM when nothing
    but underscores and punctuation is left. suffix is the caller's own constant (".pdf"). Pure."""
    name = safe_file_stem(label) + suffix
    ascii_name = "".join(c if " " <= c < "\x7f" and c not in '"\\%;' else "_" for c in name)
    if not any(c.isalnum() for c in ascii_name.removesuffix(suffix)):
        ascii_name = FALLBACK_STEM + suffix
    value = 'attachment; filename="%s"' % ascii_name
    if ascii_name != name:
        value += "; filename*=UTF-8''" + quote(name, safe=_ATTR_CHAR_EXTRA)
    return value
