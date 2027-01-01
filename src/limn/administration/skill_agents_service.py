"""Install the agent skill where the agents of this account look for it, for a command that connects them to a server."""

from pathlib import Path

from limn.administration.instance_config_store import CliError
from limn.administration.skill_refresh_service import AGENT_FOLDERS, refresh_skill
from limn.administration.skill_service import ENTRY, install_skill, published_editions, read_skill

CLAUDE, CODEX, SHARED = AGENT_FOLDERS


def folders_without(home: Path) -> tuple[Path, ...]:
    """Where the skill is missing under the home folder: with Claude Code and with Codex, for each that this account
    uses, and in the shared folder when it uses neither. Codex reads the shared folder too."""
    there = {name for name in AGENT_FOLDERS if (home / name / ENTRY).exists() or (home / name).is_symlink()}
    wanted: list[str] = []
    if (home / ".claude").is_dir():
        wanted.append(CLAUDE)
    if (home / ".codex").is_dir() and SHARED not in there:
        wanted.append(CODEX)
    if not wanted and not there:
        wanted.append(SHARED)
    return tuple(home / name for name in wanted if name not in there)


def install_agent_skills() -> tuple[str, ...]:
    """Install the skill for each agent of this account that lacks it and bring the copies that are there to this
    version. What was done, and what could not be, in lines for a person; nothing here fails the caller's command. A
    copy that somebody edited and one behind a link stay as they are."""
    try:
        files, editions, home = read_skill(), published_editions(), Path.home()
    except (CliError, OSError, RuntimeError) as error:  # RuntimeError: this account has no home folder
        return ("The agent skill was not installed: %s" % error,)
    said: list[str] = []
    for folder in folders_without(home):
        try:
            install_skill(files, folder, force=False, editions=editions)
            said.append("Installed the agent skill in %s." % folder)
        except (CliError, OSError) as error:
            said.append("The agent skill was not installed in %s: %s" % (folder, error))
    for name in AGENT_FOLDERS:
        changed = refresh_skill(home / name, files, editions)
        if changed is not None:
            said.append(changed[:1].upper() + changed[1:])
    return tuple(said)
