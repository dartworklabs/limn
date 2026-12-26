"""limn-tailnet runs as root for accounts that are not: what each may publish and take down, and everything it refuses.

The decisions and the edits of the configuration are tested as values. The command is tested against a stand-in tailscaled
on a unix socket, which guards a change by ETag as the real one does, and a made-up /proc/net: the real configuration
belongs to the whole machine.
"""

import ast
import hashlib
import http.server
import json
import os
import socketserver
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from hypothesis import given, strategies as st

from limn.administration import tailnet_helper_service as helper
from limn.administration.tailnet_helper_service import (
    Account,
    Foreign,
    Free,
    Host,
    Listeners,
    Pair,
    Published,
    TailnetPort,
)

from helpers_time import least_seconds

SOURCE = Path(helper.__file__)
PAIR = Pair(18011, 18111)
ANN, BOB = Account(1001), Account(1002)
MACHINE = "box.example.ts.net"
HOST_KEY = f"{MACHINE}:18011"
Config = dict[str, object]
ANNS_SITE: Config = {"Handlers": {"/": {"Proxy": PAIR.target}, "/.limn-tailnet-uid": {"Text": str(ANN.uid)}}}


def served(
    owner: Account | None = None, target: str = PAIR.target, port: int = PAIR.tailnet, funnel: bool = False
) -> Config:
    """The serve configuration of a machine that forwards one tailnet port to `target`: made by the helper for `owner`, or
    by the operator (None)."""
    paths: Config = {"/": {"Proxy": target}}
    if owner is not None:
        paths["/.limn-tailnet-uid"] = {"Text": str(owner.uid)}
    config: Config = {"TCP": {str(port): {"HTTPS": True}}, "Web": {f"{MACHINE}:{port}": {"Handlers": paths}}}
    return config | ({"AllowFunnel": {f"{MACHINE}:{port}": True}} if funnel else {})


def socket_row(address: str, port: int, uid: int, state: str = "0A") -> str:
    """One line of /proc/net/tcp: a socket on `address` (kernel hex) and `port`, in `state` (0A listens)."""
    return f"   0: {address}:{port:04X} 00000000:0000 {state} 00000000:00000000 00:00000000 00000000 {uid} 0 99 1"


class Tailscaled(socketserver.ThreadingUnixStreamServer):
    """A stand-in for tailscaled: keeps one serve configuration, gives it out with an ETag, and takes a new one only under
    the ETag of the current one."""

    daemon_threads = True

    def __init__(self, path: Path) -> None:
        """Start on this socket with nothing served."""
        self.config: object = None
        self.status: object = {"Self": {"DNSName": f"{MACHINE}."}, "CertDomains": [MACHINE]}
        self.gives_etag = True
        self.refusal: tuple[int, str] | None = None
        self.silent = False
        self.release, self.gave_up = threading.Event(), threading.Event()
        self.asked: list[str] = []
        self.before_reading: list[Callable[[], None]] = []
        self.after_reading: list[Callable[[], None]] = []
        self.meanwhile: list[Callable[[], None]] = []
        super().__init__(str(path), _LocalApi)
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()

    def etag(self) -> str:
        """The checksum of the configuration now."""
        return hashlib.sha256(json.dumps(self.config, sort_keys=True).encode()).hexdigest()

    def changes(self) -> int:
        """How many changes were sent, taken or not."""
        return sum(line.startswith("POST") for line in self.asked)


