"""Opt-in systemd user timer and an offline recovery entry independent of the installed CLI."""

import io
import os
import shutil
import subprocess
import sys
import time
import zipfile
from collections.abc import Sequence
from pathlib import Path

from .update_artifacts_parse import REPOSITORY
from .update_artifacts_service import latest_version, verify_installed
from .update_fleet_service import FleetDeferred, idle_fleet, preflight_fleet
from .update_journal_parse import read_pending, version_key
from .update_journal_store import UpdateInProgress, account_lock, owned, private_dir, read, state_dir, user_units, write
from .update_systemd_service import reload_units
from .update_transaction_service import Tools, cause, recover, repair_steps, run_update

SERVICE = "limn-auto-update.service"
TIMER = "limn-auto-update.timer"
RECOVERY = "limn-update-recovery.service"
RECOVER_ONLY = "LIMN_RECOVER_ONLY"  # set by that unit: look for no release
MARKER = "# limn:generated account updater\n"
HELP = """usage: limn auto-update {enable|disable|check|status|allow-viewer|deny-viewer}

  enable   Check official stable releases hourly for this Linux user.
  disable  Stop future checks without interrupting an update in progress.
  check    Report the latest release and any reason to wait, without installing.
  status   Show the schedule, installed version and last outcome.
  allow-viewer INSTANCE PROVIDER LOGIN [LOGIN ...]
           Replace the list of owners who can approve updates in Settings (tailscale, trusted-proxy or local).
  deny-viewer
           Remove the viewer installation grant for this account.

Updates wait until all managed instances have been idle for 15 minutes.
Use journalctl --user -u limn-auto-update.service for details.
"""


def _quoted(value: str) -> str:
    # Directives expand specifiers even inside quotes. Never interpolate shell text.
    if any(ord(c) < 32 for c in value):
        raise ValueError("invalid systemd path")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'


def _command(program: Path, *args: str | Path) -> str:
    """A command line for ExecStart=. systemd expands $ in the arguments, where it is doubled, but takes the program's own path
    as it is, and starts none whose path has a quote or a backslash (ValueError)."""
    path = str(program)
    if not {'"', "'", "\\"}.isdisjoint(path):
        raise ValueError(f"systemd cannot start a program whose path has a quote or a backslash: {path}")
    return " ".join([_quoted(path), *(_quoted(str(arg).replace("$", "$$")) for arg in args)])


def _units(tools: Tools, state: Path) -> dict[str, str]:
    paths = dict.fromkeys([str(tools.limn.parent), str(tools.uv.parent), "/usr/local/bin", "/usr/bin", "/bin"])
    env = {"PATH": ":".join(paths), "GIT_TERMINAL_PROMPT": "0"}
    for key in (
        "XDG_CONFIG_HOME",
        "XDG_STATE_HOME",
        "XDG_DATA_HOME",
        "UV_TOOL_DIR",
        "UV_TOOL_BIN_DIR",
        "LIMN_CONFIG_DIR",
        "LIMN_USER_UNIT_DIR",
    ):
        if os.environ.get(key):
            env[key] = os.environ[key]
    lines = "".join("Environment=" + _quoted(k + "=" + v) + "\n" for k, v in env.items())
    command = _command(tools.python, "-I", state / "runner.pyz", tools.limn, tools.uv)
    return {
        SERVICE: MARKER
        + """[Unit]
Description=Check for a stable Limn release and recover interrupted updates

[Service]
Type=oneshot
UMask=0077
NoNewPrivileges=true
TimeoutStartSec=infinity
"""
        + lines
        + "ExecStart="
        + command
        + "\n",
        TIMER: MARKER
        + """[Unit]
Description=Check Limn for updates hourly

[Timer]
OnCalendar=hourly
RandomizedDelaySec=5min
Persistent=true

[Install]
WantedBy=timers.target
""",
    }


def recovery_unit(tools: Tools, state: Path) -> str:
    """Finish an interrupted replacement as soon as this account's systemd is up. The timer comes by up to an hour later, and
    until then no server starts when the machine went off between the old package and the new one."""
    service = _units(tools, state)[SERVICE].replace(
        "Description=Check for a stable Limn release and recover interrupted updates\n",
        "Description=Finish a Limn update that was cut off\n"
        # Taken as it is, without quotes, but for its specifiers.
        f"ConditionPathExists={str(state / 'pending.json').replace('%', '%%')}\n",
    )
    # Said in the environment, which the program of an older release, put back beside this unit, passes over.
    service = service.replace("ExecStart=", f"Environment={RECOVER_ONLY}=1\nExecStart=", 1)
    return service + "\n[Install]\nWantedBy=default.target\n"


