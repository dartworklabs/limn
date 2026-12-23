#!/usr/bin/python3 -IS
"""limn-tailnet: let an account publish its own Limn on the tailnet without root and without the Tailscale operator.

`tailscale serve` configuration belongs to the whole machine, and Tailscale lets only root and one operator account
change it. On a machine several people share, everyone else can run Limn but nobody else can open it. An administrator
installs this file once as /usr/local/sbin/limn-tailnet, owned by root, and lets the accounts run it - and nothing else -
through sudo without a password (`limn tailnet-setup` prints the commands). It does two things:

    limn-tailnet on  <tailnet port> <local port>
    limn-tailnet off <tailnet port> <local port>

What it refuses is the point of it, because it runs as root for people who are not:

- Only tailnet ports 18005-18099, each to 127.0.0.1 on that port plus 100. No other target, never funnel.
- `on` only while the calling account itself listens on that local port, and only on a tailnet port that is free.
- `off` only for an entry this helper made for the calling account. Whose it is stands in the entry itself, as a second
  path that answers with the account's uid (OWNER_PATH), so it comes and goes with the entry.
- Entries the operator or root made are left alone.

The caller can stop, freeze or kill this process at any point, because sudo leaves it in the caller's own session and
cgroup. So it holds no lock and leaves nothing half done: it reads the machine's whole serve configuration from
tailscaled, decides, and sends the changed configuration back under the ETag of the one it read. tailscaled takes that in
one step, and only when nothing has changed since; otherwise the helper waits a moment, reads and decides again. The
`tailscale` command could not do this: it reads the configuration once more by itself, after the decision.

The caller is the account sudo names in SUDO_UID. The file imports the standard library only and nothing of Limn, because
root must not run code out of an account's home directory. That is also why its decisions, parsers and effects are in one
module. Exit status: 0 done, 1 refused or failed, 2 not one of the two commands.
"""

from __future__ import annotations

import http.client
import json
import os
import random
import re
import socket
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard, final

FIRST_TAILNET_PORT = 18005
LAST_TAILNET_PORT = 18099
LOCAL_OFFSET = 100
OWNER_PATH = "/.limn-tailnet-uid"
ATTEMPTS = 10
LONGEST_PAUSE = 0.05  # seconds between two attempts
USAGE = "usage: limn-tailnet on|off <tailnet port> <local port>"
_loads: Callable[[str], object] = json.loads


@dataclass(frozen=True)
class Host:
    """The machine this runs against. The defaults are the only values the installed command uses; no argument and no
    environment variable changes them. Tests pass their own. `patience` is how many seconds tailscaled may stay silent."""

    tailscaled: Path = Path("/var/run/tailscale/tailscaled.sock")
    proc_net: Path = Path("/proc/net")
    patience: float = 10.0


@dataclass(frozen=True)
class Account:
    """A user account of this machine, by uid. Never root: root changes `tailscale serve` directly."""

    uid: int

    def __post_init__(self) -> None:
        """Raise ValueError for root and for numbers that are no uid."""
        if not 0 < self.uid < 2**32 - 1:
            raise ValueError("run it through sudo from a user account")


@dataclass(frozen=True)
class Pair:
    """A tailnet port in Limn's band and the one local port it may lead to."""

    tailnet: int
    local: int

    def __post_init__(self) -> None:
        """Raise ValueError for a port outside the band and for any other local port than the tailnet port plus 100."""
        if not FIRST_TAILNET_PORT <= self.tailnet <= LAST_TAILNET_PORT:
            raise ValueError(f"the tailnet port must be {FIRST_TAILNET_PORT}-{LAST_TAILNET_PORT}")
        if self.local != self.tailnet + LOCAL_OFFSET:
            raise ValueError(f"tailnet port {self.tailnet} can only lead to local port {self.tailnet + LOCAL_OFFSET}")

    @property
    def target(self) -> str:
        """The address the entry forwards to, as `tailscale serve` writes it."""
        return f"http://127.0.0.1:{self.local}"


@dataclass(frozen=True)
class Free:
    """Nothing is served on the tailnet port."""


@dataclass(frozen=True)
class Published:
    """The tailnet port leads to the pair's local port. The owner is the account this helper made the entry for, or None
    for an entry the operator or root made."""

    owner: Account | None


@dataclass(frozen=True)
class Foreign:
    """Something else is served on the tailnet port: another target, another path, TCP forwarding, a foreground session."""


Entry = Free | Published | Foreign