class _LocalApi(http.server.BaseHTTPRequestHandler):
    """The three requests of the local API that the helper makes."""

    @property
    def daemon(self) -> Tailscaled:
        """The tailscaled that answers."""
        assert isinstance(self.server, Tailscaled)
        return self.server

    def answer(self, status: int, body: str, etag: str = "") -> None:
        """Send one answer."""
        self.send_response(status)
        if etag:
            self.send_header("Etag", etag)
        self.send_header("Content-Length", str(len(body.encode())))
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self) -> None:
        """The configuration with its ETag, or the status."""
        self.daemon.asked.append(f"GET {self.path}")
        if self.daemon.silent:
            self.daemon.release.wait(30)
            self.daemon.gave_up.set()
        elif self.path == "/localapi/v0/status?peers=false":
            self.answer(200, json.dumps(self.daemon.status))
        elif self.path == "/localapi/v0/serve-config":
            if self.daemon.before_reading:
                self.daemon.before_reading.pop(0)()
            body, etag = json.dumps(self.daemon.config), self.daemon.etag() if self.daemon.gives_etag else ""
            if self.daemon.after_reading:
                self.daemon.after_reading.pop(0)()
            self.answer(200, body, etag)
        else:
            self.answer(404, "404 page not found")

    def do_POST(self) -> None:
        """Take a configuration, after whatever happens on the machine in the meantime."""
        self.daemon.asked.append(f"POST {self.path}")
        if self.daemon.meanwhile:
            self.daemon.meanwhile.pop(0)()
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.daemon.refusal is not None:
            self.answer(*self.daemon.refusal)
        elif self.headers["If-Match"] != self.daemon.etag():
            self.answer(412, "etag mismatch")
        else:
            self.daemon.config = json.loads(body)
            self.answer(200, "")

    def log_message(self, format: str, *args: object) -> None:
        """Say nothing."""


class Machine:
    """A made-up machine: its tailscaled, its sockets, and accounts that run the command on it."""

    def __init__(self, root: Path) -> None:
        """Set up a machine that serves nothing and on which nothing listens."""
        self.host = Host(root / "tailscaled.sock", root / "net", patience=30)
        self.host.proc_net.mkdir()
        self.tailscaled = Tailscaled(self.host.tailscaled)
        self.listen()

    def listen(self, *rows: str, table: str = "tcp") -> None:
        """Replace the sockets of the machine, those in this table."""
        (self.host.proc_net / table).write_text("\n".join(["  sl  local_address ...", *rows]) + "\n")

    def run(self, account: Account, what: str, pair: Pair = PAIR) -> int:
        """Run the command as `account` -> exit status."""
        return helper.handle([what, str(pair.tailnet), str(pair.local)], str(account.uid), self.host)

    def operator_sets(self, config: object) -> Callable[[], None]:
        """What the operator or root does with the `tailscale` command: replace the configuration."""
        return lambda: setattr(self.tailscaled, "config", config)


@pytest.fixture
def machine() -> Iterator[Machine]:
    """A machine on which Ann's Limn listens on the pair's local port. A socket path must be short, so not in tmp_path."""
    with tempfile.TemporaryDirectory(prefix="lt", dir="/tmp") as folder:
        made = Machine(Path(folder))
        made.listen(socket_row("0100007F", PAIR.local, ANN.uid))
        yield made
        made.tailscaled.shutdown()
        made.tailscaled.server_close()


@pytest.mark.parametrize("tailnet, local", [(18004, 18104), (18100, 18200), (443, 543), (18011, 18110), (18011, 22)])
def test_a_pair_outside_the_band_or_offset_cannot_be_made(tailnet: int, local: int) -> None:
    """No command can name a port outside 18005-18099 or a local port other than the one 100 above it."""
    with pytest.raises(ValueError):
        Pair(tailnet, local)


ENTRIES = [Free(), Published(None), Published(ANN), Published(BOB), Foreign()]


@pytest.mark.parametrize("funnel", [False, True])
@pytest.mark.parametrize("entry", ENTRIES)
@pytest.mark.parametrize(
    "listener", [frozenset[int](), frozenset({ANN.uid}), frozenset({BOB.uid}), frozenset({1001, 1002})]
)
def test_on_changes_only_a_free_port_for_the_account_that_listens(
    entry: helper.Entry, funnel: bool, listener: frozenset[int]
) -> None:
    """Principal x entry x funnel: Ann gets a change only on a free port while she alone listens, and an existing entry
    counts as hers to use only when it was not made for somebody else."""
    decision = helper.decide_on(PAIR, ANN, TailnetPort(entry, funnel), Listeners(listener, frozenset()))
    may = listener == {ANN.uid} and not funnel
    assert isinstance(decision, helper.Change) == (may and entry == Free())
    assert isinstance(decision, helper.Done) == (may and entry in (Published(None), Published(ANN)))


