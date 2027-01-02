"""Which TeX engine the manuscript of one commit asks for. Bounded Git reads that write nothing.

How a manuscript says it is the build owner's knowledge, which the composition root passes in (AskedEngine). This module
finds the two files it is said in, as the commit holds them.
"""

from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Literal, TypeAlias

from limn.revisions.image_service import GitRead
from limn.revisions.side_service import FileAt, FileTooLarge, NotAFile, NotRead, NotThere, file_at

EngineName: TypeAlias = Literal["pdflatex", "xelatex", "lualatex"]
# The engine asked for by the text of a main file and of the latexmkrc beside it ("" without one); None: neither says.
AskedEngine: TypeAlias = Callable[[str, str], EngineName | None]

RC_NAMES = (".latexmkrc", "latexmkrc")  # latexmk reads the first of them that is there
RC_MAX = 64 * 1024
MAIN_MAX = 4 * 1024 * 1024


def no_engine_asked(_main: str, _rc: str) -> None:
    """The AskedEngine of a context whose maker knows no build: no manuscript says anything."""
    return


def _text_at(read: GitRead, repo: Path, sha: str, path: PurePosixPath, limit: int) -> str | None | NotRead:
    """The text of a regular file of a commit; "" for what is there and has none of its own or too much, None when
    nothing is there."""
    match file_at(read, repo, sha, path.as_posix(), limit):
        case FileAt(raw=raw):
            return raw.decode("utf-8", errors="replace")
        case NotAFile() | FileTooLarge():
            return ""
        case NotThere():
            return None
        case NotRead() as unread:
            return unread


def engine_of_commit(
    read: GitRead, repo: Path, sha: str, main: PurePosixPath, asked: AskedEngine
) -> EngineName | None | NotRead:
    """What asked makes of the main file (relative to the repository) at commit sha and of the latexmkrc in its folder,
    where latexmk runs. A dot-named latexmkrc is read here alone, for this one word: no snapshot holds it, and nothing
    of its text is kept, shown or run. NotRead when git fails."""
    text = _text_at(read, repo, sha, main, MAIN_MAX)
    rc = None
    for name in RC_NAMES:
        if rc is None:
            rc = _text_at(read, repo, sha, main.parent / name, RC_MAX)
    match text, rc:
        case (NotRead(), _) | (_, NotRead()):
            return NotRead()
        case ((str() | None) as main_text, (str() | None) as rc_text):
            return asked(main_text or "", rc_text or "")
