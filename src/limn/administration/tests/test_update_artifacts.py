"""Only published releases and reproducible installations can enter an automatic swap."""

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest
from hypothesis import given, strategies as st

from limn.administration import update_artifacts_parse as parse, update_artifacts_service as artifacts
from limn.platform import git as gitrun

REPO = "https://github.com/dartworklabs/limn"
RELEASE = {"tag_name": "v0.4.100", "draft": False, "prerelease": False, "published_at": "2026-12-19T02:00:00Z"}
CURRENT = "0.4.99"
CANDIDATE = "0.4.100"


@pytest.mark.parametrize("status", [200, 302, 403, 500])
def test_only_the_official_latest_endpoint_can_nominate_a_version(monkeypatch, status):
    """Reject redirects and API failures even if they carry an otherwise valid release body."""

    class GitHub:
        """A public endpoint with no credentials and no manuscript-specific overrides."""

        def __init__(self, host, *, timeout):
            """Bound the wait for the public service."""
            assert host == "api.github.com" and 0 < timeout <= 30

        def request(self, method, path, *, headers):
            """Check the network target at the adapter boundary."""
            assert method == "GET" and path == "/repos/dartworklabs/limn/releases/latest"
            assert "Authorization" not in headers

        def getresponse(self):
            """Simulate a response readable in bounded chunks."""
            body = io.BytesIO(json.dumps(RELEASE).encode())
            body.status = status
            return body

        def close(self):
            """No real socket is open."""

    monkeypatch.setenv("LIMN_REPO", "file:///untrusted")
    monkeypatch.setattr(artifacts, "HTTPSConnection", GitHub)
    if status == 200:
        assert artifacts.latest_version() == CANDIDATE
    else:
        with pytest.raises(RuntimeError):
            artifacts.latest_version()


@pytest.mark.parametrize(
    "bad",
    [
        {"draft": True},
        {"prerelease": True},
        {"prerelease": 0},
        {"draft": None},
        {"tag_name": "0.4.100"},
        {"tag_name": "v0.4.100-rc1"},
        {"tag_name": "v00.4.100"},
        {"tag_name": "v0.4.100\n"},
        {"tag_name": "v0.4.١"},
        {"tag_name": "refs/heads/main"},
        {"published_at": None},
        {"published_at": "soon"},
    ],
)
def test_only_published_stable_versions_pass(bad):
    """Flags must be actual booleans and tags must be canonical three-part versions."""
    with pytest.raises(RuntimeError):
        parse.release_version(json.dumps(RELEASE | bad).encode())


@given(st.binary())
def test_random_release_bytes_cannot_escape_the_parser(raw):
    """A body always yields a safe filename component or a controlled refusal."""
    try:
        value = parse.release_version(raw)
    except RuntimeError:
        return
    assert value.isascii() and len(value.split(".")) == 3 and all(part.isdigit() for part in value.split("."))


@given(st.lists(st.integers(min_value=0, max_value=999_999_999), min_size=3, max_size=3))
def test_canonical_versions_round_trip_through_github(numbers):
    """All supported numeric triples retain their exact ordering components and filename."""
    text = ".".join(map(str, numbers))
    version = parse.release_version(json.dumps(RELEASE | {"tag_name": f"v{text}"}).encode())
    assert parse.stable_key(version) == tuple(numbers)
    assert parse.wheel_name(version) == f"dartwork_limn-{text}-py3-none-any.whl"


def test_ambiguous_or_unbounded_release_is_refused():
    """An extra field must not hide a second name, an oversized body or invalid JSON."""
    good = json.dumps(RELEASE).encode()
    for raw in [b'{"draft":true,' + good[1:], b" " * (1024 * 1024) + good, b"[" * 5000, b'{"bad":NaN,' + good[1:]]:
        with pytest.raises(RuntimeError):
            parse.release_version(raw)


