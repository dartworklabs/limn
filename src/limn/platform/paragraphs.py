"""One way to the paragraphs of a document file, whichever of the readable kinds it is.

Reading a long document takes seconds, and one request may ask for the same file several times, so the last few
answers are kept in memory: by the file's bytes, and by the identity a stat gave when the bytes were read.
"""

import hashlib
import threading
from collections import OrderedDict
from collections.abc import Callable, Hashable, Mapping
from pathlib import PurePath

from limn.platform.docx_text import read_docx
from limn.platform.hwp_text import read_hwp
from limn.platform.hwpx_text import read_hwpx
from limn.platform.ole import MAGIC
from limn.platform.paragraph_parts import FILE_LIMIT, Paragraph, Unreadable


def _read_any_hwp(raw: bytes) -> list[Paragraph]:
    """A HWP document by what it is, since either form is found under either name."""
    return read_hwp(raw) if raw[:8] == MAGIC else read_hwpx(raw)


READERS: Mapping[str, Callable[[bytes], list[Paragraph]]] = {
    ".hwp": _read_any_hwp,
    ".hwpx": _read_any_hwp,
    ".docx": read_docx,
}
KEPT_DOCUMENTS = 6
KEPT_CHARACTERS = 8_000_000  # over all kept documents


class _Kept:
    """The answers kept, the least recently used one dropped first."""

    def __init__(self) -> None:
        """Begin empty."""
        self._lock: threading.Lock = threading.Lock()
        self._texts: OrderedDict[Hashable, tuple[str, ...]] = OrderedDict()

    def get(self, key: Hashable) -> tuple[str, ...] | None:
        """The answer under key, or None."""
        with self._lock:
            if key not in self._texts:
                return None
            self._texts.move_to_end(key)
            return self._texts[key]

    def put(self, key: Hashable, texts: tuple[str, ...]) -> None:
        """Keep an answer, and drop old ones past the two limits."""
        with self._lock:
            self._texts[key] = texts
            self._texts.move_to_end(key)
            while len(self._texts) > 2 * KEPT_DOCUMENTS or (len(self._texts) > 1 and self._size() > KEPT_CHARACTERS):
                self._texts.popitem(last=False)

    def _size(self) -> int:
        """The characters held, one answer under two keys counted once."""
        return sum(sum(map(len, texts)) for texts in {id(t): t for t in self._texts.values()}.values())


_kept = _Kept()


def read_paragraphs(name: str | PurePath, raw: bytes) -> list[Paragraph]:
    """The paragraphs of the document file `name` that holds raw, with their places. Raises Unreadable."""
    if len(raw) > FILE_LIMIT:
        raise Unreadable("the document is larger than %d MiB" % (FILE_LIMIT >> 20))
    return READERS[PurePath(name).suffix.lower()](raw)


def paragraph_lines(name: str | PurePath, raw: bytes) -> list[str]:
    """The text of each paragraph, number 1 first: what the lines are for a text file. Raises Unreadable."""
    key = (PurePath(name).suffix.lower(), hashlib.blake2b(raw, digest_size=32).digest())
    texts = _kept.get(key)
    if texts is None:
        texts = tuple(paragraph.text for paragraph in read_paragraphs(name, raw))
        _kept.put(key, texts)
    return list(texts)


def kept_lines(identity: Hashable) -> list[str] | None:
    """The lines read from the file version a stat identified, when they are still kept."""
    texts = _kept.get(identity)
    return None if texts is None else list(texts)


def keep_lines(identity: Hashable, lines: list[str]) -> None:
    """Keep lines under the identity of the file version they were read from."""
    _kept.put(identity, tuple(lines))
