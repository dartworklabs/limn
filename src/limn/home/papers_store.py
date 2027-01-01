"""papers.json: read once when the home starts, and written whole at each change."""

import json
import threading
from collections.abc import Callable
from pathlib import Path

from limn.home.papers_parse import NotPapers, document_of, papers_in
from limn.home.values import Papers
from limn.platform.files import atomic_write, store_lock

FILE = "papers.json"
LOCK = "papers"
_loads: Callable[[str], object] = json.loads


class PapersUnusable(ValueError):
    """papers.json is there and cannot be used. Nothing was written."""


def read_papers(data: Path) -> Papers:
    """The papers of the home in the folder data; none before the first. PapersUnusable for a file that holds anything
    else."""
    path = data / FILE
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return Papers()
    except (OSError, UnicodeDecodeError) as error:
        raise PapersUnusable("cannot read %s: %s" % (path, error)) from error
    try:
        read = papers_in(_loads(text))
    except (ValueError, RecursionError) as error:
        raise PapersUnusable("%s is no JSON: %s" % (path, error)) from error
    match read:
        case NotPapers(why=why):
            raise PapersUnusable("cannot use %s: %s" % (path, why))
        case Papers():
            return read


class Registry:
    """The papers of a running home, which alone writes them (limn.home.home_lock)."""

    def __init__(self, data: Path) -> None:
        """Read the papers of the folder data. PapersUnusable as read_papers."""
        self._data: Path = data
        self._lock: threading.Lock = threading.Lock()
        self._papers: Papers = read_papers(data)

    def now(self) -> Papers:
        """The papers as they stand."""
        return self._papers

    def change(self, step: Callable[[Papers], Papers]) -> Papers:
        """Put step's answer in place of the papers, on disk first. step sees the latest and may raise to change
        nothing; one that answers the papers it got writes nothing."""
        with self._lock, store_lock(self._data, LOCK):
            changed = step(self._papers)
            if changed is not self._papers:
                text = json.dumps(document_of(changed), ensure_ascii=True, indent=1) + "\n"
                atomic_write(self._data / FILE, text, 0o600)
                self._papers = changed
            return self._papers
