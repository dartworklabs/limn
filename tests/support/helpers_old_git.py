"""A git that answers as an older one does, for the tests of what Limn asks of git (docs/handbook/operations.md §요구 환경).

The stand-in hands every call to the machine's own git but those with an option that came after git 2.25. These get what git
2.25.1 (Ubuntu 20.04) was recorded to answer.
"""

import contextlib
import os
import shlex
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

STAND_IN = """#!/bin/sh
for word in "$@"; do
    case $word in
        --diff-merges=*)
            echo "fatal: unrecognized argument: $word" >&2
            exit 128 ;;
        --no-write-fetch-head)
            echo "error: unknown option \\`no-write-fetch-head'" >&2
            echo "usage: git fetch [<options>] [<repository> [<refspec>...]]" >&2
            exit 129 ;;
        --path-format=*) # rev-parse prints a word it does not know as it is
            echo "$word" ;;
    esac
done
for word in "$@"; do
    shift
    case $word in --path-format=*) ;; *) set -- "$@" "$word" ;; esac
done
exec {git} "$@"
"""


@contextlib.contextmanager
def old_git() -> Iterator[None]:
    """While this is entered, `git` on PATH is the stand-in, written into a folder of its own."""
    git = shutil.which("git")
    assert git is not None
    with tempfile.TemporaryDirectory() as folder:
        program = Path(folder) / "git"
        program.write_text(STAND_IN.replace("{git}", shlex.quote(git)), encoding="utf-8")
        program.chmod(0o755)
        with mock.patch.dict(os.environ, PATH=folder + os.pathsep + os.environ["PATH"]):
            yield
