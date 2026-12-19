"""A short-lived version probe has no stored document authority."""

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from limn.platform import readiness


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    """A private user runtime, independent of the host's systemd session."""
    root = tmp_path.resolve() / "runtime"
    root.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(root))
    return root


def proof():
    return readiness.proof_for("paper", os.getpid(), 8123)


def test_proof_bound_to_instance_run_and_port(runtime):
    listener = readiness.start_readiness("paper", 8123)
    other = readiness.start_readiness("other", 8123)
    assert not other.verify(proof())
    assert not listener.verify(readiness.proof_for("paper", os.getpid() + 1, 8123))
    assert not listener.verify(readiness.proof_for("paper", os.getpid(), 8124))
    assert listener.verify(proof())
    assert listener.verify(proof())
    before = proof()
    listener.close()
    listener.close()
    assert not listener.verify(before)
    with pytest.raises(FileNotFoundError):
        proof()
    assert other.verify(readiness.proof_for("other", os.getpid(), 8123))
    other.close()


def test_concurrent_attempts_consume_one_proof_once(runtime):
    listener = readiness.start_readiness("paper", 8123)
    value = proof()
    assert not any(listener.verify(bad) for bad in ("", " ", value + " ", value.upper(), "x" * 4096, "한글"))
    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(listener.verify, [value] * 24)) == 1
    listener.close()


def test_restart_invalidates_previous_proofs_and_preserves_new_file(runtime):
    old = readiness.start_readiness("paper", 8123)
    value = proof()
    new = readiness.start_readiness("paper", 8123)
    assert not new.verify(value)
    old.close()
    assert new.verify(proof())
    new.close()


def test_expiry_and_future_timestamps(runtime, monkeypatch):
    clock = [10]
    monkeypatch.setattr(readiness, "monotonic", lambda: clock[0])
    listener = readiness.start_readiness("paper", 8123)
    value = proof()
    clock[0] = 9
    assert not listener.verify(value)
    clock[0] = 30
    assert not listener.verify(value)
    assert listener.verify(proof())
    listener.close()


def test_unsafe_storage_is_rejected(runtime, tmp_path, monkeypatch):
    folder = runtime / "limn-readiness"
    runtime.chmod(0o755)
    with pytest.raises(ValueError):
        readiness.start_readiness("paper", 8123)
    runtime.chmod(0o700)
    folder.symlink_to(tmp_path)
    with pytest.raises((ValueError, OSError)):
        readiness.start_readiness("paper", 8123)
    folder.unlink()
    folder.mkdir(mode=0o700)
    path = folder / "paper"
    outside = tmp_path / "ordinary"
    outside.write_bytes(b"x" * 32)
    outside.chmod(0o600)
    for link in (Path.symlink_to, Path.hardlink_to):
        link(path, outside)
        with pytest.raises((ValueError, OSError)):
            readiness.start_readiness("paper", 8123)
        with pytest.raises((ValueError, OSError)):
            proof()
        path.unlink()
    assert outside.read_bytes() == b"x" * 32
    listener = readiness.start_readiness("paper", 8123)
    assert path.stat().st_mode & 0o777 == 0o600
    path.chmod(0o644)
    with pytest.raises(ValueError):
        proof()
    path.chmod(0o600)
    path.write_bytes(b"x" * 31)
    with pytest.raises(ValueError):
        proof()
    listener.close()
    for bad in ("", "../outside", ".bad", "a/b", "serve", "UPPER"):
        with pytest.raises(ValueError):
            readiness.start_readiness(bad, 8123)
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    with pytest.raises(ValueError):
        readiness.start_readiness("paper", 8123)


def test_parallel_services_do_not_clobber_each_other(runtime):
    names = [f"paper-{i}" for i in range(24)]

    def check(name):
        listener = readiness.start_readiness(name, 8123)
        try:
            return listener.verify(readiness.proof_for(name, os.getpid(), 8123))
        finally:
            listener.close()

    with ThreadPoolExecutor(12) as pool:
        assert all(pool.map(check, names))
    assert not list((runtime / "limn-readiness").iterdir())
