"""The requests only the home makes of its paper servers (docs/handbook/home.md): what the list shows, and a whole copy of
the pins for the backup.

They live under INSIDE, which the home never forwards to, and each carries the key of this launch, which no request the
home forwards can: the home writes every header of those itself."""

import hmac
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar
from urllib.parse import urlparse

from limn.platform.effects import reading
from limn.security.values import UNIX_PEER
from limn.web.app import Json
from limn.web.errors import HTTPError
from limn.web.handler import Handler

INSIDE = "/_home/"
KEY_HEADER = "X-Limn-Home-Key"


@dataclass(frozen=True)
class HomeCalls:
    """What the home may ask: summary, and snapshot into a new folder. key is the launch's."""

    key: str
    summary: Callable[[], Json]
    snapshot: Callable[[Path], None]


class HomeChildHandler(Handler):
    """A paper server's handler with the home's own calls in front of the routes."""

    calls: ClassVar[HomeCalls]

    def _inside(self) -> bool:
        """Whether the request's path is one of the home's own."""
        return urlparse(self.path).path.startswith(INSIDE)

    def _check_home(self) -> None:
        """Let through the home that started this server, and nobody else."""
        self._read_raw()
        shown = self.headers.get(KEY_HEADER) or ""
        if self.client_address[0] != UNIX_PEER or not hmac.compare_digest(shown.encode(), self.calls.key.encode()):
            raise HTTPError(404, "없는 경로입니다: %s" % self.path[:100], reason="not_found")

    def do_GET(self) -> None:
        """Answer the home's question, or a person's."""
        if not self._inside():
            super().do_GET()
            return

        def answer(_work: ExitStack) -> None:
            """The summary."""
            self._check_home()
            if self.path != INSIDE + "summary":
                raise HTTPError(404, "없는 경로입니다.", reason="not_found")
            self._json(self.calls.summary())

        with reading():
            self._run(answer)

    def do_POST(self) -> None:
        """Do what the home asks, or a person."""
        if not self._inside():
            super().do_POST()
            return

        def answer(_work: ExitStack) -> None:
            """The copy."""
            self._check_home()
            match self._body():
                case {"to": str(to)} if self.path == INSIDE + "snapshot":
                    self.calls.snapshot(Path(to))
                    self._json({"ok": True})
                case dict():
                    raise HTTPError(404, "없는 경로입니다.", reason="not_found")

        self._run(answer)
