"""Per-process proofs for a managed listener's local version check, independent of agent credentials."""

import fcntl
import hmac
import os
import re
import secrets
import stat
import threading
from collections.abc import Generator
from contextlib import contextmanager, suppress
from pathlib import Path
from time import monotonic, sleep
from typing import final

_WINDOW = 10
_KEY_BYTES = 32
_FORMAT = re.compile(r"([0-9]{1,16})\.([a-f0-9]{32})\.([a-f0-9]{64})")


def _check(info: os.stat_result, *, directory: bool) -> None:
    expected = stat.S_IFDIR | 0o700 if directory else stat.S_IFREG | 0o600
    if info.st_uid != os.getuid() or info.st_mode != expected or (not directory and info.st_nlink != 1):
        raise ValueError("unsafe service readiness storage")


@contextmanager
def _folder(name: str, *, create: bool = False) -> Generator[int, None, None]:
    """Pin the runtime directory and serialize publication with cleanup by an older process."""
    root = Path(os.environ.get("XDG_RUNTIME_DIR", ""))
    if not root.is_absolute() or root.resolve() != root:
        raise ValueError("expected a private XDG_RUNTIME_DIR")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name) or name == "serve":
        raise ValueError("invalid service name")
    flags = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
    parent = os.open(root, flags)
    try:
        _check(os.fstat(parent), directory=True)
        if create:
            with suppress(FileExistsError):
                os.mkdir("limn-readiness", 0o700, dir_fd=parent)
        folder = os.open("limn-readiness", flags, dir_fd=parent)
    finally:
        os.close(parent)
    try:
        _check(os.fstat(folder), directory=True)
        # A login may start many units together. A stuck lock cannot stall a listener indefinitely.
        for attempt in range(51):
            try:
                fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if attempt == 50:
                    raise
                sleep(0.01)
        yield folder
    finally:
        os.close(folder)


def _existing(folder: int, name: str) -> os.stat_result | None:
    try:
        info = os.stat(name, dir_fd=folder, follow_symlinks=False)
    except FileNotFoundError:
        return None
    _check(info, directory=False)
    return info


def _sign(key: bytes, name: str, pid: int, port: int, stamp: str, nonce: str) -> str:
    message = f"GET /api/version\n{name}\n{pid}\n{port}\n{stamp}\n{nonce}"
    return hmac.digest(key, message.encode("ascii"), "sha256").hex()


def proof_for(name: str, pid: int, port: int) -> str:
    """Create a single request header after the updater has verified the connected peer."""
    with _folder(name) as folder:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        with os.fdopen(fd, "rb") as stream:
            _check(os.fstat(fd), directory=False)
            key = stream.read(_KEY_BYTES + 1)
    if len(key) != _KEY_BYTES:
        raise ValueError("invalid readiness key size")
    stamp, nonce = str(int(monotonic())), secrets.token_hex(16)
    return f"{stamp}.{nonce}.{_sign(key, name, pid, port, stamp, nonce)}"


@final
class Readiness:
    """A verifier for exactly one listening process. Never creates a document principal."""

    def __init__(self, name: str, port: int, key: bytes, info: os.stat_result) -> None:
        """Retain only this run's key, file identity and bounded replay window."""
        self._name = name
        self._port = port
        self._key = key
        self._info = info
        self._used: dict[str, int] = {}
        self._lock = threading.Lock()

    def verify(self, proof: str) -> bool:
        """Admit each authenticated nonce once, without changing any files in the GET path."""
        fields = _FORMAT.fullmatch(proof)
        if not fields:
            return False
        stamp, nonce, mac = fields.groups()
        issued = int(stamp)
        with self._lock:
            now = int(monotonic())
            if not self._key or not 0 <= now - issued <= _WINDOW:
                return False
            expected = _sign(self._key, self._name, os.getpid(), self._port, stamp, nonce)
            if not hmac.compare_digest(mac, expected):
                return False
            self._used = {value: tick for value, tick in self._used.items() if now - tick <= _WINDOW}
            if nonce in self._used or len(self._used) >= 128:
                return False
            self._used[nonce] = issued
            return True

    def close(self) -> None:
        """Invalidate the verifier even when a concurrent restart has already changed the file."""
        with self._lock:
            if not self._key:
                return
            self._key = b""
        try:
            with _folder(self._name) as folder:
                info = _existing(folder, self._name)
                if info is not None and os.path.samestat(info, self._info):
                    os.unlink(self._name, dir_fd=folder)
        except (OSError, ValueError):
            # Never unlink uncertain state. The next run rotates the key before accepting a check.
            pass


def start_readiness(name: str, port: int) -> Readiness:
    """Publish a fresh key atomically. Refuse unsafe old entries even on restart."""
    key = secrets.token_bytes(_KEY_BYTES)
    with _folder(name, create=True) as folder:
        _existing(folder, name)
        temp = "." + secrets.token_hex(16)
        fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=folder)
        try:
            with os.fdopen(fd, "wb") as stream:
                info = os.fstat(fd)
                _check(info, directory=False)
                stream.write(key)
            os.replace(temp, name, src_dir_fd=folder, dst_dir_fd=folder)
        except BaseException:
            os.unlink(temp, dir_fd=folder)
            raise
    return Readiness(name, port, key, info)