def _install_recovery(tools: Tools, state: Path) -> None:
    """Have systemd run the recovery at its start. Also for an account that turned the timer on with a release before this."""
    path, unit = user_units() / RECOVERY, recovery_unit(tools, state)
    if owned(path):
        if not read(path).startswith(MARKER):
            raise RuntimeError(f"{path} was not generated by Limn")
        if read(path) == unit and os.path.lexists(path.parent / "default.target.wants" / RECOVERY):
            return
    path.parent.mkdir(parents=True, exist_ok=True)
    write(path, unit)
    reload_units()
    _systemctl("enable", RECOVERY)


def viewer_unit(tools: Tools, state: Path) -> str:
    """Reuse the timer environment but never let the caller choose the service command."""
    prefix = _units(tools, state)[SERVICE].rsplit("\nExecStart=", 1)[0] + "\n"
    return prefix + f"ExecStart={_command(tools.limn)} auto-update _viewer\n"


def viewer_systemctl(*args: str) -> str:
    """Run a viewer update unit operation in the caller's account."""
    return _systemctl(*args)


def _validate_units() -> None:
    for name in (SERVICE, TIMER, RECOVERY):
        path = user_units() / name
        if owned(path) and not read(path).startswith(MARKER):
            raise RuntimeError(f"{path} was not generated by Limn")


def _systemctl(*args: str) -> str:
    return subprocess.run(
        ["systemctl", "--user", *args], capture_output=True, text=True, check=True, timeout=30
    ).stdout.strip()


def _tools(binary: Path) -> Tools:
    uv = shutil.which("uv")
    if not uv:
        raise RuntimeError("uv is required for automatic updates")
    root = subprocess.run([uv, "tool", "dir"], check=True, timeout=15, capture_output=True, text=True).stdout.strip()
    python = Path(sys.executable).resolve(strict=True)
    tool = Path(root).resolve() / "dartwork-limn"
    if (
        Path(sys.prefix).resolve() != tool
        or binary.resolve(strict=True) != tool / "bin" / "limn"
        or python.is_relative_to(tool)
    ):
        raise RuntimeError("automatic updates require the official uv tool installation")
    return Tools(Path(uv).absolute(), binary, python)


