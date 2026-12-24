"""Private account state, durable journal writes and the lock shared with manual updates."""

import fcntl
import os
import stat
import sys
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

MAX_RECORD_BYTES = 1024 * 1024


def state_dir() -> Path:
    """Locate the account's updater separately from any manuscript state."""
    base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    if not base.is_absolute():
        raise RuntimeError("XDG_STATE_HOME must be absolute")
    return base / "limn" / "auto-update"


def user_units() -> Path:
    """Use the same unit directory as the instance manager."""
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return Path(os.environ.get("LIMN_USER_UNIT_DIR") or config / "systemd/user")


def private_dir(path: Path) -> None:
    """Create or require a real directory private to this user."""
    if path.resolve() != path.absolute():
        raise RuntimeError(f"unsafe auto-update directory: {path}")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RuntimeError(f"unsafe auto-update directory: {path}")


def owned(path: Path) -> bool:
    """Check a regular single-link file without following a final symlink."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    # Existing generated service templates respect the account's umask (often 002).
    forbidden = 0o002 if path.name == "limn@.service" else 0o022
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or info.st_mode & forbidden:
        raise RuntimeError(f"unsafe auto-update file: {path}")
    return True


def read(path: Path) -> str:
    """Read an optional small text file, refusing unsafe entries."""
    if not owned(path):
        return ""
    if path.stat().st_size > MAX_RECORD_BYTES:
        raise RuntimeError(f"oversized auto-update record: {path}")
    return path.read_text(encoding="utf-8")


def sync_dir(path: Path) -> None:
    """Make the containing directory's replace or unlink durable."""
    fd = os.open(path, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write(path: Path, value: str | bytes) -> None:
    """Publish a complete private file before the next update step."""
    owned(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            match value:
                case str():
                    f.write(value.encode())
                case bytes():
                    f.write(value)
            f.flush()
            os.fsync(f.fileno())
            os.replace(temp, path)
            sync_dir(path.parent)
        finally:
            temp.unlink(missing_ok=True)


class UpdateInProgress(RuntimeError):
    """Another updater currently holds the account lock."""


def _lock(fd: int) -> None:
    """Lock the open file or folder until it is closed. UpdateInProgress when another updater holds it, any other OSError
    when it cannot be locked at all."""
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        raise UpdateInProgress("another Limn update is running") from exc


@contextmanager
def account_lock(state: Path) -> Generator[int, None, None]:
    """Lock the stable state directory across tool replacement and manual exec."""
    private_dir(state)
    fd = os.open(state, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        _lock(fd)
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _account_lock_if_enabled() -> Generator[None, None, None]:
    """The account lock of an account that has set up automatic updates; the others get no update folder for it."""
    state = state_dir()
    if not state.exists():
        yield
        return
    with account_lock(state) as fd:
        if owned(state / "pending.json"):
            raise RuntimeError("automatic recovery pending; inspect limn auto-update status")
        os.set_inheritable(fd, True)
        yield


@contextmanager
def manual_update_lock() -> Generator[None, None, None]:
    """Keep a manual CLI exec exclusive with this account's other manual updates and with its timer. Two manual updates
    go on side by side only where the config folder cannot take a lock file (without that folder no instance is restarted)
    or its file system has no locks (a warning says so)."""
    # Not at the top: the recovery archive holds the update_* modules only, and never runs a manual update.
    from .instance_config_store import config_dir

    try:
        file = config_dir() / ".update-lock"
        fd = os.open(file, os.O_WRONLY | os.O_CREAT, 0o600)
    except OSError:
        with _account_lock_if_enabled():
            yield
        return
    try:
        try:
            _lock(fd)
        except OSError as exc:
            print(
                f"limn: warning: {file} cannot be locked, so do not run another update: {exc.strerror}", file=sys.stderr
            )
        with _account_lock_if_enabled():
            os.set_inheritable(fd, True)
            yield
    finally:
        os.close(fd)
