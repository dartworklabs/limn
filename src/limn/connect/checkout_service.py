"""Which GitHub repository's clone this process runs in."""

from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from limn.connect.remote_parse import repository_of
from limn.connect.values import Checkout
from limn.platform.git import read_git

_PATIENCE = 10  # seconds for each git call


@dataclass(frozen=True)
class NoCheckout:
    """The working directory is in no git clone whose `origin` is on GitHub."""


def checkout_here() -> Checkout | NoCheckout:
    """The clone the working directory is in, by its `origin` remote. Asked at each call: an agent's program may move."""
    try:
        here = Path.cwd().resolve()
    except OSError:  # the folder is gone
        return NoCheckout()
    status, top, _ = read_git(["rev-parse", "--show-toplevel"], here, _PATIENCE)
    if status != 0:
        return NoCheckout()
    status, remote, _ = read_git(["remote", "get-url", "origin"], here, _PATIENCE)
    repository = repository_of(remote) if status == 0 else None
    root = Path(top.rstrip("\n")).resolve()
    if repository is None or not here.is_relative_to(root):
        return NoCheckout()
    return Checkout(repository, PurePosixPath(here.relative_to(root).as_posix()))


def project_here() -> Path | None:
    """The top folder of the project the working directory is in: its git work tree, or else the directory itself. None
    when the directory is gone."""
    try:
        here = Path.cwd().resolve()
    except OSError:
        return None
    return next((at for at in (here, *here.parents) if (at / ".git").exists()), here)