def write_runner(state: Path) -> None:
    """Keep a self-contained previous-release recovery program outside the replaced environment."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("__main__.py", "from updater.update_schedule_service import scheduled\nscheduled()\n")
        archive.writestr("updater/__init__.py", "")
        for path in sorted(Path(__file__).parent.glob("update_*.py")):
            archive.write(path, "updater/" + path.name)
    write(state / "runner.pyz", buf.getvalue())


def scheduled() -> None:
    """Run from the independent archive even when a previous swap removed the limn executable."""
    binary, uv = map(Path, sys.argv[1:])
    state = state_dir()
    try:
        with account_lock(state):
            if owned(state / "pending.json"):
                recover(state, Tools(uv, binary, Path(sys.executable)))
                print(read(state / "last"))
                return
    except UpdateInProgress as busy:
        print(f"{busy}; the next check comes within an hour")  # a person's own update is no failure of this one
        return
    except RuntimeError as error:
        raise SystemExit(f"limn: {error}") from None
    if os.environ.get(RECOVER_ONLY):  # the timer's check was first, and has finished the update
        return
    try:
        os.execv(binary, [str(binary), "auto-update", "_run"])
    except OSError as error:
        again = f"uv tool install --force git+{REPOSITORY}"
        raise SystemExit(f"limn: {binary} does not run ({error.strerror}); install Limn again: {again}") from None


def _enable(state: Path, tools: Tools, version: str) -> None:
    if owned(state / "pending.json"):
        raise RuntimeError("resolve the pending update before enabling a new timer")
    verify_installed(version, state, tools.limn.resolve(strict=True))
    _validate_units()
    user_units().mkdir(parents=True, exist_ok=True)
    write_runner(state)
    for name, content in _units(tools, state).items():
        write(user_units() / name, content)
    _install_recovery(tools, state)
    reload_units()
    _systemctl("enable", "--now", TIMER)
    print("Automatic updates enabled for this account. Checks run hourly after 15 minutes of inactivity.")


def _status(state: Path, version: str) -> None:
    print("Installed:", version)
    if not owned(user_units() / TIMER):
        print("Automatic updates disabled")
    else:
        print(_systemctl("show", TIMER, "-p", "UnitFileState", "-p", "ActiveState", "-p", "NextElapseUSecRealtime"))
    if state.exists():
        private_dir(state)
        if owned(state / "pending.json"):
            pending = read_pending(read(state / "pending.json"))
            print(
                f"Update {pending.previous} to {pending.candidate}: {pending.phase}. Check journalctl --user -u",
                SERVICE,
            )
            if pending.phase == "failed":
                print(repair_steps(state, pending).capitalize())
        if blocked := read(state / "blocked"):
            print("Quarantined release:", blocked)
        print("Last check:", read(state / "last") or "none")


def _check(state: Path, tools: Tools, version: str) -> None:
    candidate = latest_version()
    print(f"Installed: {version}. Latest stable release: {candidate}.")
    if state.exists():
        private_dir(state)
        if owned(state / "pending.json"):
            raise RuntimeError("recovery pending")
        if read(state / "blocked") == candidate:
            raise RuntimeError(f"quarantined {candidate} after failed update")
    verify_installed(version, state, tools.limn.resolve(strict=True))
    try:
        names = idle_fleet(version)
        preflight_fleet(names, version, binary=tools.limn)
    except FleetDeferred as exc:
        print("Deferred:", exc)
        return
    print(
        "Update available" if version_key(candidate) > version_key(version) else "Up to date",
        f"({len(names)} active instances)",
    )


def _run(state: Path, tools: Tools, version: str) -> None:
    if _systemctl("is-enabled", TIMER) != "enabled":
        raise RuntimeError("automatic updates are disabled")
    if not owned(state / "pending.json"):
        write_runner(state)
    try:
        if not owned(state / "pending.json"):
            _install_recovery(tools, state)
        run_update(state, tools, version)
    except FleetDeferred as exc:
        write(state / "last", f"deferred: {exc}")
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as exc:
        write(state / "last", cause(exc))
        raise
    print(read(state / "last"))


def _misused(command: str, rest: Sequence[str]) -> str | None:
    """What is wrong with the words of a command line, or None. _run and _viewer are for the systemd units."""
    if command == "allow-viewer":
        return None if len(rest) >= 3 else "allow-viewer needs INSTANCE, PROVIDER and LOGIN"
    if command not in ("enable", "disable", "status", "check", "_run", "_viewer", "deny-viewer"):
        return "unknown auto-update command: %s" % command
    return "unknown argument: %s" % rest[0] if rest else None


def cmd_auto_update(args: Sequence[str], binary: Path, version: str) -> int:
    """Dispatch a single account-level operation. No command implies no action. A command line that is written wrongly
    says what is wrong and the usage on stderr, does nothing and gives 2."""
    known = ("enable", "disable", "status", "check", "allow-viewer", "deny-viewer")
    asks_help = not {"-h", "--help"}.isdisjoint(args)
    if not args or (asks_help and (args[0] in known or args[0] in ("-h", "--help"))):
        print(HELP)
        return 0
    if (wrong := _misused(args[0], args[1:])) is not None:
        print("limn: %s\n%s" % (wrong, HELP), file=sys.stderr)
        return 2
    if not sys.platform.startswith("linux"):
        raise RuntimeError("automatic updates require Linux and systemd --user")
    state = state_dir()
    action = args[0]
    if action in ("allow-viewer", "deny-viewer", "_viewer"):
        from .update_viewer_service import configure, execute

        if action == "_viewer":
            # Let the initiating response finish and the next five-second heartbeat reach systemd.
            time.sleep(6)
        with account_lock(state):
            if action == "_viewer":
                execute(state, _tools(binary), version)
            else:
                configure(state, _tools(binary) if action == "allow-viewer" else None, args[1:])
    elif action == "status":
        _status(state, version)
    elif action == "disable":
        _validate_units()
        if owned(user_units() / TIMER):
            _systemctl("disable", "--now", TIMER)
        print("Automatic updates disabled. Any running update will finish.")
    elif action == "check":
        _check(state, _tools(binary), version)
    else:
        with account_lock(state):
            tools = _tools(binary)
            if action == "enable":
                _enable(state, tools, version)
            else:
                _run(state, tools, version)
    return 0
