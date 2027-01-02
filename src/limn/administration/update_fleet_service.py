"""Inspect and restart a single account's generated Limn units, including during offline recovery."""

import http.client
import os
import re
import stat
import subprocess
import time
from collections.abc import Callable, Collection
from contextlib import closing, suppress
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from .update_artifacts_parse import matches_version
from .update_signal_parse import Busy, Idle, InvalidSignal, Recent, StaleSignal, parse_signal
from .update_systemd_service import systemctl

_MAX_VERSION_BYTES = 512
_RESTART_SECONDS = 120  # how long systemd may take to stop one instance and start it again
_FIELDS = ("Id", "LoadState", "ActiveState", "SubState", "MainPID", "Job", "StatusText", "FragmentPath")


class FleetDeferred(RuntimeError):
    """Ordinary activity postponed an update. A scheduled check may retry on its next tick."""

    def __init__(self, message: str, retry: int = 0) -> None:
        """Carry a lower bound for the delay, without sharing any instance name."""
        super().__init__(message)
        self.retry: int = retry


def activity_seconds() -> int:
    """Use the server's integer monotonic ticks for comparing activity timestamps across processes."""
    return int(time.monotonic())


def _unit(name: str) -> str:
    """Accept only instance names allowed by instances.sh, including for persisted recovery targets."""
    if name == "serve" or not re.fullmatch("[a-z0-9][a-z0-9-]{0,241}", name):
        raise RuntimeError("unrecognized Limn instance name")
    return f"limn@{name}.service"


def _names(once: bool = False) -> list[str]:
    """Include failed and transitioning units, even if their configuration has gone missing."""
    listing = ("list-units", "--all", "--plain", "--full", "--no-legend", "--no-pager", "limn@*.service")
    output = systemctl(*listing, once=once)
    names: set[str] = set()
    for line in output.splitlines():
        words = line.split(maxsplit=1)
        if not words:
            continue
        name = words[0].removeprefix("limn@").removesuffix(".service")
        if _unit(name) != words[0] or name in names:
            raise RuntimeError("unrecognized systemd unit listing")
        names.add(name)
    return sorted(names)


def _show(name: str, once: bool = False) -> dict[str, str]:
    """Read one complete snapshot, rejecting ambiguous output or an alias to a different unit. Job is the number of what
    systemd still has to do for the unit, "" when that is nothing and also when this systemd prints no such line: an
    updater that refused every status for it could not be replaced by an update."""
    unit = _unit(name)
    result: dict[str, str] = {}
    output = systemctl("show", "--all", "--no-pager", "--property=" + ",".join(_FIELDS), unit, once=once)
    for line in output.splitlines():
        key, sep, value = line.partition("=")
        if not sep or key in result or key not in _FIELDS:
            raise RuntimeError(f"{name}: malformed systemd status")
        result[key] = value
    result.setdefault("Job", "")
    if result.keys() != set(_FIELDS) or result["Id"] != unit or result["LoadState"] != "loaded":
        raise RuntimeError(f"{name}: cannot confirm loaded unit")
    if not re.fullmatch("[0-9]{1,10}", result["MainPID"]):
        raise RuntimeError(f"{name}: unknown MainPID")
    return result


def _managed(name: str, fragment: str) -> None:
    """Restrict restart and probing to the account's generated template and configured names."""
    xdg = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    template = Path(os.environ.get("LIMN_USER_UNIT_DIR") or xdg / "systemd/user") / "limn@.service"
    config = Path(os.environ.get("LIMN_CONFIG_DIR") or xdg / "limn") / f"{name}.env"
    try:
        if fragment == str(template):
            unit_info = template.lstat()
            conf_info = config.stat()  # Instance configs can be links to an operator's source directory.
            if (
                stat.S_ISREG(unit_info.st_mode)
                and stat.S_ISREG(conf_info.st_mode)
                and unit_info.st_uid == conf_info.st_uid == os.getuid()
                and os.access(config, os.R_OK)
            ):
                with template.open("rb") as file:
                    if file.readline(128).startswith(b"# limn:generated"):
                        return
    except OSError:
        pass
    raise RuntimeError(f"{name}: missing config or unmanaged unit")


def _running(name: str, props: dict[str, str]) -> int:
    """Require a running main process and recheck the unit before probing its version."""
    pid = int(props["MainPID"])
    if props["ActiveState"] != "active" or props["SubState"] != "running" or not pid:
        raise RuntimeError(f"{name}: unit failed or is not running")
    _managed(name, props["FragmentPath"])
    return pid