@pytest.mark.parametrize("funnel", [False, True])
@pytest.mark.parametrize("entry", ENTRIES)
def test_off_changes_only_an_entry_made_for_the_caller(entry: helper.Entry, funnel: bool) -> None:
    """Principal x entry: Ann takes down her own entry, also one that funnel opened, and never the operator's or Bob's."""
    decision = helper.decide_off(PAIR, ANN, TailnetPort(entry, funnel))
    assert isinstance(decision, helper.Change) == (entry == Published(ANN))
    assert isinstance(decision, helper.Done) == (entry == Free())


@pytest.mark.parametrize("uid", [ANN.uid, BOB.uid, 0])
def test_on_refuses_a_tailnet_port_a_program_listens_on(
    machine: Machine, capsys: pytest.CaptureFixture[str], uid: int
) -> None:
    """Serving the port would take it from a program bound to the tailnet address, also from a service of root's."""
    machine.listen(socket_row("0100007F", PAIR.local, ANN.uid), socket_row("0100640A", PAIR.tailnet, uid))
    assert machine.run(ANN, "on") == 1
    assert "already listens on port 18011" in capsys.readouterr().err
    assert machine.tailscaled.changes() == 0


def test_on_refuses_a_tailnet_port_a_program_listens_on_over_ipv6(
    machine: Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    """A program bound to every address of the machine shows only in tcp6."""
    machine.listen(socket_row("0" * 32, PAIR.tailnet, BOB.uid), table="tcp6")
    assert machine.run(ANN, "on") == 1
    assert "already listens on port 18011" in capsys.readouterr().err
    assert machine.tailscaled.changes() == 0


def test_the_socket_of_an_entry_that_has_just_gone_does_not_block_the_port(machine: Machine) -> None:
    """Bob's entry goes after the sockets were read and before the configuration is: tailscaled's socket still shows."""
    listening = socket_row("0100007F", PAIR.local, ANN.uid)
    machine.tailscaled.config = served(BOB)
    machine.listen(listening, socket_row("0100640A", PAIR.tailnet, 0))

    def bob_closes() -> None:
        machine.tailscaled.config = {}
        machine.listen(listening)

    machine.tailscaled.before_reading = [bob_closes]
    assert machine.run(ANN, "on") == 0
    assert machine.tailscaled.config == served(ANN)


def test_the_same_command_twice_at_once_succeeds_twice(machine: Machine) -> None:
    """The other run opens the port, and tailscaled starts to listen there, right after this one read that it was free."""

    def the_other_run() -> None:
        machine.tailscaled.config = served(ANN)
        machine.listen(socket_row("0100007F", PAIR.local, ANN.uid), socket_row("0100640A", PAIR.tailnet, 0))

    machine.tailscaled.after_reading = [the_other_run]
    assert machine.run(ANN, "on") == 0
    assert machine.tailscaled.config == served(ANN)


def with_paths(**more: object) -> Config:
    """The operator's entry with other things beside its "/" path; `mark` stands for the path that names an owner."""
    paths = {{"mark": "/.limn-tailnet-uid", "x": "/x", "root": "/"}[name]: entry for name, entry in more.items()}
    return served() | {"Web": {HOST_KEY: {"Handlers": {"/": {"Proxy": PAIR.target}, **paths}}}}


@pytest.mark.parametrize(
    "config, port",
    [
        ({}, TailnetPort(Free())),
        (served(port=18012, target="http://127.0.0.1:18112"), TailnetPort(Free())),
        ({"AllowFunnel": {HOST_KEY: True}}, TailnetPort(Free(), funnel=True)),
        (served(), TailnetPort(Published(None))),
        (served(ANN), TailnetPort(Published(ANN))),
        (served(ANN, funnel=True), TailnetPort(Published(ANN), funnel=True)),
        (served(ANN) | {"AllowFunnel": {HOST_KEY: False}}, TailnetPort(Published(ANN))),
        (served(ANN) | {"AllowFunnel": {f"{MACHINE}:443": True}}, TailnetPort(Published(ANN))),
        (served(ANN, target="http://127.0.0.1:22"), TailnetPort(Foreign())),
        ({"TCP": {"18011": {"TCPForward": "127.0.0.1:18111"}}}, TailnetPort(Foreign())),
        ({"TCP": served()["TCP"]}, TailnetPort(Foreign())),
        ({"Web": served()["Web"]}, TailnetPort(Foreign())),
        (served() | {"TCP": {"18011": {"HTTP": True}}}, TailnetPort(Foreign())),
        (served(ANN) | {"Web": {HOST_KEY: ANNS_SITE, "other.example.ts.net:18011": ANNS_SITE}}, TailnetPort(Foreign())),
        (served(ANN) | {"Web": {HOST_KEY: ANNS_SITE | {"x": {}}}}, TailnetPort(Foreign())),
        (with_paths(x={"Path": "/etc"}), TailnetPort(Foreign())),
        (with_paths(root={"Proxy": PAIR.target, "AcceptAppCaps": ["a"]}), TailnetPort(Foreign())),
        (with_paths(mark={"Text": "root"}), TailnetPort(Foreign())),
        (with_paths(mark={"Text": "0"}), TailnetPort(Foreign())),
        (with_paths(mark={"Proxy": "http://127.0.0.1:1001"}), TailnetPort(Foreign())),
        (with_paths(mark={"Text": "1001", "Path": "/etc"}), TailnetPort(Foreign())),
        ({"Foreground": {"session": served()}}, TailnetPort(Foreign())),
        ({"Foreground": {"session": {"TCP": served()["TCP"]}}}, TailnetPort(Foreign())),
        ({"Foreground": {"session": {"Web": served()["Web"]}}}, TailnetPort(Foreign())),
        ({"Foreground": {"session": served(port=18012)}}, TailnetPort(Free())),
        ({"Foreground": {"session": {"AllowFunnel": {HOST_KEY: True}}}}, TailnetPort(Free(), funnel=True)),
    ],
)
def test_only_the_exact_entry_reads_as_this_pair(config: Config, port: TailnetPort) -> None:
    """Whatever else sits on the port - a path, a forward, a foreground session, an owner that is none - is somebody
    else's."""
    assert helper.read_port(config, PAIR) == port


json_values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=5),
    lambda inner: (
        st.lists(inner, max_size=3)
        | st.dictionaries(
            st.sampled_from(["TCP", "Web", "Foreground", "AllowFunnel", "Handlers", "18011", HOST_KEY]),
            inner,
            max_size=4,
        )
    ),
    max_leaves=12,
)


