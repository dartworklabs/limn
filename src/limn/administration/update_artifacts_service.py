"""Stage a verified pair of local wheels without modifying the live tool or its units."""

import hashlib
import os
import stat
import subprocess
import tempfile
from http.client import HTTPException, HTTPSConnection
from pathlib import Path

from .update_artifacts_parse import (
    MAX_RELEASE_BYTES,
    REPOSITORY,
    GitInstall,
    WheelInstall,
    installed_source,
    release_version,
    stable_key,
    tag_commit,
    wheel_name,
)
from .update_journal_store import private_dir, write
from .update_trial_service import release_fault

_MAX_WHEEL_BYTES = 64 * 1024 * 1024


def latest_version() -> str:
    """Query the public GitHub endpoint once, without redirects, credentials or repository overrides."""
    github = HTTPSConnection("api.github.com", timeout=15)
    try:
        github.request(
            "GET",
            "/repos/dartworklabs/limn/releases/latest",
            headers={"Accept": "application/vnd.github+json", "User-Agent": "Limn-auto-update"},
        )
        response = github.getresponse()
        if response.status != 200:
            raise RuntimeError("GitHub Latest Release unavailable")
        return release_version(response.read(MAX_RELEASE_BYTES + 1))
    except (OSError, HTTPException):
        raise RuntimeError("GitHub Latest Release unavailable") from None
    finally:
        github.close()


def _environment() -> dict[str, str]:
    """Leave project, interpreter and tool overrides out of package preparation."""
    return {key: os.environ[key] for key in ("HOME", "PATH", "XDG_CACHE_HOME", "XDG_DATA_HOME") if key in os.environ}


def _git(args: list[str], cwd: Path, message: str, *, timeout: int = 30) -> str:
    """Use the shared Git process policy and restrict external transport to the official HTTPS origin."""
    # Offline recovery imports this module from a standalone archive. Only the installed CLI prepares releases.
    from limn.platform.git import run_git

    try:
        result = run_git(
            args,
            cwd,
            timeout,
            environ=_environment(),
            extra_env={
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_ALLOW_PROTOCOL": "https",
                "GIT_CEILING_DIRECTORIES": str(cwd.parent),
            },
        )
        result.check_returncode()
        return result.stdout
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise RuntimeError(message) from None


def _run(args: list[str], cwd: Path, message: str, *, timeout: int = 30, tools: Path | None = None) -> bytes:
    """Run uv or the staged command without logging its output."""
    env = _environment()
    if tools is not None:
        env.update(UV_TOOL_DIR=str(tools / "tools"), UV_TOOL_BIN_DIR=str(tools / "bin"))
    try:
        return subprocess.run(
            args,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            timeout=timeout,
            check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError(message) from None


def release_commit(version: str, cwd: Path) -> str:
    """Resolve only the official tag, accounting for annotated tags as well as lightweight ones."""
    ref = f"refs/tags/v{version}"
    raw = _git(
        ["-c", "http.followRedirects=false", "ls-remote", "--exit-code", "--tags", REPOSITORY, ref, ref + "^{}"],
        cwd,
        "cannot resolve official Limn tag",
    )
    return tag_commit(raw, ref)


def _read(path: Path, limit: int, *, private: bool = False) -> bytes:
    """Read a bounded regular file owned by this account, never a link or another user's record."""
    if path.resolve() != path:
        raise RuntimeError("unsafe update artifact path")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or (private and (info.st_nlink != 1 or info.st_mode & 0o077))
        ):
            raise RuntimeError("unsafe update artifact")
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise RuntimeError("oversized update artifact")
        return data


def _site(installed: Path, version: str) -> Path:
    """Find a single matching distribution in the resolved uv environment, never on the caller's sys.path."""
    matches = list((installed.parent.parent / "lib").glob(f"python*/site-packages/dartwork_limn-{version}.dist-info"))
    if len(matches) != 1:
        raise RuntimeError("cannot identify the installed Limn distribution")
    return matches[0]


def _previous(current: str, state: Path, installed: Path) -> str | bytes:
    """Return either the official installed commit or the verified bytes of a prior automatic installation."""
    try:
        kept = state / "installed" / wheel_name(current)
        direct = _read(_site(installed, current) / "direct_url.json", 65536)
        match installed_source(direct, current, kept.as_uri()):
            case GitInstall(commit):
                if commit != release_commit(current, installed.parent):
                    raise RuntimeError("installed Limn commit differs from its official tag")
                return commit
            case WheelInstall(recorded):
                directory = kept.parent.lstat()
                if not stat.S_ISDIR(directory.st_mode) or directory.st_uid != os.getuid() or directory.st_mode & 0o077:
                    raise RuntimeError("unsafe installed wheel directory")
                data = _read(kept, _MAX_WHEEL_BYTES, private=True)
                digest = hashlib.sha256(data).hexdigest()
                receipt = _read(kept.parent / "sha256", 65, private=True).removesuffix(b"\n")
                if receipt != digest.encode() or recorded not in (None, digest):
                    raise RuntimeError("installed wheel does not match its receipt")
                return data
    except (OSError, ValueError):
        raise RuntimeError("cannot verify the installed Limn source") from None


