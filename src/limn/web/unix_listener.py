"""The listener of a paper server under a home: a unix socket only this account can reach (docs/adr/0167)."""

import os
import socket
import stat
from collections.abc import Callable
from pathlib import Path
from socketserver import BaseRequestHandler

from limn.security.values import UNIX_PEER
from limn.web.handler import Server

PRIVATE_FOLDER = 0o700
# The longest path a unix socket may have, its closing zero byte included, on Linux; macOS has four bytes fewer.
PATH_BYTES = 104


class UnixServer(Server):
    """The HTTP server on a unix socket. Its connections carry UNIX_PEER in place of an address."""

    address_family: int = socket.AF_UNIX

    def __init__(self, path: Path, handler: Callable[..., BaseRequestHandler]) -> None:
        """Listen at path, in place of what an earlier server left there. OSError when its folder is not this account's
        alone, or the path is longer than a socket's may be."""
        self._path: Path = path
        folder = path.parent.stat()
        if folder.st_uid != os.getuid() or stat.S_IMODE(folder.st_mode) != PRIVATE_FOLDER:
            raise OSError("the folder of the socket %s is open to other accounts" % path)
        if len(os.fsencode(path)) >= PATH_BYTES:
            raise OSError("the path of the socket is longer than %d bytes: %s" % (PATH_BYTES - 1, path))
        super().__init__((UNIX_PEER, 0), handler)  # kept as server_address: nothing binds it

    def server_bind(self) -> None:
        """Bind the socket at its path. The caller holds the state folder, so a socket that is there is a dead one's."""
        self._path.unlink(missing_ok=True)
        self.socket.bind(str(self._path))
        self._path.chmod(0o600)
        self.server_name: str = UNIX_PEER
        self.server_port: int = 0

    def get_request(self) -> tuple[socket.socket, object]:
        """Accept a connection. There is no TCP to tune, and no address."""
        return self.socket.accept()[0], (UNIX_PEER, 0)

    def server_close(self) -> None:
        """Close the socket and take its name away."""
        super().server_close()
        self._path.unlink(missing_ok=True)
