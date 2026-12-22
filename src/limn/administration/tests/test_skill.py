"""`limn skill`: the printed and the installed skill are the repository's file, and nothing of the user's is replaced."""

import errno
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from limn.administration import skill_service
from limn.administration.instance_config_store import CliError

ROOT = Path(__file__).resolve().parents[4]
SKILL = ROOT / "skill"


def limn_skill(home: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    """Run `limn skill` with an empty home and an ASCII locale."""
    env = {key: value for key, value in os.environ.items() if not key.startswith(("LIMN_", "XDG_"))}
    env.update(PYTHONPATH=str(ROOT / "src"), HOME=str(home), LC_ALL="C", PYTHONUTF8="0")
    command = [sys.executable, "-m", "limn", "skill", *args]
    return subprocess.run(command, capture_output=True, timeout=60, env=env, check=False)


@pytest.mark.parametrize(("args", "name"), [((), "SKILL.md"), (("--lang", "ko"), "SKILL.ko.md")])
def test_the_printed_skill_is_the_repositorys_file(tmp_path, args, name):
    """Byte for byte, in a locale that cannot encode Korean, with nothing written."""
    result = limn_skill(tmp_path, *args)
    assert (result.returncode, result.stderr) == (0, b"")
    assert result.stdout == (SKILL / name).read_bytes()
    assert list(tmp_path.iterdir()) == []


def test_a_reader_that_stops_early_is_not_an_error(tmp_path):
    """`limn skill | head -1` leaves no traceback. This reader is gone before the first byte, so every write fails."""
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), HOME=str(tmp_path))
    command = [sys.executable, "-m", "limn", "skill"]
    reader, writer = os.pipe()
    os.close(reader)
    with subprocess.Popen(command, stdout=writer, stderr=subprocess.PIPE, env=env) as process:
        os.close(writer)
        _, errors = process.communicate(timeout=60)
    assert (process.returncode, errors) == (0, b"")


def test_a_folder_name_the_terminal_cannot_encode_is_still_reported(tmp_path):
    """The file is written, so the command must not end in a traceback."""
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), HOME=str(tmp_path), PYTHONIOENCODING="ascii")
    command = [sys.executable, "-m", "limn", "skill", "--install", "원고"]
    result = subprocess.run(command, capture_output=True, timeout=60, env=env, cwd=tmp_path, check=False)
    assert (result.returncode, result.stderr) == (0, b"")
    assert result.stdout == os.fsencode("limn: wrote 원고/SKILL.md\n")


def test_a_failure_names_the_folder(tmp_path):
    """The name inside the folder alone would not say where the problem is."""
    (tmp_path / "taken").write_text("a file")
    result = limn_skill(tmp_path, "--install", str(tmp_path / "taken"))
    assert result.returncode == 1
    assert result.stderr == b"limn: %s: File exists\n" % os.fsencode(tmp_path / "taken")


def test_install_writes_one_file_into_a_new_folder_and_again_changes_nothing(tmp_path):
    """The folder and its parents are made; the second run finds the same text."""
    folder = tmp_path / ".claude" / "skills" / "limn"
    first = limn_skill(tmp_path, "--install", "~/.claude/skills/limn", "--lang", "ko")
    assert (first.returncode, first.stderr) == (0, b"")
    assert [path.name for path in folder.iterdir()] == ["SKILL.md"]
    assert (folder / "SKILL.md").read_bytes() == (SKILL / "SKILL.ko.md").read_bytes()
    before = (folder / "SKILL.md").stat()
    again = limn_skill(tmp_path, "--install", str(folder), "--lang", "ko")
    assert again.returncode == 0
    assert b"already" in again.stdout
    assert (folder / "SKILL.md").stat().st_mtime_ns == before.st_mtime_ns


def test_a_different_file_is_kept_without_force(tmp_path):
    """An edited skill survives; --force replaces it and leaves no temporary file."""
    target = tmp_path / "SKILL.md"
    target.write_text("my own rules")
    refused = limn_skill(tmp_path, "--install", str(tmp_path))
    assert refused.returncode == 1
    assert b"--force" in refused.stderr
    assert target.read_text() == "my own rules"
    assert limn_skill(tmp_path, "--install", str(tmp_path), "--force").returncode == 0
    assert target.read_bytes() == (SKILL / "SKILL.md").read_bytes()
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize("linked", ["file", "folder", "dangling"])
@pytest.mark.parametrize("force", [(), ("--force",)], ids=["plain", "force"])
def test_a_symbolic_link_is_reported_and_never_written_through(tmp_path, linked, force):
    """A link to a managed copy keeps its target and stays a link, even with --force."""
    managed = tmp_path / "managed"
    managed.mkdir()
    (managed / "SKILL.md").write_text("managed elsewhere")
    folder = tmp_path / "limn"
    if linked == "folder":
        folder.symlink_to(managed)
    else:
        folder.mkdir()
        (folder / "SKILL.md").symlink_to(managed / ("SKILL.md" if linked == "file" else "missing"))
    result = limn_skill(tmp_path, "--install", f"{folder}/", *force)
    assert result.returncode == 1
    assert b"symbolic link" in result.stderr
    assert (managed / "SKILL.md").read_text() == "managed elsewhere"
    assert [path.name for path in managed.iterdir()] == ["SKILL.md"]
    assert (folder if linked == "folder" else folder / "SKILL.md").is_symlink()


