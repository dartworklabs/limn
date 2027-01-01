"""The homes this account is connected to: one private token file for each, in a folder of its own."""

import os
import shlex
import stat
from dataclasses import dataclass
from pathlib import Path

from limn.connect.address_parse import BadAddress, home_of_file_name, paper_reference
from limn.connect.values import AgentToken, HomeAddress, PaperAt, file_name_of
from limn.platform.files import atomic_write, settle_folder
from limn.platform.private_token import (
    NoTokenFile,
    RefusedTokenFile,
    StoredToken,
    forget_unfinished_tokens,
    read_private_token,
)

_FOLDER = "connections"


@dataclass(frozen=True)
class Unusable:
    """The folder must not hold a token as it is, and how to repair it."""

    why: str


@dataclass(frozen=True)
class Links:
    """The connections below the user's configuration folder `config`."""

    config: Path

    def path(self, home: HomeAddress) -> Path:
        """Where the token of `home` is, or would be."""
        return self.config / _FOLDER / file_name_of(home)

    def prepare(self) -> Unusable | None:
        """Make the folder when it is missing, and look whether a token may be kept in it. Called before a one-time code
        is spent. Raises OSError."""
        folder = self.config / _FOLDER
        for made in (self.config, folder):
            made.mkdir(mode=0o700, parents=True, exist_ok=True)
        facts = folder.lstat()
        if not stat.S_ISDIR(facts.st_mode):
            return Unusable("%s is a link, and tokens are kept in a real folder only" % folder)
        if facts.st_uid != os.getuid():
            return Unusable("%s does not belong to this account" % folder)
        if facts.st_mode & 0o077:
            return Unusable("%s is open to group or others; fix it: chmod 700 %s" % (folder, shlex.quote(str(folder))))
        return None

    def keep(self, home: HomeAddress, token: AgentToken) -> None:
        """Write the token of `home`, in place of an earlier one. The file is private and whole from its first moment.
        Raises OSError."""
        path = self.path(home)
        forget_unfinished_tokens(path)
        atomic_write(path, token.text + "\n", mode=0o600)

    def homes(self) -> tuple[HomeAddress, ...]:
        """Every home with a token file, in the order of their addresses."""
        try:
            names = [entry.name for entry in (self.config / _FOLDER).iterdir()]
        except (FileNotFoundError, NotADirectoryError):
            return ()
        found = [home for name in names if (home := home_of_file_name(name)) is not None]
        return tuple(sorted(found, key=lambda home: (home.host, home.port, home.scheme)))

    def read(self, home: HomeAddress) -> NoTokenFile | StoredToken | RefusedTokenFile:
        """The token of `home`, if its file may be used."""
        return read_private_token(
            self.path(home), "connect again: limn connect %s --code <a new code from the home>" % home.url()
        )

    def forget(self, home: HomeAddress) -> bool:
        """Remove the token of `home` from this computer; False when there was none. Raises OSError."""
        path = self.path(home)
        if path.parent.is_dir():
            forget_unfinished_tokens(path)
        try:
            path.unlink()
        except (FileNotFoundError, NotADirectoryError):
            return False
        settle_folder(path.parent)
        return True


def connected_token(config: Path, address: str) -> Path | None:
    """The token file for an address at or under a paper of a connected home, or None when `address` names no such paper.
    What the file holds is not looked at here."""
    match paper_reference(address):
        case PaperAt(home):
            path = Links(config).path(home)
            return path if os.path.lexists(path) else None
        case BadAddress() | str():
            return None
