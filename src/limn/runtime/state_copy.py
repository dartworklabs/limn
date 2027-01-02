"""A copy of what a state folder holds that cannot be made again: the pins, their history and the settings beside them,
without the builds (docs/handbook/home.md, §백업). Whoever calls keeps the files still meanwhile - a running server by its
own locks, a home by the stopped server's lock file."""

import os
import shutil
from collections.abc import Callable
from pathlib import Path

from limn.platform.effects import require_writer

DOCUMENTS = "docs"  # the folder of each further document's own folder
LOCK_END = ".lock"


def made_again(name: str) -> bool:
    """Whether a folder of a document's own folder is one a build makes: its copy of the manuscript, or a build's pages."""
    return name == "build" or name == "pages" or name.startswith("pages-")


def copy_state(state: Path, to: Path, leave_out: Callable[[str], bool] = lambda name: False) -> None:
    """Copy the files of state into the folder to, which must not exist yet: everything but what builds make again
    (made_again), lock files, and names at its top that leave_out answers for. Links and special files are no part of
    what Limn writes and stay out. The copy is this account's alone. OSError when a file cannot be read or written; what
    was copied by then stays in to."""
    require_writer()
    to.mkdir(mode=0o700, parents=True)
    own = {state, *((state / DOCUMENTS).iterdir() if (state / DOCUMENTS).is_dir() else ())}
    for folder, folders, files in os.walk(state, onerror=_raise):
        here = Path(folder)
        top = here == state
        folders[:] = [
            name
            for name in folders
            if not (here / name).is_symlink()
            and not (here in own and made_again(name))
            and not (top and leave_out(name))
        ]
        target = to / here.relative_to(state)
        target.mkdir(mode=0o700, exist_ok=True)
        for name in files:
            source = here / name
            if name.endswith(LOCK_END) or (top and leave_out(name)) or source.is_symlink() or not source.is_file():
                continue
            shutil.copyfile(source, target / name)
            (target / name).chmod(0o600)


def _raise(error: OSError) -> None:
    """End the walk at a folder that cannot be listed: a copy that misses it would look whole."""
    raise error
