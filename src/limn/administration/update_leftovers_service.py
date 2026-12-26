"""Clear what a cut-off installation left behind, so that the next one can go through.

uv replaces a package by removing the old version's files, its list of them (RECORD) included, and then linking the new ones.
Ended in between - a closed SSH session, Ctrl-C, a power cut - it leaves a metadata folder without that list. Every later
`uv tool install` then fails on the missing list, after it has taken the `limn` command away.
"""

import shutil
import subprocess
import sys
from pathlib import Path


def cut_off_metadata(tool_dir: Path) -> list[Path]:
    """The metadata folders of Limn in uv's tool folder that have no list of files."""
    found = (tool_dir / "dartwork-limn" / "lib").glob("python*/site-packages/dartwork_limn-*.dist-info")
    return sorted(folder for folder in found if not folder.is_symlink() and not (folder / "RECORD").exists())


def drop_leftovers(uv: Path | str) -> list[str]:
    """Remove those folders, in the tool folder this uv uses, and give their names. An uv that does not name its folder, or a
    folder that cannot be removed, changes nothing here: the installation after it says what is wrong."""
    try:
        said = subprocess.run(
            [uv, "tool", "dir"], capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL, check=False
        )
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []
    folder = said.stdout.strip()
    if said.returncode or not folder:
        return []
    names: list[str] = []
    for metadata in cut_off_metadata(Path(folder)):
        shutil.rmtree(metadata, ignore_errors=True)
        if not metadata.exists():
            names.append(metadata.name)
    return names


def main(argv: list[str]) -> int:
    """`limn update` calls this with its uv before it installs, and tells what it found on stderr."""
    if drop_leftovers(argv[0]):
        print("limn: warning: an earlier update was cut off - cleared what it left, installing again", file=sys.stderr)
    return 0
