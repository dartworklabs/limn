"""readers.json of a home: read whole, and written whole under a lock that the home, its papers' servers and the commands
share."""

import json
from collections.abc import Callable, Collection
from dataclasses import replace
from pathlib import Path
from typing import TypeVar

from limn.platform.files import atomic_write, store_lock, text_if_there
from limn.runtime.paths import READERS_FILE
from limn.security.readers_parse import ReaderBook, ReadersUnusable, document_of, readers_in

LOCK = "readers"
Said = TypeVar("Said")
_loads: Callable[[str], object] = json.loads


OWNERS_ALONE = "only owners see the papers until it is fixed or removed"  # what a ReadersUnusable means, for a warning


def read_readers(path: Path) -> ReaderBook | ReadersUnusable:
    """What the file at path says. One that nobody has written yet limits nothing."""
    try:
        text = text_if_there(path)
        read = ReaderBook() if text is None else readers_in(_loads(text))
    except (OSError, ValueError, RecursionError) as error:
        return ReadersUnusable("cannot read %s: %s" % (path, error))
    return ReadersUnusable("%s is not a Limn readers file" % path) if read is None else read


def forget_people(folder: Path, logins: Collection[str]) -> None:
    """Take people who were just removed from the list out of every group and choice, before anyone can let them in again:
    they begin anew then. Nothing happens where nobody was ever chosen, and an unusable file stays as it is."""
    if not logins or not (folder / READERS_FILE).exists():
        return

    def step(book: ReaderBook) -> tuple[ReaderBook, None]:
        """The book without them."""
        groups = tuple(replace(one, people=one.people.difference(logins)) for one in book.groups)
        papers = {one: replace(held, people=held.people.difference(logins)) for one, held in book.papers.items()}
        return ReaderBook(groups, papers), None

    change_readers(folder, step)


def change_readers(folder: Path, step: Callable[[ReaderBook], tuple[ReaderBook, Said]]) -> Said | ReadersUnusable:
    """Put the book that step makes of the latest one in its place, and answer what step says of it. step may answer the
    book it was given, which writes nothing. OSError when the file cannot be written; an unusable one is left as it is."""
    path = folder / READERS_FILE
    with store_lock(folder, LOCK):
        match read_readers(path):
            case ReadersUnusable() as unusable:
                return unusable
            case ReaderBook() as book:
                pass
        changed, said = step(book)
        if changed != book:
            atomic_write(path, json.dumps(document_of(changed), ensure_ascii=False, indent=1) + "\n", 0o600)
        return said