@dataclass(frozen=True)
class TailnetPort:
    """What the machine serves on the pair's tailnet port, and whether funnel opens that port to the internet."""

    entry: Entry
    funnel: bool = False


@dataclass(frozen=True)
class Listeners:
    """The accounts (uids) that listen on 127.0.0.1 at the pair's local port, and those on the tailnet port itself."""

    local: frozenset[int]
    tailnet: frozenset[int]


@dataclass(frozen=True)
class Change:
    """Go ahead and change the entry."""


@dataclass(frozen=True)
class Done:
    """The port is as the caller asked; the message says how it stands."""

    message: str


@dataclass(frozen=True)
class Refusal:
    """The caller may not make this change; the message says why."""

    message: str


@dataclass(frozen=True)
class Unsettled:
    """What was read does not fit together, as in the moment another change to the port takes effect. Look again; when it
    stays so, the message says why the caller may not make this change."""

    message: str


Decision = Change | Done | Refusal | Unsettled


def decide_on(pair: Pair, caller: Account, port: TailnetPort, listeners: Listeners) -> Decision:
    """May the caller publish the pair now?"""
    if listeners.local != frozenset({caller.uid}):
        return Refusal(f"your account is not the one listening on 127.0.0.1:{pair.local} - start Limn there first")
    if port.funnel:
        return Refusal(f"tailnet port {pair.tailnet} is open to the internet through funnel - tell an administrator")
    match port.entry:
        case Foreign():
            return Refusal(f"tailnet port {pair.tailnet} already serves something else")
        case Published(owner):
            if owner not in (None, caller):
                return Refusal(f"tailnet port {pair.tailnet} was published by another account")
            return Done(f"tailnet port {pair.tailnet} already leads to {pair.target}")
        case Free():
            # tailscaled itself listens on a port only while it serves something there. The listeners are read before the
            # configuration, so this one may also be tailscaled's, for an entry that has just gone.
            if listeners.tailnet:
                return Unsettled(f"a program on this machine already listens on port {pair.tailnet}")
            return Change()


def decide_off(pair: Pair, caller: Account, port: TailnetPort) -> Decision:
    """May the caller take the pair down? Only the account this helper published it for may, whether or not its server
    still runs, and also when funnel has been turned on for it."""
    match port.entry:
        case Free():
            return Done(f"tailnet port {pair.tailnet} serves nothing")
        case Foreign():
            return Refusal(f"tailnet port {pair.tailnet} serves something else")
        case Published(None):
            return Refusal(f"limn-tailnet did not publish tailnet port {pair.tailnet} - ask an administrator")
        case Published(owner):
            if owner != caller:
                return Refusal(f"tailnet port {pair.tailnet} was published by another account")
            return Change()


def _is_object(value: object) -> TypeGuard[dict[str, object]]:
    """Is value a JSON object, as json.loads makes one?"""
    return type(value) is dict


def _is_list(value: object) -> TypeGuard[list[object]]:
    """Is value a JSON list, as json.loads makes one?"""
    return type(value) is list


def _object(value: object, what: str) -> dict[str, object]:
    """A JSON object, with a missing one (null) read as empty. Raise ValueError for anything else."""
    if value is None:
        return {}
    if not _is_object(value):
        raise ValueError(f"tailscaled reported an unexpected {what}")
    return value


def _on_port(layer: Mapping[str, object], part: str, pair: Pair) -> dict[str, object]:
    """The entries that one part (TCP, Web, AllowFunnel) of a serve configuration has for the pair's tailnet port. Their
    names are the port, or a host name, a colon and the port."""
    entries = _object(layer.get(part), part)
    return {name: entry for name, entry in entries.items() if name.rpartition(":")[2] == str(pair.tailnet)}


def _owner(mark: object) -> Account | None:
    """The account an entry's OWNER_PATH names, or None for anything this helper would not have put there."""
    if not _is_object(mark) or mark.keys() != {"Text"}:
        return None
    try:
        return Account(_number(str(mark["Text"])))
    except ValueError:
        return None


