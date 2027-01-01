"""The agent skill of the version that a connected home runs, when that one is newer than this computer's.

A home tells its version and nothing else. The text comes from limn's own release of that version, never from the home:
an agent does what the skill says, and whoever runs a home is not to say that to every computer connected to it.
"""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

from limn.connect.home_answer_parse import release, version_answer
from limn.connect.home_call_service import (
    AnswerLost,
    ForeignListener,
    HomeLine,
    NotReached,
    OwnListener,
    Reached,
    TooLong,
)
from limn.connect.install_service import SOURCE, uv_command
from limn.connect.links_store import Links
from limn.connect.values import AgentToken, HomeAddress, Release, TokenText
from limn.platform.private_token import NoTokenFile, RefusedTokenFile, StoredToken

_HOME_SAYS = 3.0  # seconds a home has to tell its version: an agent waits for the skill meanwhile
_RELEASE_COMES = 90.0  # seconds for the release, which is fetched once and then kept by uv
_MOST = 400_000  # bytes of one file of the skill
_ASKED = "LIMN_SKILL_AS_IT_IS"  # set for the release that is asked: it prints its own text


def newer_skill(config: Path, version: str, own_listener: OwnListener, file: str) -> bytes | None:
    """The text of `file` of the newest version among the homes this computer is connected to, or None when none is newer
    than `version`, or that version's text cannot be had; then one line on stderr says so."""
    own = release(version)
    if own is None or os.environ.get(_ASKED):
        return None
    links, line = Links(config), HomeLine(own_listener)
    homes = links.homes()
    if not homes:
        return None
    with ThreadPoolExecutor(max_workers=min(len(homes), 8)) as together:
        told = list(together.map(partial(_version_of, line, links), homes))
    newest = max((one for one in told if one is not None), default=own)
    if newest <= own:
        return None
    text = _released(newest, file)
    which = "this is the skill of %s" % newest.text() if text is not None else "the skill of that one did not come"
    print(
        "limn: a connected home runs limn %s and this computer has %s; %s. The user can bring this computer to the newest "
        "with: limn update" % (newest.text(), own.text(), which),
        file=sys.stderr,
    )
    return text


def _version_of(line: HomeLine, links: Links, home: HomeAddress) -> Release | None:
    """The version of one home, or None when it does not tell."""
    match links.read(home):
        case StoredToken(value):
            token = AgentToken(TokenText(value))
        case NoTokenFile() | RefusedTokenFile():
            return None
    match line.ask(home, "GET", "/api/version", token, patience=_HOME_SAYS, most=10_000):
        case Reached(answer):
            return version_answer(answer.body) if answer.status == 200 else None
        case NotReached() | AnswerLost() | ForeignListener() | TooLong():
            return None


def _released(wanted: Release, file: str) -> bytes | None:
    """What `limn skill <file>` of a release prints, or None when that fails."""
    uv = uv_command()
    if uv is None:
        return None
    command = [uv, "tool", "run", "--from", SOURCE % wanted.text(), "limn", "skill", file]
    try:
        ran = subprocess.run(
            command,
            env={**os.environ, _ASKED: "1"},
            cwd="/",  # no file of the folder the agent works in has a say
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=_RELEASE_COMES,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return ran.stdout if ran.returncode == 0 and 0 < len(ran.stdout) <= _MOST else None