@given(st.dictionaries(st.sampled_from(["TCP", "Web", "Foreground", "AllowFunnel"]), json_values))
def test_any_configuration_is_read_or_rejected(config: Config) -> None:
    """A configuration this version of the helper does not know never crashes it and never passes for its own entry."""
    try:
        port = helper.read_port(config, PAIR)
    except ValueError:
        return
    assert not isinstance(port.entry, Published)


other_ports = st.sampled_from(["443", "18010", "18012", "8443"])
other_names = other_ports.map(lambda port: f"{MACHINE}:{port}")
other_entries = st.fixed_dictionaries(
    {},
    optional={
        "TCP": st.dictionaries(other_ports, json_values, min_size=1),
        "Web": st.dictionaries(other_names, json_values, min_size=1),
        "AllowFunnel": st.dictionaries(other_names, st.booleans(), min_size=1),
        "Foreground": json_values,
        "Services": json_values,
        "SomethingNew": json_values,
    },
)


@given(other_entries)
def test_a_change_leaves_the_rest_of_the_machine_as_it_is(config: Config) -> None:
    """Opening the pair adds its two entries and nothing else, never funnel; closing it gives back what was there."""
    up = helper.opened(config, PAIR, ANN, MACHINE)
    assert helper.read_port({**up, "Foreground": None}, PAIR) == TailnetPort(Published(ANN))
    assert {part: value for part, value in up.items() if part not in ("TCP", "Web")} == {
        part: value for part, value in config.items() if part not in ("TCP", "Web")
    }
    assert helper.closed(up, PAIR) == config


