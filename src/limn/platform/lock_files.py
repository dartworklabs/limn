"""The small files Word and LibreOffice keep beside a document while they have it open. Each ends in nearly the
document's own name, and Word's in its type, so a person or a scan takes one for the document."""

from pathlib import PurePath

_WORD = "~$"
_LIBREOFFICE = ".~lock."


def is_lock_file(name: str) -> bool:
    """Whether a file name is that of a lock file and not of a document."""
    return name.startswith(_WORD) or (name.startswith(_LIBREOFFICE) and name.endswith("#"))


def lock_names(document: str) -> tuple[str, ...]:
    """The names a lock file of this document can have. Word puts `~$` before a short name and in place of the first one
    or two letters of a longer one, so documents whose names end alike share some of them."""
    return (*(_WORD + document[cut:] for cut in range(3)), "%s%s#" % (_LIBREOFFICE, document))


def not_the_document(lock: PurePath) -> str:
    """What to tell a person who named a lock file."""
    return "%s is not the document but a small file that Word or LibreOffice keeps beside it while it is open" % lock