def test_a_folder_in_the_files_place_is_refused(tmp_path):
    """<dir>/SKILL.md that is itself a folder is left alone."""
    (tmp_path / "SKILL.md").mkdir()
    result = limn_skill(tmp_path, "--install", str(tmp_path), "--force")
    assert result.returncode == 1
    assert b"not a regular file" in result.stderr


@pytest.mark.parametrize("args", [("--force",), ("--install", "", "--force")])
def test_force_needs_a_folder(tmp_path, args):
    """--force alone would do nothing, and an empty name (an unset variable) must not mean the current folder."""
    assert limn_skill(tmp_path, *args).returncode == 2


def test_an_unknown_users_home_is_one_line_not_a_traceback(tmp_path):
    """The mistyped name is reported."""
    result = limn_skill(tmp_path, "--install", "~limn-no-such-user/x")
    assert result.returncode == 1
    assert result.stderr.count(b"\n") == 1
    assert b"~limn-no-such-user/x" in result.stderr


@pytest.mark.parametrize("force", [False, True])
def test_a_folder_swapped_for_a_link_meanwhile_is_not_followed(tmp_path, monkeypatch, force):
    """The check and the writing are about the same folder."""
    managed, folder = tmp_path / "managed", tmp_path / "limn"
    managed.mkdir()
    real = Path.mkdir

    def swap(self, *args, **kwargs):
        """Make the folder, then put a link in its place as another program would."""
        real(self, *args, **kwargs)
        folder.rmdir()
        folder.symlink_to(managed)

    monkeypatch.setattr(Path, "mkdir", swap)
    with pytest.raises((CliError, OSError)):
        skill_service.install_skill(b"new", folder, force)
    assert list(managed.iterdir()) == []


@pytest.mark.parametrize("force", [False, True])
def test_a_file_that_appears_meanwhile_is_kept(tmp_path, monkeypatch, force):
    """Two installs at once, or the user saving their own: the later one does not replace what it never compared."""
    real = skill_service.installed_skill

    def then_another_writes(place, target):
        """Answer from the folder as it is, then write the other program's file."""
        found = real(place, target)
        target.write_bytes(b"theirs")
        return found

    monkeypatch.setattr(skill_service, "installed_skill", then_another_writes)
    with pytest.raises(CliError, match="another program"):
        skill_service.install_skill(b"ours", tmp_path, force)
    assert [(path.name, path.read_bytes()) for path in tmp_path.iterdir()] == [("SKILL.md", b"theirs")]


@pytest.mark.parametrize("present", [None, b"theirs"])
def test_a_write_that_fails_leaves_the_folder_as_it_was(tmp_path, monkeypatch, present):
    """A full disk leaves neither a partial SKILL.md, which a retry would refuse to replace, nor a temporary file."""
    if present is not None:
        (tmp_path / "SKILL.md").write_bytes(present)
    seen = []

    def full(descriptor, mode):
        """The file as the program opened it, on a disk without room."""
        file = os.fdopen(descriptor, mode)
        if mode == "wb":
            seen.append((tmp_path / "SKILL.md").exists())
            file.close()
            raise OSError(errno.ENOSPC, "No space left on device")
        return file

    monkeypatch.setattr(skill_service, "os", SimpleNamespace(**{**vars(os), "fdopen": full}))
    with pytest.raises(OSError, match="No space"):
        skill_service.install_skill(b"ours", tmp_path, force=True)
    assert seen == [present is not None]
    assert [path.read_bytes() for path in tmp_path.iterdir()] == ([] if present is None else [present])


@pytest.mark.parametrize("package", ["venv/lib/python3.13/site-packages/limn/administration", "/limn/administration"])
def test_an_installed_package_without_its_skill_says_so(tmp_path, monkeypatch, package):
    """A skill/ folder that happens to lie beside the environment is somebody else's."""
    monkeypatch.setattr(skill_service, "HERE", tmp_path / package)
    stray = tmp_path / "venv/lib/python3.13/skill"
    stray.mkdir(parents=True)
    (stray / "SKILL.md").write_text("somebody else's")
    with pytest.raises(CliError, match="reinstall"):
        skill_service.read_skill("en")
