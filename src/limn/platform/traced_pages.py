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

PAGES_KEPT = 32
ORDERS_KEPT = 4  # the reading order of a long manuscript takes some megabytes

# The lines of an input as the build read them, by the name TeX recorded; None for one that is not the manuscript's.
ReadInput: TypeAlias = Callable[[str], Sequence[str] | None]
_Version: TypeAlias = tuple[Path, int, int, int, int]


@dataclass(frozen=True)
class TracedPage:
    """A page's words where SyncTeX has them, where each came from, the names of the inputs by the number SyncTeX gave
    them, and the order TeX read them in."""

    words: Sequence[OnPage]
    came: Sequence[WordLines | None]
    names: Mapping[int, str]
    order: ReadingOrder


def _version(pdf: Path) -> _Version | None:
    """What tells a published PDF from one that replaces it at the same path; None when there is none."""
    try:
        st = pdf.stat()
    except OSError:
        return None
    return pdf, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


@dataclass
class TracedPages:
    """One run's last PAGES_KEPT pages, each page of each PDF version its own entry, and the reading orders of its last
    ORDERS_KEPT sets of inputs. A build's own record of what it read does not change, so nothing here grows old."""

    _pages: dict[tuple[_Version, int], TracedPage] = field(default_factory=dict)
    _orders: dict[tuple[_Version, tuple[tuple[int, str], ...]], ReadingOrder] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def read(self, pdf: Path, page: int, words: Callable[[], Sequence[OnPage]], read: ReadInput) -> TracedPage | None:
        """Page `page` (1-based) of the build whose PDF is pdf, its words as words answers them (points from the top left
        of the paper, rows of text level) and its inputs' lines as read does; both are asked only for a page not kept.
        None when the build left no SyncTeX record of the page, no word was read from it, or the manuscript was not read
        to its end (ReadingOrder.is_whole). The work is done outside the lock: two threads asking for one page at once
        both do it."""
        version = _version(pdf)
        if version is None:
            return None
        with self._lock:
            kept = self._pages.get((version, page))
        if kept is not None:
            return kept
        printed = words()
        record = page_record(pdf, page) if printed else None
        if record is None or _version(pdf) != version:
            return None
        inputs = version, tuple(record.names.items())
        with self._lock:
            order = self._orders.get(inputs)
        if order is None:
            order = reading_order(record.names, read)
            with self._lock:
                self._orders[inputs] = order
                if len(self._orders) > ORDERS_KEPT:
                    del self._orders[next(iter(self._orders))]
        if not order.is_whole:
            return None
        traced = TracedPage(printed, printed_lines(printed, record, order), record.names, order)
        with self._lock:
            self._pages[version, page] = traced
            if len(self._pages) > PAGES_KEPT:
                del self._pages[next(iter(self._pages))]
        return traced
