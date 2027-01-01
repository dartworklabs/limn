"""The addresses papers had before they came to the home (docs/handbook/home.md, §쓰던 인스턴스 옮기기): the home listens on
the port an instance had, and whatever comes there is for that one paper."""

import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from limn.home.access_application import LOOPBACK
from limn.home.front_http import HomeHandler, HomeWeb
from limn.home.values import Paper, PaperId, Port
from limn.web.connections import BoundedServer
from limn.web.guarded import Server

AGAIN = 10.0  # seconds until a port that was taken is tried again
MOST = 128  # connections of one old address


@dataclass
class OldDoors:
    """The open ones. papers are those on the list now; say takes a line for the log."""

    web: HomeWeb
    papers: Callable[[], tuple[Paper, ...]]
    say: Callable[[str], None]
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _open: dict[Port, tuple[PaperId, Server]] = field(default_factory=dict)
    _refused: set[Port] = field(default_factory=set)
    _ending: threading.Event = field(default_factory=threading.Event)

    def settle(self) -> None:
        """Open the ports that should be open and are not, and close the others."""
        with self._lock:
            if self._ending.is_set():
                return
            wanted = {paper.former.port: paper.id for paper in self.papers() if paper.former is not None}
            for port in [port for port, (paper, _server) in self._open.items() if wanted.get(port) != paper]:
                self._close(port)
            for port, paper in wanted.items():
                if port not in self._open:
                    self._listen(port, paper)

    def _listen(self, port: Port, paper: PaperId) -> None:
        """Open one port. One that another process still has is tried again later."""
        handler = type("OldDoorHandler", (HomeHandler,), {"web": self.web, "only": paper})
        try:
            server = BoundedServer((LOOPBACK, port), handler, max_connections=MOST)
        except OSError as error:
            if port not in self._refused:
                self.say("the old port %d of %s is not open yet: %s" % (port, paper, error.strerror or error))
            self._refused.add(port)
            return
        self._refused.discard(port)
        self._open[port] = (paper, server)
        threading.Thread(target=server.serve_forever, name="limn-old-door-%d" % port, daemon=True).start()
        self.say("the old port %d opens %s" % (port, paper))

    def _close(self, port: Port) -> None:
        """Close one port."""
        _paper, server = self._open.pop(port)
        server.shutdown()
        server.server_close()

    def watch(self) -> None:
        """Keep them settled until close()."""
        while not self._ending.wait(AGAIN):
            self.settle()

    def close(self) -> None:
        """Close every one."""
        self._ending.set()
        with self._lock:
            for port in list(self._open):
                self._close(port)
