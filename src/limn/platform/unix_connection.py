"""HTTP over a unix socket of this machine."""

import http.client
import socket
from typing import final


@final
class UnixConnection(http.client.HTTPConnection):
    """An HTTPConnection to the server that listens at a unix socket's path; host is what it is asked as. A timeout of
    None waits for as long as the other side stands."""

    def __init__(self, path: str, timeout: float | None, host: str = "localhost") -> None:
        """Keep the path. Nothing is opened before the first request."""
        super().__init__(host, timeout=timeout)
        self._path: str = path

    def connect(self) -> None:
        """Connect the unix socket in place of TCP."""
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.settimeout(self.timeout)
            sock.connect(self._path)
        except BaseException:
            sock.close()
            raise
        self.sock: socket.socket = sock
