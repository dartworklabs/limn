"""Whether `limn` stays on this computer as a command, and how it gets there when the person ran it once with uvx."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

SOURCE = "git+https://github.com/dartworklabs/limn@v%s"  # never by its name alone: another limn has that on PyPI
_ANSWERS = 10.0  # seconds an installed limn has to say whether it knows a command


def installed_command() -> str | None:
    """The `limn` that other programs of this account find, or None. One in the environment this program runs in does not
    count: uvx puts its throwaway environment first on PATH, and nobody else has it there."""
    path = os.environ.get("PATH", os.defpath)
    if sys.prefix != sys.base_prefix:
        own = Path(sys.prefix).resolve()
        folders = [folder for folder in path.split(os.pathsep) if folder and Path(folder).resolve().parent != own]
        path = os.pathsep.join(folders)
    return shutil.which("limn", path=path) if path else None


def knows_homes(command: str) -> bool:
    """Whether the installed `command` has `limn connect`. One from before it prints a skill that says nothing of homes, and
    an agent that follows that skill finds no token. True as well when the command gives no answer in time."""
    try:
        asked = subprocess.run(
            [command, "connect", "--help"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=_ANSWERS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return True
    except OSError:
        return False
    return asked.returncode == 0


def install_command(version: str) -> tuple[str, ...]:
    """The command that installs this version of limn for the account."""
    return ("uv", "tool", "install", SOURCE % version)


def may_ask() -> bool:
    """Whether a person is there to answer a question: both the question and the answer need a terminal."""
    return sys.stdin is not None and sys.stdin.isatty() and sys.stderr.isatty()


def agreed(question: str) -> bool:
    """Ask on the terminal; only a yes is one."""
    print(question + " [y/N] ", end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip().lower() in ("y", "yes")


def uv_command() -> str | None:
    """The uv of this account, or None. uvx names the one that started this program."""
    return os.environ.get("UV") or shutil.which("uv")


def chose_here(here: Path) -> bool:
    """Ask on the terminal where the agent skill goes: whether in the project `here` alone. Enter takes the other."""
    print("Where should your agents have the Limn skill?", file=sys.stderr)
    print("  1  everywhere on this computer", file=sys.stderr)
    print("  2  only in this project (%s)" % here, file=sys.stderr)
    print("1 or 2 [1]: ", end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip() == "2"


def run_install(command: tuple[str, ...]) -> bool:
    """Run the installation with its output on the terminal, and say whether it succeeded."""
    uv = uv_command()
    if uv is None:
        return False
    try:
        return subprocess.run([uv, *command[1:]], check=False).returncode == 0
    except OSError:
        return False
