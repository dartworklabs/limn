"""Keep an agent skill that was installed earlier at the version of the server that runs.

An installed skill is a copy, so an update of limn alone leaves it at the old text. The one thing every update does
is start the new server, so a server that has started brings the copies in the usual agent folders to its own version.
It replaces only text limn itself published, which `skill_editions.txt` lists by digest. A file somebody edited, a
symbolic link and a folder without the skill stay as they are. An older server does not know a newer version's text
and therefore never takes a copy back. A folder that holds the stub (skill_service.STUB) keeps to the stub.
"""

import contextlib
import os
import stat
import sys
from pathlib import Path

from limn.administration import skill_service
from limn.administration.instance_config_store import CliError
from limn.administration.skill_service import (
    ENTRY,
    ChangedMeanwhile,
    digest,
    install_skill,
    published_editions,
    read_skill,
    read_stub,
    stub_editions,
)

# Where Claude Code, Codex and the agents that share ~/.agents look for a skill named limn, under the home folder.
AGENT_FOLDERS = (".claude/skills/limn", ".codex/skills/limn", ".agents/skills/limn")


def refresh_skill(folder: Path, files: dict[str, bytes], editions: frozenset[str]) -> str | None:
    """Bring the skill in `folder` to `files` and say what happened, or None when nothing did: the folder holds no
    skill, is or holds a link that somebody else manages, or is up to date. The skill stays whole on any failure.

    Several servers may restart at once and write the same text side by side. One that finds another's file looks
    again; each time the other got a file further, so there are never more looks than files and one."""
    entry = folder / ENTRY
    try:
        for link in (folder, entry):
            if link.is_symlink():
                return None if link.exists() else "the agent skill %s is a link to nothing" % link
        try:
            if not stat.S_ISREG(os.stat(entry).st_mode):
                return None
        except (FileNotFoundError, NotADirectoryError):
            return None
        for _ in files:
            with contextlib.suppress(ChangedMeanwhile):
                return updated(folder, install_skill(files, folder, force=False, editions=editions))
        return updated(folder, install_skill(files, folder, force=False, editions=editions))
    except (CliError, OSError) as error:
        return "kept the agent skill in %s: %s" % (folder, error)


def holds_stub(folder: Path, stubs: frozenset[str]) -> bool:
    """Whether the skill in folder is the stub of some version. One that cannot be read is not."""
    try:
        entry = folder / ENTRY
        return stat.S_ISREG(entry.stat().st_mode) and digest(entry.read_bytes()) in stubs
    except OSError:
        return False


def updated(folder: Path, written: int) -> str | None:
    """What to say of a folder after `written` files were written to it."""
    return "updated the agent skill in %s to this version" % folder if written else None


def say(text: str) -> None:
    """One line on stderr. A log that takes no more is no reason to stop a server."""
    with contextlib.suppress(OSError):
        print("limn: %s" % text, file=sys.stderr, flush=True)


def refresh_installed_skills() -> None:
    """Refresh the skill in every usual agent folder of this account that has one, with one line on stderr for each
    that changed or could not. Never raises for a folder or an installation it cannot use, because a server calls it.

    Only an installed package does this: a checkout may hold unpublished text, which no later version would know."""
    if not (skill_service.HERE / "skill" / ENTRY).is_file():
        return
    try:
        files, editions, home = read_skill(), published_editions(), Path.home()
        stub, stubs = read_stub(), stub_editions()
    except (CliError, OSError, RuntimeError) as error:  # RuntimeError: this account has no home folder
        say("installed agent skills were not checked: %s" % error)
        return
    for name in AGENT_FOLDERS:
        folder = home / name
        said = refresh_skill(folder, stub if holds_stub(folder, stubs) else files, editions)
        if said is not None:
            say(said)
