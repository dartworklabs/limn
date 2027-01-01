"""Put the agent skill where agents look for it, for a command that connects this computer to a server: under the user's
home folder for every folder of the computer, or under a project's top folder for that project alone.

What is put there is the stub (skill_service.STUB). It names `limn skill` and no version, so it never has to be brought
up to date, and a project may keep it in its repository.
"""

from pathlib import Path

from limn.administration.instance_config_store import CliError
from limn.administration.skill_refresh_service import AGENT_FOLDERS, holds_stub, refresh_skill
from limn.administration.skill_service import ENTRY, install_skill, published_editions, read_stub

CLAUDE, CODEX, SHARED = AGENT_FOLDERS


def has_agent_skill(root: Path) -> bool:
    """Whether some agent finds a skill named limn under root, whoever put it there."""
    return any((root / name / ENTRY).exists() or (root / name).is_symlink() for name in AGENT_FOLDERS)


def has_limns_skill(root: Path) -> bool:
    """Whether some agent finds under root a text that limn itself published. A project may bring a skill of that name from
    anywhere, and its word is not the person's."""
    try:
        editions = published_editions()
    except OSError:
        return False
    return any(holds_stub(root / name, editions) for name in AGENT_FOLDERS)


def _led_out(root: Path, folder: Path) -> bool:
    """Whether links of the project at root lead folder out of it. Links in the user's own home folder are the user's."""
    top = root.resolve()
    return top != Path.home().resolve() and not folder.resolve().is_relative_to(top)


def folders_without(root: Path) -> tuple[Path, ...]:
    """Where the skill is missing under root: in the folder that agents share, unless Codex has one of its own, which
    would then list it twice; and in Claude Code's, which does not read the shared one, when this account uses it."""
    there = {name for name in AGENT_FOLDERS if (root / name / ENTRY).exists() or (root / name).is_symlink()}
    wanted = [] if CODEX in there else [SHARED]
    if (root / ".claude").is_dir() or (Path.home() / ".claude").is_dir():
        wanted.append(CLAUDE)
    return tuple(root / name for name in wanted if name not in there)


def install_agent_skills(root: Path) -> tuple[str, ...]:
    """Put the stub in each agent's folder under root that lacks the skill, and in the place of a copy that limn itself
    published. What was done, and what could not be, in lines for a person; nothing here fails the caller's command. A
    copy that somebody edited and one behind a link stay as they are, and nothing is written where a project's own links
    lead out of it."""
    try:
        stub, editions, missing = read_stub(), published_editions(), folders_without(root)
        led_out = {root / name for name in AGENT_FOLDERS if _led_out(root, root / name)}
    except (OSError, RuntimeError) as error:  # RuntimeError: this account has no home folder
        return ("The agent skill was not installed: %s" % error,)
    said: list[str] = []
    for folder in missing:
        if folder in led_out:
            said.append("The agent skill was not installed in %s: a link leads out of the project there." % folder)
            continue
        try:
            if install_skill(stub, folder, force=False, editions=editions):  # 0: a link made it the folder before
                said.append("Installed the agent skill in %s." % folder)
        except (CliError, OSError) as error:
            said.append("The agent skill was not installed in %s: %s" % (folder, error))
    for name in AGENT_FOLDERS:
        changed = None if root / name in led_out else refresh_skill(root / name, stub, editions)
        if changed is not None:
            said.append(changed[:1].upper() + changed[1:])
    return tuple(said)
