"""What is wrong with a state folder besides its pins, and the lines in which `limn doctor` and `limn status` say all of
it. It only reads: whether a server runs on the folder or not, nothing is changed.

What the pin files hold is the pins capability's to judge; the command line hands its answer in (CheckPins).
"""

import os
import shutil
import textwrap
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TypeAlias

from limn.administration.audit_parse import last_switched
from limn.platform.sync_copies import copied_file
from limn.runtime.paths import ACCESS_FILE, AUDIT_FILE, PEOPLE_FILE
from limn.runtime.trouble import Trouble
from limn.security.access_service import FLAG_AUDIT_ACTION
from limn.security.access_store import read_access
from limn.security.people_store import PeopleUnreadable, load_people

CheckPins: TypeAlias = Callable[[Path], Sequence[Trouble]]
CheckState: TypeAlias = Callable[[Path], Sequence[Trouble]]
WhyUnusable: TypeAlias = Callable[[Path], str | None]  # why no token of a tokens.json counts, None when they do

TOKENS_FILE = "tokens.json"
FREE_MIN = 1 << 20  # bytes; with less a server cannot write its files anew, which it does at every change
WIDTH = 116
GIVE = "Give the folder and its files to the account that runs Limn."


def _access_troubles(state: Path, tokens_unusable: WhyUnusable) -> list[Trouble]:
    """What is wrong with who may come in: a file that cannot be used, or one that is gone."""
    found: list[Trouble] = []
    match load_people(state / PEOPLE_FILE):
        case PeopleUnreadable(reason):
            what = "%s. The roles in it are not in force: until it is repaired everybody is a viewer, the owners too."
            found.append(Trouble(what % reason, "Put people.json back from a backup, or correct it."))
        case list():
            pass
    if (why := tokens_unusable(state / TOKENS_FILE)) is not None:
        what = "%s. No agent token is accepted until it is repaired."
        do = "Put tokens.json back from a backup, or move it away and create the tokens again."
        found.append(Trouble(what % why, do))
    access = read_access(state / ACCESS_FILE)
    if access.managed == "unusable":
        what = "%s. Everybody from another device is refused until it is repaired."
        found.append(Trouble(what % access.reason, "Put access.json back from a backup, or correct it."))
    elif not (state / ACCESS_FILE).exists() and _was_managed(state / AUDIT_FILE):
        what = "%s is gone, although an owner had limited this instance to its member list: the list no longer "
        what += "decides who comes in."
        do = (
            "If nobody removed it on purpose, turn the member list on again on the access screen, or put the file back."
        )
        found.append(Trouble(what % (state / ACCESS_FILE), do))
    return found


def _was_managed(audit: Path) -> bool:
    """Did the last press of the access switch that the audit log records limit the instance to its member list? No
    when there is no log, or none that can be read."""
    try:
        with audit.open("rb") as lines:
            return last_switched(lines, FLAG_AUDIT_ACTION)
    except OSError:
        return False


def _folder_troubles(state: Path) -> list[Trouble]:
    """What keeps a server from writing the folder, and copies that another machine's changes to the access files left."""
    found: list[Trouble] = []
    if not os.access(state, os.W_OK):
        found.append(Trouble("This account may not write %s: no server of it starts there." % state, GIVE))
    elif shutil.disk_usage(state).free < FREE_MIN:
        what = "The disk of %s is full: nothing can be saved." % state
        found.append(Trouble(what, "Make room on it. What was saved before is kept."))
    for name in sorted(os.listdir(state)):
        if (origin := copied_file(name, (PEOPLE_FILE, ACCESS_FILE, TOKENS_FILE))) is not None:
            what = (
                "%s is a copy that a sync program made: another machine changed %s too, and one change is not in force."
            )
            do = "Compare the two, correct %s, and keep the folder out of the sync. Then move the copy away." % origin
            found.append(Trouble(what % (state / name, origin), do))
    return found


def state_troubles(state: Path, check_pins: CheckPins, tokens_unusable: WhyUnusable) -> list[Trouble]:
    """All that is wrong with the state folder, the pins first; nothing for one that no server made yet."""
    if not state.is_dir():
        if state.is_symlink() or state.exists():
            what = "%s is no folder that can be opened: no server starts there." % state
            return [Trouble(what, "Connect the drive it is on, or put the folder back.")]
        return []
    if not os.access(state, os.R_OK | os.X_OK):
        return [Trouble("This account may not open %s: no server of it starts there." % state, GIVE)]
    found: list[Trouble] = []
    checks: tuple[Callable[[], Sequence[Trouble]], ...] = (
        lambda: check_pins(state),
        lambda: _access_troubles(state, tokens_unusable),
        lambda: _folder_troubles(state),
    )
    for check in checks:
        try:
            found.extend(check())
        except OSError as error:
            found.append(Trouble("%s cannot be read (%s)." % (state, error.strerror), GIVE))
    return found


def trouble_lines(troubles: Sequence[Trouble]) -> list[str]:
    """The troubles as the commands print them: each with what to do below it."""
    lines: list[str] = []
    for trouble in troubles:
        for mark, text in (("! ", trouble.what), ("  → ", trouble.do)):
            indent = " " * len(mark)
            wrapped = textwrap.wrap(text, WIDTH, break_long_words=False, break_on_hyphens=False)
            lines += [(indent if row else mark) + part for row, part in enumerate(wrapped)]
    return lines
