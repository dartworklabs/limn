"""Whether a home may start: its folder, its people and its way in, each refused with what to do about it."""

import os
import stat
from dataclasses import dataclass
from pathlib import Path

from limn.home.access_application import LOOPBACK
from limn.home.launch_service import SOCKET_PATH_MAX, Folders
from limn.home.peer_service import can_tell
from limn.home.rules import ID_MAX
from limn.platform.files import FolderHold, HeldElsewhere, hold_exclusively
from limn.runtime.config import AccessOptions
from limn.runtime.paths import ACCESS_FILE, PEOPLE_FILE
from limn.runtime.startup import StartupRefused
from limn.security.access_store import read_access
from limn.security.people_store import PeopleUnreadable, load_people

LOCK = ".home.lock"


@dataclass(frozen=True)
class Opened:
    """A home's folders, held by this process alone."""

    folders: Folders
    hold: FolderHold


def run_folder(name: str, data: Path) -> Path:
    """Where the home's sockets go: the login's runtime folder, which the system empties, or a folder of the home's."""
    root = os.environ.get("XDG_RUNTIME_DIR") or ""
    return Path(root) / "limn" / name if root.startswith("/") and Path(root).is_dir() else data / "run"


def _private(folder: Path) -> StartupRefused | None:
    """Make folder this account's alone, or refuse."""
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        found = folder.lstat()
        if not stat.S_ISDIR(found.st_mode) or found.st_uid != os.getuid():
            return StartupRefused("limn home: %s is not a folder of this account" % folder)
        folder.chmod(0o700)
    except OSError as error:
        return StartupRefused("limn home: cannot use %s: %s" % (folder, error.strerror or error))
    return None


def way_refused(options: AccessOptions) -> StartupRefused | None:
    """Why the home may not listen with these access options. Its port is open to every account of this machine, so a
    connection's headers are believed only where the kernel says who opened it, or a listed proxy did."""
    if options.auth == "trusted-proxy":
        return None
    if options.bind not in (LOOPBACK, "localhost"):
        return StartupRefused("limn home: --bind %s needs --auth trusted-proxy" % options.bind)
    if options.auth == "tailscale" and not can_tell():
        return StartupRefused(
            "limn home: this system does not say which account opened a connection, so a request from tailscale serve "
            "cannot be told from another account's. Put an authenticating proxy in front (--auth trusted-proxy), or "
            "use --auth local on a computer of your own"
        )
    return None


def people_refused(name: str, data: Path) -> StartupRefused | None:
    """Why the home's people are not ready: it lets in who is on its list and nobody else, so it needs one, with an
    owner."""
    again = "run: limn home init %s" % name
    access = data / "access"
    flag = read_access(access / ACCESS_FILE)
    if flag.managed != "managed":
        why = flag.reason or "it does not say that the list of people decides"
        return StartupRefused("limn home: cannot use %s: %s - %s" % (access / ACCESS_FILE, why, again))
    match load_people(access / PEOPLE_FILE):
        case PeopleUnreadable(reason=reason):
            return StartupRefused("limn home: %s" % reason)
        case list() as rows:
            if any(row.get("role") == "owner" for row in rows):
                return None
            return StartupRefused("limn home: nobody in %s is an owner - %s" % (access / PEOPLE_FILE, again))


def open_home(name: str, data: Path, options: AccessOptions) -> Opened | StartupRefused:
    """The home's folders for this run, once everything above is right and no other process serves the home."""
    if (refused := way_refused(options)) is not None:
        return refused
    if not (data / "access").is_dir():
        return StartupRefused("limn home: %s is no home yet - run: limn home init %s" % (data, name))
    run = run_folder(name, data)
    if len(os.fsencode(run)) + ID_MAX + len("/.sock") > SOCKET_PATH_MAX:
        return StartupRefused("limn home: the path of %s is too long for a socket" % run)
    for folder in (data, data / "papers", data / "access", run):
        if (refused := _private(folder)) is not None:
            return refused
    if (refused := people_refused(name, data)) is not None:
        return refused
    try:
        held = hold_exclusively(data / LOCK)
    except OSError as error:
        return StartupRefused("limn home: cannot use %s: %s" % (data, error.strerror or error))
    match held:
        case FolderHold() as hold:
            return Opened(Folders(data, run), hold)
        case HeldElsewhere():
            return StartupRefused("limn home: another process serves the home in %s (it holds %s)" % (data, LOCK))
