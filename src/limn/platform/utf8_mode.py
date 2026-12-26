"""Python's UTF-8 mode for a run under a locale of another encoding (docs/handbook/operations.md §요구 환경)."""

import codecs
import locale
import os
import sys
from pathlib import Path


def enter_utf8_mode() -> None:
    """Start this program anew in Python's UTF-8 mode when the locale has another encoding; does not return then.

    A login on an old server may still be in EUC-KR or Latin-1, while manuscripts, their file names and what Limn prints are in
    UTF-8: names would read as other names, and the first letter the locale does not know would end the program. Python
    3.15 is in this mode whatever the locale, and earlier ones are under C and POSIX. PYTHONUTF8 of the person's own stands."""
    if sys.flags.utf8_mode or os.environ.get("PYTHONUTF8"):
        return
    if codecs.lookup(locale.getpreferredencoding(False)).name != "utf-8":
        program, *rest = _command_line()
        os.execvp(program, [program, b"-X", b"utf8", *rest])


def _command_line() -> list[bytes]:
    """The words this process was started with, the interpreter first, as the bytes they were given in. What Python read
    them as does not always lead back: bytes that are no letter of the locale may have become letters it cannot write."""
    try:
        return Path("/proc/self/cmdline").read_bytes().split(b"\0")[:-1]
    except OSError:
        return [os.fsencode(word) for word in (sys.executable, *sys.orig_argv[1:])]