def test_listeners_are_read_per_port_address_and_state() -> None:
    """Only listening sockets count; the local port only on 127.0.0.1, the tailnet port on any address, IPv6 too."""
    tcp = [
        "  sl  local_address ...",
        socket_row("0100007F", PAIR.local, 1001),
        socket_row("0100007F", PAIR.local, 1002, state="01"),
        socket_row("0B40A8C0", PAIR.local, 1003),
        socket_row("0100007F", 18112, 1004),
        socket_row("0100640A", PAIR.tailnet, 1005),
    ]
    tcp6 = ["  sl  local_address ...", socket_row("0" * 32, PAIR.tailnet, 0)]
    found = helper.parse_listeners("\n".join(tcp), "\n".join(tcp6), PAIR)
    assert found == Listeners(frozenset({1001}), frozenset({1005, 0}))


@pytest.mark.parametrize("before", [None, served(port=18012, target="http://127.0.0.1:18112")])
def test_an_account_publishes_and_takes_down_its_own(machine: Machine, before: Config | None) -> None:
    """on makes exactly the private entry, marked with the account; off removes it. Other ports stay as they were."""
    machine.tailscaled.config = before
    others = before or {}
    assert machine.run(ANN, "on") == 0
    assert machine.tailscaled.config == helper.opened(others, PAIR, ANN, MACHINE)
    assert machine.run(ANN, "on") == 0
    assert machine.tailscaled.changes() == 1
    assert machine.run(ANN, "off") == 0
    assert machine.tailscaled.config == others


def test_off_still_works_after_limn_stopped(machine: Machine) -> None:
    """`limn remove` stops the server before it takes the entry down, so off does not ask who listens."""
    assert machine.run(ANN, "on") == 0
    machine.listen()
    assert machine.run(ANN, "off") == 0


def test_taking_down_an_entry_closes_its_funnel_too(machine: Machine) -> None:
    """No flag is left behind that would open the next entry on this port to the internet."""
    other: Config = {"AllowFunnel": {f"{MACHINE}:443": True}}
    machine.tailscaled.config = served(ANN) | {"AllowFunnel": {HOST_KEY: True, f"{MACHINE}:443": True}}
    assert machine.run(ANN, "off") == 0
    assert machine.tailscaled.config == other


def test_another_account_cannot_take_over_or_take_down(machine: Machine, capsys: pytest.CaptureFixture[str]) -> None:
    """Bob gets nothing from Ann's entry, not even while he holds the local port after her server stopped."""
    assert machine.run(BOB, "on") == 1
    assert "not the one listening" in capsys.readouterr().err
    assert machine.run(ANN, "on") == 0
    machine.listen(socket_row("0100007F", PAIR.local, BOB.uid))
    assert (machine.run(BOB, "on"), machine.run(BOB, "off")) == (1, 1)
    assert machine.tailscaled.config == served(ANN)


@pytest.mark.parametrize("config", [served(), served(target="http://127.0.0.1:3000")])
def test_entries_made_without_the_helper_stay(machine: Machine, config: Config) -> None:
    """An entry of the operator or root names no owner, so nobody can take it down here."""
    machine.tailscaled.config = config
    assert machine.run(ANN, "off") == 1
    assert machine.tailscaled.config == config


def test_off_says_when_the_entry_is_not_the_helpers(machine: Machine, capsys: pytest.CaptureFixture[str]) -> None:
    """The operator's own entry is not reported as another account's: the reader has to know whom to ask."""
    machine.tailscaled.config = served()
    machine.run(ANN, "off")
    assert "did not publish" in capsys.readouterr().err