def verify_installed(current: str, state: Path, installed: Path) -> None:
    """Check installation provenance without staging, installing or editing anything."""
    _previous(current, state, installed)


def _build(version: str, commit: str, workspace: Path, uv: Path, python: Path) -> bytes:
    """Fetch by pinned commit and build only that checkout in a fresh, disposable repository."""
    with tempfile.TemporaryDirectory(dir=workspace) as tmp:
        source = Path(tmp)
        _git(["init", "--quiet"], source, "cannot initialize release checkout")
        _git(
            [
                "-c",
                "http.followRedirects=false",
                "fetch",
                "--no-recurse-submodules",
                "--no-tags",
                "--depth=1",
                REPOSITORY,
                commit,
            ],
            source,
            "cannot fetch pinned Limn commit",
            timeout=120,
        )
        _git(["checkout", "--quiet", "--detach", commit], source, "cannot check out pinned Limn commit")
        output = source / "dist"
        _run(
            [
                str(uv),
                "build",
                "--wheel",
                "--no-config",
                "--no-sources",
                "--no-python-downloads",
                "--python",
                str(python),
                "--out-dir",
                str(output),
            ],
            source,
            "cannot build Limn wheel",
            timeout=180,
        )
        return _read(output / wheel_name(version), _MAX_WHEEL_BYTES)


def _package(distribution: Path) -> dict[Path, bytes]:
    """Compare actual Limn files independently of uv's generated metadata and bytecode caches."""
    package = distribution.parent / "limn"
    contents: dict[Path, bytes] = {}
    for file in package.rglob("*"):
        relative = file.relative_to(package)
        if "__pycache__" in relative.parts:
            continue
        if file.is_symlink():
            raise RuntimeError("linked files in the Limn installation")
        if file.is_file():
            contents[relative] = hashlib.sha256(_read(file, _MAX_WHEEL_BYTES)).digest()
    if not contents:
        raise RuntimeError("empty Limn installation")
    return contents


def _probe(wheel: Path, version: str, uv: Path, python: Path, installed: Path | None = None) -> None:
    """Check an isolated, cache-free offline install, its actual command and, for rollback, its installed files. A candidate,
    which has none, must also start a server that answers: no running one is stopped for a release that cannot serve."""
    with tempfile.TemporaryDirectory(dir=wheel.parent) as tmp:
        root = Path(tmp)
        _run(
            [
                str(uv),
                "tool",
                "install",
                "--no-config",
                "--no-index",
                "--no-cache",
                "--offline",
                "--no-python-downloads",
                "--python",
                str(python),
                str(wheel),
            ],
            root,
            "offline Limn installation failed",
            tools=root,
            timeout=120,
        )
        command = (root / "bin" / "limn").resolve(strict=True)
        if not command.is_relative_to(root):
            raise RuntimeError("offline installation escaped its temporary directory")
        distribution = _site(command, version)
        if _run([str(command), "version"], root, "cannot run staged Limn").strip() != f"limn {version}".encode():
            raise RuntimeError("staged Limn version mismatch")
        if installed is not None and _package(distribution) != _package(_site(installed, version)):
            raise RuntimeError("installed files differ from the verified rollback package")
        if installed is None and (fault := release_fault(command, root)) is not None:
            raise RuntimeError(f"Limn {version} does not work here: {fault}")


def prepare(
    version: str, current: str, workspace: Path, installed: Path, uv: Path, *, expected_commit: str | None = None
) -> tuple[Path, Path]:
    """Produce tested rollback and candidate wheels in an empty private workspace or refuse the swap."""
    if stable_key(version) <= stable_key(current):
        raise RuntimeError("candidate is not newer than installed Limn")
    try:
        private_dir(workspace)
        if any(workspace.iterdir()):
            raise RuntimeError("update workspace is not empty")
        previous = _previous(current, workspace.parent, installed)
        python = (installed.parent / "python").resolve(strict=True)
        rollback, candidate = workspace / wheel_name(current), workspace / wheel_name(version)
        match previous:
            case str(commit):
                write(rollback, _build(current, commit, workspace, uv, python))
            case bytes(raw):
                write(rollback, raw)
        _probe(rollback, current, uv, python, installed)
        target = release_commit(version, workspace)
        if expected_commit is not None and expected_commit != target:
            raise RuntimeError("approved release tag changed")
        write(candidate, _build(version, target, workspace, uv, python))
        _probe(candidate, version, uv, python)
        return rollback, candidate
    except (OSError, ValueError):
        raise RuntimeError("cannot prepare verified Limn packages") from None
