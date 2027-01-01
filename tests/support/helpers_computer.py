"""A user's own computer, for the tests of limn.connect: every command runs as its own process with an empty home folder."""

import os
import subprocess
import sys
from pathlib import Path

from helpers import ROOT
from helpers_fake_home import TOKEN

SRC = ROOT / "src"
SECOND = "limn_" + "Zq4" * 14


class Computer:
    """One user's computer: a home folder of its own and a PATH without any limn."""

    def __init__(self, folder: Path) -> None:
        """An empty home folder."""
        self.home = folder / "home"
        self.home.mkdir()
        self.bin = folder / "bin"
        self.bin.mkdir()
        self.env = {
            "HOME": str(self.home),
            "PATH": os.pathsep.join([str(self.bin), "/usr/bin", "/bin"]),
            "PYTHONPATH": str(SRC),
            "LC_ALL": "C.UTF-8",
        }

    def limn(self, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        """Run `limn <args>` without a terminal. No run may show a token."""
        ran = subprocess.run(
            [sys.executable, "-m", "limn", *args],
            env=self.env | env,
            cwd=self.home,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        for token in (TOKEN, SECOND):
            assert token not in ran.stdout + ran.stderr
        return ran

    def kept(self) -> dict[str, str]:
        """Every file below the configuration folder by name, with its text."""
        config = self.home / ".config" / "limn"
        return {path.name: path.read_text() for path in config.rglob("*") if path.is_file()}