def _module(version, serves=True):
    """A tiny command that prints the version embedded in the checked-out commit and, asked to serve, answers with it."""
    server = """
    import http.server, socketserver, sys
    if sys.argv[1] != "serve":
        return
    class Answer(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"name": "limn", "version": "%s"}')
    port = int(sys.argv[sys.argv.index("--port") + 1])
    socketserver.TCPServer(("127.0.0.1", port), Answer).serve_forever()
"""
    return (f'def main():\n    print("limn {version}")\n' + (server % version if serves else "")).encode()


def _build(wheel, version, module):
    """Create a standard Python wheel without relying on a network or build backend."""
    info = f"dartwork_limn-{version}.dist-info"
    with ZipFile(wheel, "w") as archive:
        archive.writestr("limn/__init__.py", module)
        archive.writestr(f"{info}/METADATA", f"Metadata-Version: 2.1\nName: dartwork-limn\nVersion: {version}\n")
        archive.writestr(f"{info}/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        archive.writestr(f"{info}/entry_points.txt", "[console_scripts]\nlimn = limn:main\n")
        archive.writestr(f"{info}/RECORD", "".join(name + ",,\n" for name in archive.namelist()))


@pytest.fixture
def account(tmp_path, monkeypatch):
    """Two local Git releases, one installed version and a real, isolated offline uv tool directory."""
    remote = tmp_path / "remote"
    remote.mkdir()
    run = subprocess.run
    run_git = gitrun.run_git

    def git(*args):
        """Create deterministic official-tag equivalents without network access."""
        return run(
            ["git", "-c", "user.name=Example", "-c", "user.email=alice@example.com", *args],
            cwd=remote,
            env={"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"},
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    git("init", "-q")
    for version in [CURRENT, CANDIDATE]:
        (remote / "version").write_text(version)
        git("add", "version")
        git("commit", "-m", version)
        if version == CURRENT:
            git("tag", "-a", f"v{version}", "-m", version)
        else:
            git("tag", f"v{version}")
    commit = git("rev-parse", f"v{CURRENT}^{{commit}}")

    def local_git(args, cwd, timeout, **kwargs):
        """Route the official origin to local Git without allowing any untrusted overrides."""
        if "fetch" in args or "ls-remote" in args:
            assert REPO in args
            assert kwargs["extra_env"]["GIT_ALLOW_PROTOCOL"] == "https"
            assert "LIMN_REPO" not in kwargs["environ"]
            args[args.index(REPO)] = remote.as_uri()
            kwargs["extra_env"] = kwargs["extra_env"] | {"GIT_ALLOW_PROTOCOL": "file"}
        result = run_git(args, cwd, timeout, **kwargs)
        if "ls-remote" in args and f"refs/tags/v{CANDIDATE}" in args and (tmp_path / "move-tag").exists():
            git("tag", "--force", f"v{CANDIDATE}", commit)
        return result

    def transport(args, **kwargs):
        """Emulate uv build from the pinned checkout, leaving offline installation to the real executable."""
        args = [os.fspath(arg) for arg in args]
        if args[1] == "build":
            version = (Path(kwargs["cwd"]) / "version").read_text()
            output = Path(args[args.index("--out-dir") + 1])
            output.mkdir(exist_ok=True)
            shown = "99.0.0" if (tmp_path / f"break-{version}").exists() else version
            command = _module(shown, serves=not (tmp_path / f"mute-{version}").exists())
            _build(output / parse.wheel_name(version), version, command)
            return subprocess.CompletedProcess(args, 0, stdout=b"")
        if args[1:3] == ["tool", "install"]:
            assert "--offline" in args and "--no-cache" in args and "--no-index" in args
            for name in ["UV_TOOL_DIR", "UV_TOOL_BIN_DIR"]:
                assert Path(kwargs["env"][name]).is_relative_to(tmp_path)
        return run(args, **kwargs)

    monkeypatch.setenv("GIT_DIR", str(remote / ".git"))
    monkeypatch.setenv("LIMN_REPO", "file:///untrusted")
    monkeypatch.setattr(gitrun, "run_git", local_git)
    monkeypatch.setattr(subprocess, "run", transport)
    workspace = tmp_path / "work"
    workspace.mkdir(mode=0o700)
    tool = tmp_path / "tools" / "dartwork-limn"
    installed = tool / "bin" / "limn"
    installed.parent.mkdir(parents=True)
    installed.write_text("original executable")
    (installed.parent / "python").symlink_to(sys.executable)
    site = tool / "lib" / "python3.10" / "site-packages"
    (site / "limn").mkdir(parents=True)
    (site / "limn" / "__init__.py").write_bytes(_module(CURRENT))
    direct = site / f"dartwork_limn-{CURRENT}.dist-info" / "direct_url.json"
    direct.parent.mkdir()
    direct.write_text(
        json.dumps({"url": REPO, "vcs_info": {"vcs": "git", "commit_id": commit, "requested_revision": f"v{CURRENT}"}})
    )
    return workspace, installed, direct, Path(shutil.which("uv"))


def test_real_offline_installs_from_annotated_and_lightweight_tags(account):
    """Numeric ordering across two digits, peeled Git tags and both commands must survive offline installation."""
    work, installed, _, uv = account
    previous, candidate = artifacts.prepare(CANDIDATE, CURRENT, work, installed, uv)
    assert (previous.name, candidate.name) == (parse.wheel_name(CURRENT), parse.wheel_name(CANDIDATE))
    assert all(
        p.is_file() and p.is_relative_to(work) and p.stat().st_mode & 0o777 == 0o600 for p in (previous, candidate)
    )
    assert installed.read_text() == "original executable"


def test_retargeting_a_tag_cannot_change_the_selected_checkout(account):
    """A tag that moves immediately after resolution must not replace the pinned commit."""
    work, installed, _, uv = account
    (work.parent / "move-tag").touch()
    _, candidate = artifacts.prepare(CANDIDATE, CURRENT, work, installed, uv)
    with ZipFile(candidate) as archive:
        assert archive.read("limn/__init__.py") == _module(CANDIDATE)


def test_missing_tag_is_not_a_candidate(account):
    """A release with no corresponding Git tag cannot be installed by guessing a branch."""
    work, installed, _, uv = account
    with pytest.raises(RuntimeError, match="official Limn tag"):
        artifacts.prepare("0.4.101", CURRENT, work, installed, uv)
    assert not (work / parse.wheel_name("0.4.101")).exists()


@pytest.mark.parametrize("remote", ["ssh://git@github.com/dartworklabs/limn", REPO + ".git"])
def test_both_documented_git_urls_can_prove_the_official_commit(account, remote):
    """An SSH installation is verified against the same HTTPS tag before any build."""
    work, installed, direct, _ = account
    direct.write_text(json.dumps(json.loads(direct.read_text()) | {"url": remote}))
    artifacts.verify_installed(CURRENT, work.parent, installed)


@pytest.mark.parametrize("version", [CURRENT, "0.4.9", "0.3.100", "0.4.99.post1", "../0.5.0"])
def test_non_upgrade_never_produces_a_wheel(account, version):
    """Refuse invalid, equal or lower versions before staging."""
    work, installed, _, uv = account
    with pytest.raises(RuntimeError):
        artifacts.prepare(version, CURRENT, work, installed, uv)
    assert not list(work.iterdir())


def test_preparation_does_not_overwrite_existing_staging_data(account):
    """A stale workspace must not mix unrelated packages with a new update."""
    work, installed, _, uv = account
    previous = work / parse.wheel_name(CURRENT)
    previous.write_bytes(b"prior work")
    previous.chmod(0o600)
    with pytest.raises(RuntimeError, match="workspace"):
        artifacts.prepare(CANDIDATE, CURRENT, work, installed, uv)
    assert previous.read_bytes() == b"prior work"


@pytest.mark.parametrize("fault", ["remote", "commit", "checkout", "duplicate", "symlink"])
def test_unsupported_installation_never_prepares_a_swap(account, fault):
    """A fork, mismatch, checkout or untrustworthy metadata cannot authorize replacement."""
    work, installed, direct, uv = account
    info = json.loads(direct.read_text())
    if fault == "remote":
        info["url"] = REPO + "-other"
    if fault == "commit":
        info["vcs_info"]["commit_id"] = "a" * 40
    if fault == "checkout":
        info = {"url": "file:///project", "dir_info": {"editable": True}}
    if fault == "duplicate":
        info["dir_info"] = {}
    if fault == "symlink":
        direct.rename(direct.with_suffix(".old"))
        direct.symlink_to(direct.with_suffix(".old"))
    direct.write_text(json.dumps(info))
    with pytest.raises(RuntimeError):
        artifacts.verify_installed(CURRENT, work.parent, installed)
    with pytest.raises(RuntimeError):
        artifacts.prepare(CANDIDATE, CURRENT, work, installed, uv)
    assert not list(work.rglob("*.whl"))


@pytest.mark.parametrize("version", [CURRENT, CANDIDATE])
def test_wrong_console_version_blocks_the_swap(account, version):
    """An installable wheel with matching metadata but wrong runtime code is unusable."""
    work, installed, _, uv = account
    (work.parent / f"break-{version}").touch()
    with pytest.raises(RuntimeError, match="staged Limn version mismatch"):
        artifacts.prepare(CANDIDATE, CURRENT, work, installed, uv)
    assert installed.read_text() == "original executable"


def test_a_candidate_whose_server_does_not_start_blocks_the_swap(account):
    """It installs and names its version, and would have taken the running servers down before it was rolled back."""
    work, installed, _, uv = account
    (work.parent / f"mute-{CANDIDATE}").touch()
    with pytest.raises(RuntimeError, match="does not work here: its server ends at once"):
        artifacts.prepare(CANDIDATE, CURRENT, work, installed, uv)
    assert installed.read_text() == "original executable"


def test_retained_wheel_without_uv_hash_is_bound_to_the_receipt_and_installed_files(account):
    """Older uv leaves archive_info empty, so check the retained bytes and the actual package."""
    work, installed, direct, uv = account
    kept = work.parent / "installed"
    kept.mkdir(mode=0o700)
    wheel = kept / parse.wheel_name(CURRENT)
    _build(wheel, CURRENT, _module(CURRENT))
    wheel.chmod(0o600)
    receipt = kept / "sha256"
    receipt.write_text(hashlib.sha256(wheel.read_bytes()).hexdigest() + "\n")
    receipt.chmod(0o600)
    direct.write_text(json.dumps({"url": wheel.as_uri(), "archive_info": {}}))
    artifacts.verify_installed(CURRENT, work.parent, installed)
    previous, _ = artifacts.prepare(CANDIDATE, CURRENT, work, installed, uv)
    assert previous.read_bytes() == wheel.read_bytes()
    for info in [
        {"url": (work / wheel.name).as_uri(), "archive_info": {}},
        {"url": wheel.as_uri(), "archive_info": {"hashes": {"sha256": "0" * 64}}},
    ]:
        direct.write_text(json.dumps(info))
        with pytest.raises(RuntimeError):
            artifacts.verify_installed(CURRENT, work.parent, installed)
    direct.write_text(json.dumps({"url": wheel.as_uri(), "archive_info": {}}))
    (direct.parent.parent / "limn" / "__init__.py").write_bytes(_module("99.0.0"))
    second = work.parent / "second"
    second.mkdir(mode=0o700)
    with pytest.raises(RuntimeError, match="installed files differ"):
        artifacts.prepare(CANDIDATE, CURRENT, second, installed, uv)
    wheel.write_bytes(b"broken")
    with pytest.raises(RuntimeError):
        artifacts.verify_installed(CURRENT, work.parent, installed)