def read_port(config: Mapping[str, object], pair: Pair) -> TailnetPort:
    """Read the pair's tailnet port out of the machine's serve configuration. Anything on the port that is not exactly the
    entry this helper or `limn start` makes is Foreign. Raise ValueError for a configuration of an unknown shape."""
    foreground = _object(config.get("Foreground"), "Foreground").values()
    sessions = [_object(session, "foreground session") for session in foreground]
    funnel = any(on for layer in (config, *sessions) for on in _on_port(layer, "AllowFunnel", pair).values())
    if any(_on_port(session, part, pair) for session in sessions for part in ("TCP", "Web")):
        return TailnetPort(Foreign(), funnel)
    tcp, web = _on_port(config, "TCP", pair), _on_port(config, "Web", pair)
    if not tcp and not web:
        return TailnetPort(Free(), funnel)
    if list(tcp.values()) != [{"HTTPS": True}] or len(web) != 1:
        return TailnetPort(Foreign(), funnel)
    site = _object(next(iter(web.values())), "web entry")
    paths = dict(_object(site.get("Handlers"), "Handlers"))
    mark = paths.pop(OWNER_PATH, None)
    owner = _owner(mark)
    if site.keys() != {"Handlers"} or paths != {"/": {"Proxy": pair.target}} or (mark is not None and owner is None):
        return TailnetPort(Foreign(), funnel)
    return TailnetPort(Published(owner), funnel)


def opened(config: Mapping[str, object], pair: Pair, caller: Account, machine: str) -> dict[str, object]:
    """The configuration with the pair published for the caller under the machine's name, and nothing else changed."""
    site = {"Handlers": {"/": {"Proxy": pair.target}, OWNER_PATH: {"Text": str(caller.uid)}}}
    return {
        **config,
        "TCP": {**_object(config.get("TCP"), "TCP"), str(pair.tailnet): {"HTTPS": True}},
        "Web": {**_object(config.get("Web"), "Web"), f"{machine}:{pair.tailnet}": site},
    }


def closed(config: Mapping[str, object], pair: Pair) -> dict[str, object]:
    """The configuration without the pair's tailnet port, and nothing else changed. A part left empty goes too, as it does
    when `tailscale serve` turns a port off."""
    rest = dict(config)
    for part in ("TCP", "Web", "AllowFunnel"):
        mine = _on_port(config, part, pair)
        kept = {name: entry for name, entry in _object(config.get(part), part).items() if name not in mine}
        if kept:
            rest[part] = kept
        else:
            rest.pop(part, None)
    return rest


def parse_listeners(tcp: str, tcp6: str, pair: Pair) -> Listeners:
    """Read who listens on the pair's ports out of /proc/net/tcp and tcp6. Raise ValueError or IndexError for lines that
    are not in the kernel's format."""
    loopback = f"{int.from_bytes(socket.inet_aton('127.0.0.1'), sys.byteorder):08X}"
    local: set[int] = set()
    tailnet: set[int] = set()
    for line in [*tcp.splitlines()[1:], *tcp6.splitlines()[1:]]:
        fields = line.split()
        address, _, port = fields[1].partition(":")
        if fields[3] != "0A":  # TCP_LISTEN
            continue
        if int(port, 16) == pair.local and address == loopback:
            local.add(int(fields[7]))
        if int(port, 16) == pair.tailnet:
            tailnet.add(int(fields[7]))
    return Listeners(frozenset(local), frozenset(tailnet))


def read_listeners(host: Host, pair: Pair) -> Listeners:
    """Who listens on the pair's ports now. A machine without IPv6 has no tcp6 table."""
    tcp6 = host.proc_net / "tcp6"
    return parse_listeners((host.proc_net / "tcp").read_text(), tcp6.read_text() if tcp6.exists() else "", pair)


@final
class _Tailscaled(http.client.HTTPConnection):
    """A connection to the socket on which tailscaled answers the `tailscale` command of its own machine."""

    def __init__(self, host: Host) -> None:
        """Set up a connection; it is made with the first request."""
        super().__init__("local-tailscaled.sock", timeout=host.patience)
        self._host = host

    def connect(self) -> None:
        """Connect to the unix socket instead of over TCP."""
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self._host.patience)
        self.sock.connect(str(self._host.tailscaled))


@dataclass(frozen=True)
class Answer:
    """What tailscaled said: the HTTP status, the ETag ("" without one) and the body."""

    status: int
    etag: str
    body: str


def ask(host: Host, path: str, change: str | None = None, etag: str = "") -> Answer:
    """GET a path of tailscaled's local API, or POST a change to it under an ETag. Raise RuntimeError when no answer
    comes, or one that is neither OK (200) nor "the ETag is out of date" (412)."""
    connection = _Tailscaled(host)
    try:
        if change is None:
            connection.request("GET", f"/localapi/v0/{path}")
        else:
            connection.request("POST", f"/localapi/v0/{path}", change, {"If-Match": etag})
        response = connection.getresponse()
        answer = Answer(response.status, response.getheader("Etag", ""), response.read().decode())
    except (OSError, http.client.HTTPException) as failure:
        raise RuntimeError(f"tailscaled did not answer: {failure}") from None
    finally:
        connection.close()
    if answer.status not in (200, 412):
        raise RuntimeError(f"tailscaled answered {answer.status}: {answer.body.strip()}")
    return answer


