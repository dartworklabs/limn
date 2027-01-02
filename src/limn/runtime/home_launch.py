"""The launch file of one paper server that a home starts (docs/handbook/home.md, ADR-0166): what `limn home` writes,
mode 0600, and what `limn serve --home <file>` reads (limn.runtime.home_start).

One file states every difference between a server on its own and one under a home - the socket it listens on, where
people and tokens are, its base path, the branch it may pull, the build turns it shares - so that no half-given set of
options can start a server that is open where a home's must be closed.
"""

import json
from dataclasses import dataclass
from pathlib import Path

from limn.security.values import AuthProvider, HostEntry

LAUNCH_SCHEMA = "limn-launch/1"
BASE = "/p/"  # a paper's pages are at BASE + its id


@dataclass(frozen=True)
class HomeLaunch:
    """How one paper server runs under its home.

    paper is the paper's id and key the secret the home shows with its own calls (limn.web.home_handler). socket is the
    unix socket it listens on, access the folder of people.json, access.json and tokens.json. port is the home's own
    port on this machine, provider how the home knows people, public_hosts its --public-host names. pull_branch is the
    branch a checkout the home made follows; None leaves the rule of a server on its own. turns_folder and turns are the
    build slots every paper of the home shares."""

    paper: str
    key: str
    socket: Path
    access: Path
    port: int
    provider: AuthProvider
    public_hosts: tuple[HostEntry, ...]
    pull_branch: str | None
    turns_folder: Path
    turns: int

    @property
    def base(self) -> str:
        """The path this paper's pages are under, without a slash at its end."""
        return BASE + self.paper

    def text(self) -> str:
        """The launch file's text."""
        return json.dumps(
            {
                "schema": LAUNCH_SCHEMA,
                "paper": self.paper,
                "key": self.key,
                "socket": str(self.socket),
                "access": str(self.access),
                "port": self.port,
                "provider": self.provider,
                "public_hosts": " ".join(name + (":%d" % port if port else "") for name, port in self.public_hosts),
                "pull_branch": self.pull_branch,
                "turns_folder": str(self.turns_folder),
                "turns": self.turns,
            },
            ensure_ascii=True,
            indent=1,
        )