def test_an_entry_the_operator_made_anew_is_the_operators(machine: Machine) -> None:
    """Having published a port once gives no hold on it: what the operator later makes there, the same pair even, is not
    the account's to take down."""
    assert machine.run(ANN, "on") == 0
    machine.operator_sets({})()
    machine.operator_sets(served())()
    assert machine.run(ANN, "off") == 1
    assert machine.tailscaled.config == served()


@pytest.mark.parametrize(
    "before, what, meanwhile",
    [
        ({}, "on", served(target="http://127.0.0.1:3000")),
        ({}, "on", served(BOB)),
        (served(ANN), "off", served()),
        (served(ANN), "off", served(target="http://127.0.0.1:3000")),
    ],
)
def test_a_caller_that_holds_its_helper_back_changes_nothing_of_others(
    machine: Machine, before: Config, what: str, meanwhile: Config
) -> None:
    """The caller can freeze the helper between its decision and the change and let it go on hours later. What the port
    has become in the meantime then decides, not what it was."""
    machine.tailscaled.config = before
    machine.tailscaled.meanwhile = [machine.operator_sets(meanwhile)]
    assert machine.run(ANN, what) == 1
    assert machine.tailscaled.config == meanwhile


def test_a_change_elsewhere_in_the_meantime_is_kept(machine: Machine) -> None:
    """Two accounts can publish at once: the later one starts over from what the earlier one made."""
    others = served(BOB, port=18012, target="http://127.0.0.1:18112")
    machine.tailscaled.meanwhile = [machine.operator_sets(others)]
    assert machine.run(ANN, "on") == 0
    assert machine.tailscaled.config == helper.opened(others, PAIR, ANN, MACHINE)