@dataclass(frozen=True)
class ManualWindow:
    """Discount only previously checked activity from this process, never in-flight work."""

    name: str
    pid: int
    cutoff: int


def _idle_pid(name: str, props: dict[str, str], version: str | None, window: ManualWindow | None = None) -> int:
    """Refuse recent use and unknown activity, including when the installer has replaced the CLI. version is None once it
    has: every process had told of itself before, so one that has not said a word was started since, and that is use."""
    pid = _running(name, props)
    signal = parse_signal(props["StatusText"], pid=pid, now=activity_seconds())
    match signal:
        case InvalidSignal() if version is None and not props["StatusText"]:
            raise FleetDeferred(f"{name}: started just now", 900)
        case InvalidSignal():
            raise RuntimeError(f"{name}: missing or invalid activity signal")
        case StaleSignal():
            raise RuntimeError(f"{name}: stale activity signal")
        case Idle(running) | Busy(running) | Recent(running) if version is not None and running != version:
            raise RuntimeError(f"{name}: running version differs from installation")
        case Busy():
            raise FleetDeferred(f"{name}: busy")
        case Recent(_, last_use):
            if window and name == window.name and pid == window.pid and last_use <= window.cutoff:
                return pid
            raise FleetDeferred(f"{name}: used in the last 15 minutes", max(1, last_use + 900 - activity_seconds()))
        case Idle():
            return pid


def _stopped(props: dict[str, str]) -> bool:
    """Whether a person has stopped the unit, or nobody has started it. One that broke down is not in this state."""
    return (props["ActiveState"], props["SubState"], props["MainPID"]) == ("inactive", "dead", "0")


def _snapshot(
    version: str | None,
    window: ManualWindow | None = None,
    *,
    known: Collection[str] | None = None,
    preview: bool = False,
    once: bool = False,
) -> dict[str, int]:
    """Only a confirmed stopped instance can be left out of the shared installation check. An instance that is not among
    the known ones postpones the update, in whatever state it is: somebody has just started it."""
    result: dict[str, int] = {}
    for name in _names(once):
        props = _show(name, once)
        if _stopped(props):
            continue
        if known is not None and name not in known:
            raise FleetDeferred(f"{name}: started just now", 900)
        result[name] = _running(name, props) if preview else _idle_pid(name, props, version, window)
    return result


def running_fleet(once: bool = False) -> dict[str, int]:
    """Count the processes requiring consent, even if some are currently busy. once is for a request the settings dialog
    waits for: a connection that systemd drops is told at once and not asked for again."""
    return _snapshot(None, preview=True, once=once)


def idle_fleet(version: str, window: ManualWindow | None = None) -> dict[str, int]:
    """Return all active names and PIDs or raise RuntimeError if any service cannot be safely replaced."""
    return _snapshot(version, window)


def still_idle(names: Collection[str], window: ManualWindow | None = None) -> dict[str, int]:
    """The PIDs of the same instances once another release is installed. RuntimeError when one of them cannot be safely
    replaced or is gone, FleetDeferred when somebody uses one or has started another."""
    fleet = _snapshot(None, window, known=names)
    if fleet.keys() != set(names):
        raise RuntimeError("active Limn instances changed during installation")
    return fleet


def _tells(props: dict[str, str], version: str) -> bool:
    """Whether the unit's process has named this version itself. systemd keeps its words until it ends, so their age does
    not matter."""
    signal = parse_signal(props["StatusText"], pid=int(props["MainPID"]), now=activity_seconds())
    match signal:
        case Idle(running) | Busy(running) | Recent(running) | StaleSignal(running):
            return running == version
        case InvalidSignal():
            return False


def _at_rest(name: str) -> dict[str, str]:
    """The unit's status once systemd has no job left for it and does not stop it any more, so that a `limn stop` under way
    has ended. RuntimeError when that takes longer than _RESTART_SECONDS."""
    deadline = time.monotonic() + _RESTART_SECONDS
    while (props := _show(name))["Job"] or props["ActiveState"] == "deactivating":
        if time.monotonic() >= deadline:
            raise RuntimeError(f"{name}: systemd did not finish its job in {_RESTART_SECONDS} s")
        time.sleep(1)
    return props


