"""Whether `limn` stays on this computer as a command, and how it gets there when the person ran it once with uvx."""

import os
import shutil
import subprocess
import sys
from pathlib import Path


def installed_command() -> str | None:
    """The `limn` that other programs of this account find, or None. One in the environment this program runs in does not
    count: uvx puts its throwaway environment first on PATH, and nobody else has it there."""
    path = os.environ.get("PATH", os.defpath)
    if sys.prefix != sys.base_prefix:
        own = Path(sys.prefix).resolve()
        folders = [folder for folder in path.split(os.pathsep) if folder and Path(folder).resolve().parent != own]
        path = os.pathsep.join(folders)
    return shutil.which("limn", path=path) if path else None


def install_command(version: str) -> tuple[str, ...]:
    """The command that installs this version of limn for the account."""
    return ("uv", "tool", "install", "git+https://github.com/dartworklabs/limn@v%s" % version)


def may_ask() -> bool:
    """Whether a person is there to answer a question: both the question and the answer need a terminal."""
    return sys.stdin is not None and sys.stdin.isatty() and sys.stderr.isatty()


def agreed(question: str) -> bool:
    """Ask on the terminal; only a yes is one."""
    print(question + " [y/N] ", end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip().lower() in ("y", "yes")


def run_install(command: tuple[str, ...]) -> bool:
    """Run the installation with its output on the terminal, and say whether it succeeded."""
    uv = os.environ.get("UV") or shutil.which(command[0])  # uvx names the uv that started it
    if uv is None:
        return False
    try:
        return subprocess.run([uv, *command[1:]], check=False).returncode == 0
    except OSError:
        return False