def test_a_configuration_that_never_settles_ends_the_command(
    machine: Machine, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The command does not run forever and does not force its change through. It waits between two attempts, never the
    same time, so that commands which got in each other's way once do not do so every time."""
    waits: list[float] = []
    monkeypatch.setattr("time.sleep", waits.append)
    machine.tailscaled.meanwhile = [
        machine.operator_sets(served(port=18012, target=f"http://127.0.0.1:{n}")) for n in range(100)
    ]
    assert machine.run(ANN, "on") == 1
    assert "keeps changing" in capsys.readouterr().err
    assert machine.tailscaled.changes() == helper.ATTEMPTS
    assert "18011" not in json.dumps(machine.tailscaled.config)
    assert len(set(waits)) == helper.ATTEMPTS - 1
    assert sum(waits) < 1


@pytest.mark.parametrize("what", ["on", "off"])
@pytest.mark.parametrize("refusal", [(403, "serve config denied"), (500, "netMap is nil")])
def test_what_tailscaled_refuses_is_said_and_changes_nothing(
    machine: Machine, capsys: pytest.CaptureFixture[str], what: str, refusal: tuple[int, str]
) -> None:
    """The account reads tailscaled's own reason, and the exit status tells `limn start` that it did not work."""
    before = {} if what == "on" else served(ANN)
    machine.tailscaled.config = before
    machine.tailscaled.refusal = refusal
    assert machine.run(ANN, what) == 1
    assert refusal[1] in capsys.readouterr().err
    assert machine.tailscaled.config == before


def test_without_an_etag_nothing_is_changed(machine: Machine, capsys: pytest.CaptureFixture[str]) -> None:
    """A tailscaled that cannot tell whether the configuration changed would let one change overwrite another."""
    machine.tailscaled.gives_etag = False
    assert machine.run(ANN, "on") == 1
    assert "update Tailscale" in capsys.readouterr().err
    assert machine.tailscaled.changes() == 0


@pytest.mark.parametrize(
    "status",
    [
        {"Self": {"DNSName": f"{MACHINE}."}, "CertDomains": None},
        {"Self": {"DNSName": f"{MACHINE}."}, "CertDomains": ["other.example.ts.net"]},
        {"Self": {"DNSName": ""}, "CertDomains": [""]},
        {"Self": None},
    ],
)
def test_without_a_certificate_nothing_is_published(
    machine: Machine, capsys: pytest.CaptureFixture[str], status: object
) -> None:
    """The address would be there and never open, so the account is told what is missing."""
    machine.tailscaled.status = status
    assert machine.run(ANN, "on") == 1
    assert "HTTPS certificates are not turned on" in capsys.readouterr().err
    assert machine.tailscaled.changes() == 0


def test_off_needs_no_certificate(machine: Machine) -> None:
    """An account can take its entry down also after the tailnet turned HTTPS certificates off."""
    assert machine.run(ANN, "on") == 0
    machine.tailscaled.status = {"Self": {"DNSName": f"{MACHINE}."}, "CertDomains": None}
    assert machine.run(ANN, "off") == 0
    assert machine.tailscaled.config == {}


def test_a_tailscaled_that_does_not_answer_ends_the_command(
    machine: Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    """Silent, or not there at all: one line and a failure, after the time the helper gives it and not when tailscaled
    has had enough."""
    machine.host = replace(machine.host, patience=0.3)
    machine.tailscaled.silent = True

    def ask() -> bool:
        """One command that tailscaled leaves without an answer."""
        assert machine.run(ANN, "on") == 1
        assert not machine.tailscaled.gave_up.is_set()
        return capsys.readouterr().err.count("tailscaled did not answer") == 1

    assert least_seconds(ask, 0.3 * 2) < 0.3 * 2
    machine.tailscaled.release.set()
    machine.host.tailscaled.unlink()
    assert machine.run(ANN, "on") == 1
    assert capsys.readouterr().err.count("tailscaled did not answer") == 1


@pytest.mark.parametrize(
    "args, sudo_uid, status",
    [
        ([], "1001", 2),
        (["reset", "18011", "18111"], "1001", 2),
        (["on", "18011"], "1001", 2),
        (["on", "18011", "18111", "--funnel"], "1001", 2),
        (["on", "18011;id", "18111"], "1001", 1),
        (["on", "+18011", "18111"], "1001", 1),
        (["on", "１８０１１", "18111"], "1001", 1),
        (["on", "443", "543"], "1001", 1),
        (["on", "18011", "22"], "1001", 1),
        (["on", "18011", "18111"], "", 1),
        (["on", "18011", "18111"], "0", 1),
        (["on", "18011", "18111"], "-1", 1),
        (["on", "18011", "18111"], "4294967295", 1),
    ],
)
def test_malformed_commands_reach_nothing(machine: Machine, args: list[str], sudo_uid: str, status: int) -> None:
    """Anything but the two commands with plain numbers, from a user account, ends before tailscaled is asked."""
    assert helper.handle(args, sudo_uid, machine.host) == status
    assert machine.tailscaled.asked == []


@pytest.mark.skipif(os.geteuid() == 0, reason="needs an account that is not root")
@pytest.mark.parametrize("environment", [{}, {"SUDO_UID": "1001"}])
def test_the_installed_command_needs_root(tmp_path: Path, environment: dict[str, str]) -> None:
    """Run as a file by a plain account, outside this package, it starts and stops at once, whoever it says it is."""
    copy = tmp_path / "limn-tailnet"
    copy.write_bytes(SOURCE.read_bytes())
    done = subprocess.run(
        [sys.executable, "-IS", str(copy), "on", "18011", "18111"],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert (done.returncode, done.stderr) == (1, "limn-tailnet: run it through sudo\n")


def test_the_file_stands_alone() -> None:
    """Root runs this one file with the system Python in isolated mode, so it imports nothing but the standard library."""
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    imported |= {node.module or "." for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert {name.partition(".")[0] for name in imported} <= sys.stdlib_module_names | {"__future__"}
    assert SOURCE.read_text(encoding="utf-8").startswith("#!/usr/bin/python3 -IS\n")
