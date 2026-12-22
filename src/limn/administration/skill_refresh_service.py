"""Keep an agent skill that was installed earlier at the version of the server that runs.

An installed skill is a copy, so an update of limn alone leaves it at the old text. The one thing every update does
is start the new server, so a server that has started brings the copies in the usual agent folders to its own version.
It replaces only text limn itself published, which `skill_editions.txt` lists by digest. A file somebody edited, a
symbolic link and a folder without the skill stay as they are. An older server does not know a newer version's text
and therefore never takes a copy back.
"""

import sys
from pathlib import Path

from limn.administration import skill_service
from limn.administration.instance_config_store import CliError
from limn.administration.skill_service import ENTRY, install_skill, published_editions, read_skill

# Where Claude Code, Codex and the agents that share ~/.agents look for a skill named limn, under the home folder.
AGENT_FOLDERS = (".claude/skills/limn", ".codex/skills/limn", ".agents/skills/limn")


def refresh_skill(folder: Path, files: dict[str, bytes], editions: frozenset[str]) -> str | None:
    """Bring the skill in `folder` to `files` and say what happened, or None when nothing did: the folder holds no
    skill, is or holds a link that somebody else manages, or is up to date. The skill stays whole on any failure."""
    entry = folder / ENTRY
    try:
        if folder.is_symlink() or entry.is_symlink() or not entry.is_file():
            return None
        written = install_skill(files, folder, force=False, editions=editions)
    except (CliError, OSError) as error:
        return "kept the agent skill in %s: %s" % (folder, error)
    return "updated the agent skill in %s to this version" % folder if written else None


def refresh_installed_skills() -> None:
    """Refresh the skill in every usual agent folder of this account that has one, with one line on stderr for each
    that changed or could not. Never raises for a folder or an installation it cannot use, because a server calls it.

    Only an installed package does this: a checkout may hold unpublished text, which no later version would know."""
    if not (skill_service.HERE / "skill" / ENTRY).is_file():
        return
    try:
        files, editions, home = read_skill(), published_editions(), Path.home()
    except (CliError, OSError, RuntimeError) as error:  # RuntimeError: this account has no home folder
        print("limn: installed agent skills were not checked: %s" % error, file=sys.stderr, flush=True)
        return
    for name in AGENT_FOLDERS:
        said = refresh_skill(home / name, files, editions)
        if said is not None:
            print("limn: %s" % said, file=sys.stderr, flush=True)