def read_config(host: Host) -> tuple[dict[str, object], str]:
    """The machine's serve configuration and its ETag. Raise RuntimeError without an ETag, because a change could then
    overwrite somebody else's, and as ask(); ValueError when it is no configuration."""
    answer = ask(host, "serve-config")
    if not answer.etag:
        raise RuntimeError("this version of tailscaled cannot guard a change against another one - update Tailscale")
    return _object(_loads(answer.body), "serve configuration"), answer.etag


def write_config(host: Host, config: Mapping[str, object], etag: str) -> bool:
    """Replace the serve configuration that has this ETag -> False when it has changed since. Raises as ask()."""
    return ask(host, "serve-config", json.dumps(config), etag).status == 200


def machine_name(host: Host) -> str:
    """The name under which the tailnet knows this machine. Raise RuntimeError when it has no HTTPS certificate under that
    name, because the address could not work then; ValueError for a status of an unknown shape."""
    status = _object(_loads(ask(host, "status?peers=false").body), "status")
    name = str(_object(status.get("Self"), "Self").get("DNSName", "")).rstrip(".")
    certified = status.get("CertDomains")
    if not name or not _is_list(certified) or name not in certified:
        raise RuntimeError("HTTPS certificates are not turned on for this tailnet - ask an administrator")
    return name


def _number(text: str) -> int:
    """A port or uid in plain ASCII digits. Raise ValueError for signs, spaces, other digits and long input."""
    if not re.fullmatch(r"[0-9]{1,10}", text):
        raise ValueError(f"not a number: {text[:20]!r}")
    return int(text)


def change(what: str, pair: Pair, caller: Account, host: Host) -> Done | Refusal:
    """Decide on `on` or `off` for the caller and make the change, on one and the same configuration. When that changed in
    the meantime, wait a moment, look and decide again. The configuration is read last, so that little time is left for
    that, and the wait is random, so that accounts which start together do not meet again. Raise as the readers."""
    machine = machine_name(host) if what == "on" else ""
    reason = ""
    for attempt in range(ATTEMPTS):
        if attempt:
            time.sleep(random.uniform(0, LONGEST_PAUSE))
        if what == "on":
            listeners = read_listeners(host, pair)
            config, etag = read_config(host)
            decision = decide_on(pair, caller, read_port(config, pair), listeners)
        else:
            config, etag = read_config(host)
            decision = decide_off(pair, caller, read_port(config, pair))
        match decision:
            case Done() | Refusal():
                return decision
            case Unsettled(message):
                reason = message
                continue
            case Change() if what == "on":
                wanted = opened(config, pair, caller, machine)
                done = Done(f"tailnet port {pair.tailnet} leads to {pair.target}")
            case Change():
                wanted = closed(config, pair)
                done = Done(f"tailnet port {pair.tailnet} is closed")
        if write_config(host, wanted, etag):
            return done
        reason = "the serve configuration of this machine keeps changing - try again"
    return Refusal(reason)


def handle(args: Sequence[str], sudo_uid: str, host: Host) -> int:
    """Carry out one command for the account sudo names -> exit status. Every refusal and failure is one line on stderr."""
    if len(args) != 3 or args[0] not in ("on", "off"):
        print(USAGE, file=sys.stderr)
        return 2
    try:
        answer = change(args[0], Pair(_number(args[1]), _number(args[2])), Account(_number(sudo_uid)), host)
    except (RuntimeError, ValueError, IndexError, OSError) as failure:
        answer = Refusal(str(failure))
    match answer:
        case Done(message):
            print(f"limn-tailnet: {message}")
            return 0
        case Refusal(message):
            print(f"limn-tailnet: {message}", file=sys.stderr)
            return 1


def main() -> int:
    """The installed command -> exit status. It needs root, and the account sudo says it works for."""
    if os.geteuid() != 0 or "SUDO_UID" not in os.environ:
        print("limn-tailnet: run it through sudo", file=sys.stderr)
        return 1
    return handle(sys.argv[1:], os.environ["SUDO_UID"], Host())


if __name__ == "__main__":
    raise SystemExit(main())