def _restarted(name: str, previous_pid: int) -> bool:
    """Whether the unit runs a process other than previous_pid, once systemd has no job left for it and it is between two
    states no more: a restart whose answer was lost was taken after all. One job lasts from the stop to the start, also
    while the unit is inactive between them. RuntimeError when that takes longer than _RESTART_SECONDS: the restart was
    taken, and is not to be asked for again."""
    deadline = time.monotonic() + _RESTART_SECONDS
    while (props := _show(name))["Job"] or props["ActiveState"] in ("activating", "deactivating"):
        if time.monotonic() >= deadline:
            raise RuntimeError(f"{name}: systemd did not finish its restart in {_RESTART_SECONDS} s")
        time.sleep(1)
    return props["ActiveState"] == "active" and int(props["MainPID"]) not in (0, previous_pid)


def _ready(name: str, pid: int, version: str, binary: Path) -> bool:
    """Ask the installed manager to authenticate locally, discarding all output including diagnostics."""
    try:
        result = subprocess.run(
            [binary, "_auto-ready", name, str(pid), version],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=12,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError(f"{name}: cannot run local readiness check") from None
    if result.returncode == 3:
        raise RuntimeError(f"{name}: local readiness check refused (HTTP 401)")
    if result.returncode == 4:
        raise RuntimeError(f"{name}: its manuscript folder is gone, so its server would not start again")
    return result.returncode == 0


def preflight_fleet(fleet: dict[str, int], version: str, *, binary: Path) -> None:
    """Require a working readiness check for every potential rollback target before installing."""
    for name, pid in fleet.items():
        if not _ready(name, pid, version, binary):
            raise RuntimeError(f"{name}: cannot confirm local readiness for {version}")


def _certify(name: str, version: str, previous_pid: int, binary: Path) -> None:
    """Wait for the new PID's first heartbeat and HTTP 200, then ensure that same process survived."""
    wait = os.environ.get("LIMN_WAIT", "240")
    deadline = time.monotonic() + (int(wait) if re.fullmatch("[1-9][0-9]{0,3}", wait) else 240)
    while True:
        props = _show(name)
        pid = _running(name, props)
        if pid == previous_pid:
            raise RuntimeError(f"{name}: restart did not replace the process")
        signal = parse_signal(props["StatusText"], pid=pid, now=activity_seconds())
        match signal:
            case Idle(running) | Recent(running) | Busy(running):
                if running != version:
                    raise RuntimeError(f"{name}: wrong version after restart")
                if _ready(name, pid, version, binary):
                    if _running(name, _show(name)) != pid:
                        raise RuntimeError(f"{name}: process changed during readiness check")
                    return
            case InvalidSignal() | StaleSignal():
                pass  # A Type=simple service can take a full manuscript build to reach its first sample.
        if time.monotonic() + 1 >= deadline:
            raise RuntimeError(f"{name}: no fresh activity signal or local HTTP 200 after restart")
        time.sleep(1)


def _refuse_broken(names: list[str]) -> None:
    """RuntimeError when systemd has given one of these up, or is about to start it again, after a failure of its own. A
    unit that a person stopped or restarts is not in such a state."""
    for name in names:
        props = _show(name)
        if props["ActiveState"] == "failed" or props["SubState"].startswith("auto-restart"):
            raise RuntimeError(f"{name}: ended with a failure after its restart")


def _replace(verb: str, name: str, version: str, pid: int, binary: Path) -> None:
    """Have systemd put a process of what is installed in the place of pid, and certify it."""
    systemctl(verb, _unit(name), timeout=_RESTART_SECONDS, landed=partial(_restarted, name, pid))
    _certify(name, version, pid, binary)


def restart_fleet(
    names: list[str], version: str, *, binary: Path, recovery: bool = False, window: ManualWindow | None = None
) -> None:
    """Restart only recorded targets. Recovery also attempts failed targets and reports all failures together.
    FleetDeferred when a target is in use: those before it run version then, it and those after it were not restarted.
    When one of those before it has broken down since, that is a failure of version, whoever uses the others."""
    if len({_unit(name) for name in names}) != len(names):
        raise RuntimeError("duplicate Limn restart target")
    before = {} if recovery else still_idle(names, window)
    done: list[str] = []
    failures: list[str] = []
    for name in names:
        try:
            props = _show(name)
            if recovery:
                _managed(name, props["FragmentPath"])
            elif _idle_pid(name, props, None, window) != before[name]:
                raise RuntimeError(f"{name}: process changed during installation")
            _replace("restart" if recovery else "try-restart", name, version, int(props["MainPID"]), binary)
            done.append(name)
        except FleetDeferred:
            _refuse_broken(done)
            raise
        except RuntimeError as error:
            if not recovery:
                raise RuntimeError(f"restart of {name} failed: {error}") from None
            failures.append(f"{name} ({error})")
    if failures:
        raise RuntimeError("recovery failed for " + ", ".join(failures))


def _start_again(name: str) -> None:
    """Start an instance that broke down and is not the update's own: somebody started it while uv replaced the package,
    and there was nothing to run. Whether it answers now is for the next check, which looks at every instance."""
    with suppress(RuntimeError):
        _managed(name, _show(name)["FragmentPath"])
        systemctl("restart", _unit(name), timeout=_RESTART_SECONDS)


def _stopped_meanwhile(name: str) -> bool:
    """Whether a person has stopped the instance while it was brought back. False when systemd does not say."""
    try:
        return _stopped(_at_rest(name))
    except RuntimeError:
        return False


def return_fleet(
    names: list[str], version: str, *, binary: Path, begun: tuple[str, ...], begin: Callable[[str], None]
) -> None:
    """Bring back to version what a postponed update has put on another one, and leave the rest alone: somebody may be
    using it. It looks at every target on record and at every instance that came up since. What a person has stopped
    stays stopped.

    begin is told of each server before it is restarted, and begun is what an earlier run was told. Such a server has to
    answer on version before this returns, also when it runs that already: the earlier run may have ended before it saw an
    answer, or after it saw a refusal. All failures are reported together."""
    failures: list[str] = []
    for name in dict.fromkeys([*names, *begun, *_names()]):
        try:
            props = _at_rest(name)
            pid = int(props["MainPID"])
            if _stopped(props):
                continue
            if not pid and name not in names and name not in begun:
                _start_again(name)
            elif not pid or not _tells(props, version):
                _managed(name, props["FragmentPath"])
                begin(name)
                _replace("try-restart" if pid else "restart", name, version, pid, binary)
            elif name in begun:
                _certify(name, version, 0, binary)
        except RuntimeError as error:
            if not _stopped_meanwhile(name):
                failures.append(f"{name} ({error})")
    if failures:
        raise RuntimeError("recovery failed for " + ", ".join(failures))


def _peer_is_main(pid: int, port: int, client_port: int) -> bool:
    """Match this accepted IPv4 connection to a socket held by MainPID before requesting a proof."""
    server, client = f"0100007F:{port:04X}", f"0100007F:{client_port:04X}"
    with Path("/proc/net/tcp").open(encoding="ascii") as table:
        for row in table:
            cells = row.split()
            if len(cells) < 10 or cells[1:4] != [server, client, "01"] or cells[7] != str(os.getuid()):
                continue
            for fd in Path(f"/proc/{pid}/fd").iterdir():
                try:
                    if os.readlink(fd) == f"socket:[{cells[9]}]":
                        return True
                except FileNotFoundError:
                    continue
    return False


def _client_port(get_address: Callable[[], object]) -> int:
    """Accept only the expected IPv4 loopback address shape returned by getsockname()."""
    match get_address():
        case ("127.0.0.1", int() as port):
            return port
        case object():
            return 0


def probe_main(name: str, pid: int, port: int, version: str, proof_for: Callable[[str, int, int], str]) -> int:
    """Return a shell exit code for the manager's local check, with no redirects or proxy configuration."""
    try:
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as connection:
            connection.connect()
            if connection.sock is None:
                return 1
            client_port = _client_port(connection.sock.getsockname)
            if not client_port:
                return 1
            deadline = time.monotonic() + 1
            while not _peer_is_main(pid, port, client_port):
                if time.monotonic() >= deadline:
                    return 1
                time.sleep(0.025)  # /proc exposes the accepted socket only after accept() has completed.
            headers = {"X-Limn-Readiness": proof_for(name, pid, port)}
            connection.request("GET", "/api/version", headers=headers)
            with connection.getresponse() as response:
                if response.status == 401:
                    return 3
                if response.status != 200:
                    return 1
                if response.length is not None and response.length > _MAX_VERSION_BYTES:
                    return 1
                body = response.read(_MAX_VERSION_BYTES + 1)
                if response.length or len(body) > _MAX_VERSION_BYTES:
                    return 1
                return 0 if matches_version(body, version) else 1
    except (OSError, ValueError, http.client.HTTPException):
        return 1
