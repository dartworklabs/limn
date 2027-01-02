"""The check of a state folder with the server's own reading of its tokens (limn.security.access.read_tokens)."""

from collections.abc import Sequence
from pathlib import Path

from limn.administration import state_folder_service
from limn.administration.state_folder_service import CheckPins
from limn.runtime.trouble import Trouble
from limn.security.access import TokensUnreadable, read_tokens


def _tokens_unusable(path: Path) -> str | None:
    """Why the server accepts no token of the tokens.json at path, None when it reads the file or there is none."""
    read = read_tokens(path)
    return read.reason if type(read) is TokensUnreadable else None


def state_troubles(state: Path, check_pins: CheckPins) -> Sequence[Trouble]:
    """All that is wrong with the state folder, the pins first (state_folder_service.state_troubles)."""
    return state_folder_service.state_troubles(state, check_pins, _tokens_unusable)
