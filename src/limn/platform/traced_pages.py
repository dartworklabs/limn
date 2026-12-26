"""Where the words of a build's pages came from (printed_lines), kept page by page for each PDF version."""

import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeAlias

from limn.platform.page_nodes import OnPage, WordLines
from limn.platform.printed_lines import printed_lines
from limn.platform.synctex_record import page_record
from limn.platform.tex_order import ReadingOrder, reading_order

# The pages kept: any PAGES_KEPT, and more of them while their words together are at most WORDS_KEPT, which is what they
# take memory for. The marks of a deck ask for every slide a pin prints on, and a deck has more slides than a manuscript
# has pages that one reader drags on, with a tenth of the words on each.
PAGES_KEPT = 32
SMALL_PAGES_KEPT = 1024
WORDS_KEPT = 16_000
ORDERS_KEPT = 4  # the reading order of a long manuscript takes some megabytes

# The lines of an input as the build read them, by the name TeX recorded; None for one that is not the manuscript's.
ReadInput: TypeAlias = Callable[[str], Sequence[str] | None]
_FileVersion: TypeAlias = tuple[int, int, int, int]
_Version: TypeAlias = tuple[Path, _FileVersion, _FileVersion]


@dataclass(frozen=True)
class TracedPage:
    """A page's words where SyncTeX has them, where each came from, the names of the inputs by the number SyncTeX gave
    them, and the order TeX read them in."""

    words: Sequence[OnPage]
    came: Sequence[WordLines | None]
    names: Mapping[int, str]
    order: ReadingOrder


def _file_version(path: Path) -> _FileVersion:
    """What tells the file at path from one that replaces it there. Raises OSError when there is none."""
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def _version(pdf: Path) -> _Version | None:
    """What tells a published PDF and the record beside it, which TeX may write anew with the same PDF, from a build that
    replaces them; None when one of the two is not there."""
    try:
        return pdf, _file_version(pdf), _file_version(pdf.with_suffix(".synctex.gz"))
    except OSError:
        return None


@dataclass
class TracedPages:
    """One run's last pages (PAGES_KEPT, WORDS_KEPT), each page of each version of a build its own entry, and the reading orders of its
    last ORDERS_KEPT sets of inputs. What a build is replaced by has another version, so nothing here grows old."""

    _pages: dict[tuple[_Version, int], TracedPage] = field(default_factory=dict)
    _orders: dict[tuple[_Version, tuple[tuple[int, str], ...]], ReadingOrder] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def read(self, pdf: Path, page: int, words: Callable[[], Sequence[OnPage]], read: ReadInput) -> TracedPage | None:
        """Page `page` (1-based) of the build whose PDF is pdf, its words as words answers them (points from the top left
        of the paper, rows of text level) and its inputs' lines as read does; both are asked only for a page not kept.
        None when the build left no SyncTeX record of the page or was replaced while it was read, no word was read from
        it, or the manuscript was not read to its end (ReadingOrder.is_whole). The work is done outside the lock: two
        threads asking for one page at once both do it."""
        version = _version(pdf)
        if version is None:
            return None
        with self._lock:
            kept = self._pages.get((version, page))
        if kept is not None:
            return kept
        printed = words()
        record = page_record(pdf, page) if printed else None
        if record is None:
            return None
        inputs = version, tuple(record.names.items())
        with self._lock:
            order = self._orders.get(inputs)
        if order is None:
            order = reading_order(record.names, read)
            if _version(pdf) != version:
                return None
            with self._lock:
                self._orders[inputs] = order
                if len(self._orders) > ORDERS_KEPT:
                    del self._orders[next(iter(self._orders))]
        if not order.is_whole:
            return None
        traced = TracedPage(printed, printed_lines(printed, record, order), record.names, order)
        if _version(pdf) != version:
            return None
        with self._lock:
            self._pages[version, page] = traced
            while len(self._pages) > PAGES_KEPT and (
                len(self._pages) > SMALL_PAGES_KEPT
                or sum(len(kept.words) for kept in self._pages.values()) > WORDS_KEPT
            ):
                del self._pages[next(iter(self._pages))]
        return traced
