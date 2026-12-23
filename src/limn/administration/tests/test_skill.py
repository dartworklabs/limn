"""`limn skill`: the printed and the installed skill are the repository's files, and nothing of the user's is replaced."""

import errno
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from limn.administration import skill_service
from limn.administration.instance_config_store import CliError

ROOT = Path(__file__).resolve().parents[4]
SKILL = ROOT / "skills" / "limn"
REFERENCE = "references/serving.md"  # one of the skill's reference files


def contents(folder: Path) -> dict[str, bytes]:
    """Every file under a folder by its path within it."""
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def limn_skill(home: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    """Run `limn skill` with an empty home and an ASCII locale."""
    env = {key: value for key, value in os.environ.items() if not key.startswith(("LIMN_", "XDG_"))}
    env.update(PYTHONPATH=str(ROOT / "src"), HOME=str(home), LC_ALL="C", PYTHONUTF8="0")
    command = [sys.executable, "-m", "limn", "skill", *args]
    return subprocess.run(command, capture_output=True, timeout=60, env=env, check=False)


@pytest.mark.parametrize(("args", "name"), [((), "SKILL.md"), ((REFERENCE,), REFERENCE)])
def test_the_printed_skill_is_the_repositorys_file(tmp_path, args, name):
    """Byte for byte, in a locale that cannot encode Korean, with nothing written."""
    result = limn_skill(tmp_path, *args)
    assert (result.returncode, result.stderr) == (0, b"")
    assert result.stdout == (SKILL / name).read_bytes()
    assert list(tmp_path.iterdir()) == []


def test_every_reference_file_is_linked_from_the_entry_and_every_link_can_be_printed():
    """SKILL.md is the only way an agent learns of a reference file, and its links are the names `limn skill` takes."""
    files = skill_service.read_skill()
    linked = set(re.findall(r"\]\((references/[^)#]+)", files["SKILL.md"].decode()))
    assert linked == set(files) - {"SKILL.md"}
    assert set(files) == set(contents(SKILL))


@pytest.mark.parametrize(
    ("old", "now"), [("SKILL.md", "SKILL.md"), ("SKILL.ko.md", "SKILL.md"), (REFERENCE, REFERENCE)]
)
def test_the_old_path_in_the_repository_leads_to_the_skill(old, now):
    """Earlier READMEs told people to name skill/SKILL.md or skill/SKILL.ko.md in their AGENTS.md."""
    assert (ROOT / "skill" / old).resolve() == SKILL / now


@pytest.mark.parametrize("name", ["references/nothing.md", "../limn/SKILL.md", "SKILL.ko.md"])
def test_a_file_the_skill_does_not_have_is_named_with_those_it_has(tmp_path, name):
    """The name is looked up among the skill's own files, so no other path is ever read."""
    result = limn_skill(tmp_path, name)
    assert (result.returncode, result.stdout) == (1, b"")
    assert name.encode() in result.stderr
    assert REFERENCE.encode() in result.stderr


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
    assert result.stdout == os.fsencode("limn: wrote 원고 (%d of %d files)\n" % ((len(contents(SKILL)),) * 2))


def test_a_failure_names_the_folder(tmp_path):
    """The name inside the folder alone would not say where the problem is."""
    (tmp_path / "taken").write_text("a file")
    result = limn_skill(tmp_path, "--install", str(tmp_path / "taken"))
    assert result.returncode == 1
    assert result.stderr == b"limn: %s: File exists\n" % os.fsencode(tmp_path / "taken")


def test_install_writes_the_whole_skill_into_a_new_folder_and_again_changes_nothing(tmp_path):
    """The folder and its parents are made; the second run finds the same text."""
    folder = tmp_path / ".claude" / "skills" / "limn"
    first = limn_skill(tmp_path, "--install", "~/.claude/skills/limn")
    assert (first.returncode, first.stderr) == (0, b"")
    assert contents(folder) == contents(SKILL)
    before = {path: path.stat().st_mtime_ns for path in folder.rglob("*")}
    again = limn_skill(tmp_path, "--install", str(folder))
    assert again.returncode == 0
    assert b"already" in again.stdout
    assert {path: path.stat().st_mtime_ns for path in folder.rglob("*")} == before


def test_the_missing_files_of_an_unfinished_install_are_added_without_force(tmp_path):
    """The same command completes a folder an earlier run left halfway, and keeps the files it does not know."""
    (tmp_path / "references").mkdir()
    (tmp_path / REFERENCE).write_bytes((SKILL / REFERENCE).read_bytes())
    (tmp_path / "references" / "mine.md").write_text("my own notes")
    assert limn_skill(tmp_path, "--install", str(tmp_path)).returncode == 0
    assert contents(tmp_path) == {**contents(SKILL), "references/mine.md": b"my own notes"}


@pytest.mark.parametrize("name", ["SKILL.md", REFERENCE])
def test_a_different_file_is_kept_without_force(tmp_path, name):
    """An edited file survives and no other file is written beside it; --force replaces it and leaves no temporary file."""
    target = tmp_path / name
    target.parent.mkdir(exist_ok=True)
    target.write_text("my own rules")
    refused = limn_skill(tmp_path, "--install", str(tmp_path))
    assert refused.returncode == 1
    assert b"--force" in refused.stderr
    assert os.fsencode(target) in refused.stderr
    assert contents(tmp_path) == {name: b"my own rules"}
    assert limn_skill(tmp_path, "--install", str(tmp_path), "--force").returncode == 0
    assert contents(tmp_path) == contents(SKILL)


def test_an_earlier_versions_files_are_replaced_without_force_and_an_edited_one_is_not(tmp_path):
    """Nobody wrote a published text by hand, so running the same command after an update is enough."""
    editions = frozenset({skill_service.digest(b"earlier")})
    ours = {"SKILL.md": b"ours", REFERENCE: b"ours"}
    (tmp_path / "references").mkdir()
    (tmp_path / "SKILL.md").write_bytes(b"earlier")
    (tmp_path / REFERENCE).write_bytes(b"my own rules")
    with pytest.raises(CliError, match=REFERENCE):
        skill_service.install_skill(ours, tmp_path, force=False, editions=editions)
    assert contents(tmp_path) == {"SKILL.md": b"earlier", REFERENCE: b"my own rules"}
    (tmp_path / REFERENCE).write_bytes(b"earlier")
    assert skill_service.install_skill(ours, tmp_path, force=False, editions=editions) == 2
    assert contents(tmp_path) == ours


@pytest.mark.parametrize(("language", "lines"), [("en", 0), ("ko", 1)])
def test_a_command_that_still_names_a_language_works(tmp_path, language, lines):
    """Scripts and AGENTS.md files written for 0.4.98 pass --lang; they get the skill, and one line says it is English."""
    printed = limn_skill(tmp_path, "--lang", language)
    assert (printed.returncode, printed.stdout) == (0, (SKILL / "SKILL.md").read_bytes())
    assert printed.stderr.count(b"\n") == lines
    installed = limn_skill(tmp_path, "--install", str(tmp_path / "limn"), "--lang", language)
    assert installed.returncode == 0
    assert contents(tmp_path / "limn") == contents(SKILL)


@pytest.mark.parametrize("linked", ["", "SKILL.md", "references", REFERENCE])
@pytest.mark.parametrize("dangling", [False, True], ids=["live", "dangling"])
@pytest.mark.parametrize("force", [(), ("--force",)], ids=["plain", "force"])
def test_a_symbolic_link_is_reported_and_never_written_through(tmp_path, linked, dangling, force):
    """A link to a managed copy - the folder, its references folder or a file - keeps its target and stays a link, even
    with --force, and no other file is written."""
    managed = tmp_path / "managed"
    (managed / "references").mkdir(parents=True)
    for name in ("SKILL.md", REFERENCE):
        (managed / name).write_text("managed elsewhere")
    before = contents(managed)
    folder = tmp_path / "limn"
    link = folder / linked
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(tmp_path / "missing" if dangling else managed / linked)
    result = limn_skill(tmp_path, "--install", f"{folder}/", *force)
    assert result.returncode == 1
    assert b"symbolic link" in result.stderr
    assert contents(managed) == before
    assert link.is_symlink()
    assert not (tmp_path / "missing").exists()
    if linked:
        assert [path for path in folder.rglob("*") if path.is_file() and path != link] == []


@pytest.mark.parametrize("name", ["SKILL.md", REFERENCE])
def test_a_folder_in_a_files_place_is_refused(tmp_path, name):
    """A file of the skill that is itself a folder is left alone, and nothing is written beside it."""
    (tmp_path / name).mkdir(parents=True)
    result = limn_skill(tmp_path, "--install", str(tmp_path), "--force")
    assert result.returncode == 1
    assert b"not a regular file" in result.stderr
    assert contents(tmp_path) == {}


def test_a_file_in_the_references_folders_place_is_refused(tmp_path):
    """The user's file named references survives --force."""
    (tmp_path / "references").write_text("mine")
    result = limn_skill(tmp_path, "--install", str(tmp_path), "--force")
    assert result.returncode == 1
    assert b"not a folder" in result.stderr
    assert contents(tmp_path) == {"references": b"mine"}


@pytest.mark.parametrize("args", [("--force",), ("--install", "", "--force")])
def test_force_needs_a_folder(tmp_path, args):
    """--force alone would do nothing, and an empty name (an unset variable) must not mean the current folder."""
    assert limn_skill(tmp_path, *args).returncode == 2


def test_install_takes_no_single_file(tmp_path):
    """A reference file alone would be a skill without its entry."""
    assert limn_skill(tmp_path, REFERENCE, "--install", str(tmp_path / "limn")).returncode == 2
    assert contents(tmp_path) == {}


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
        skill_service.install_skill({"SKILL.md": b"new", REFERENCE: b"new"}, folder, force)
    assert list(managed.iterdir()) == []


@pytest.mark.parametrize("force", [False, True])
def test_a_references_folder_swapped_for_a_link_meanwhile_is_not_followed(tmp_path, monkeypatch, force):
    """The folder this command just made is opened as a folder, not through what took its name."""
    managed = tmp_path / "managed"
    managed.mkdir()
    folder = tmp_path / "limn"
    real = os.mkdir

    def swap(path, *args, **kwargs):
        """Make the folder, then put a link in its place as another program would."""
        real(path, *args, **kwargs)
        (folder / "references").rmdir()
        (folder / "references").symlink_to(managed)

    folder.mkdir()
    monkeypatch.setattr(skill_service, "os", SimpleNamespace(**{**vars(os), "mkdir": swap}))
    with pytest.raises(OSError, match="references"):
        skill_service.install_skill({"SKILL.md": b"new", REFERENCE: b"new"}, folder, force)
    assert contents(managed) == {}
    assert not (folder / "SKILL.md").exists()


@pytest.mark.parametrize("force", [False, True])
def test_a_file_that_appears_meanwhile_is_kept(tmp_path, monkeypatch, force):
    """Two installs at once, or the user saving their own: the later one does not replace what it never compared."""
    real = skill_service.installed_file

    def then_another_writes(place, name, target):
        """Answer from the folder as it is, then write the other program's file."""
        found = real(place, name, target)
        target.write_bytes(b"theirs")
        return found

    monkeypatch.setattr(skill_service, "installed_file", then_another_writes)
    with pytest.raises(CliError, match="another program"):
        skill_service.install_skill({"SKILL.md": b"ours"}, tmp_path, force)
    assert contents(tmp_path) == {"SKILL.md": b"theirs"}


@pytest.mark.parametrize(("name", "written"), [("SKILL.md", 1), ("references", 0)])
def test_a_name_taken_meanwhile_is_reported_with_what_was_written(tmp_path, monkeypatch, name, written):
    """The message names what the other program made, not a file that is not there, and how far the install came; that
    many whole files are in place."""
    real = skill_service.installed_file

    def then_another_makes_it(place, file, target):
        """Answer from the folder as it is, then take the name."""
        found = real(place, file, target)
        if name == "references":
            (tmp_path / name).mkdir(exist_ok=True)
        else:
            (tmp_path / name).write_bytes(b"theirs")
        return found

    monkeypatch.setattr(skill_service, "installed_file", then_another_makes_it)
    with pytest.raises(CliError) as refused:
        skill_service.install_skill({"SKILL.md": b"ours", REFERENCE: b"ours"}, tmp_path, force=True)
    assert str(refused.value).startswith("%s was written by another program" % (tmp_path / name))
    assert "%d of 2 files were written" % written in str(refused.value)
    assert [text for text in contents(tmp_path).values() if text == b"ours"] == [b"ours"] * written


def test_an_edit_saved_after_the_check_is_kept(tmp_path, monkeypatch):
    """The file is looked at again right before it is replaced, with --force too: the user never agreed to lose this."""
    (tmp_path / "SKILL.md").write_bytes(b"earlier")
    real = skill_service.installed_file
    looks = []

    def then_the_user_saves(place, name, target):
        """Answer from the folder as it is; after the first look the user saves."""
        found = real(place, name, target)
        looks.append(target)
        if len(looks) == 1:
            target.write_bytes(b"just saved")
        return found

    monkeypatch.setattr(skill_service, "installed_file", then_the_user_saves)
    with pytest.raises(skill_service.ChangedMeanwhile):
        skill_service.install_skill({"SKILL.md": b"ours"}, tmp_path, force=True)
    assert contents(tmp_path) == {"SKILL.md": b"just saved"}


@pytest.mark.parametrize("taken", [False, True])
def test_a_file_system_without_hard_links_gets_the_skill(tmp_path, monkeypatch, taken):
    """Some network and FAT volumes refuse links. A name another program took there is still kept."""

    def refuse(_source, name, **_folders):
        """No links here, and perhaps another program's file by now."""
        if taken:
            (tmp_path / name).write_bytes(b"theirs")
        raise PermissionError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr(skill_service, "os", SimpleNamespace(**{**vars(os), "link": refuse}))
    if taken:
        with pytest.raises(skill_service.ChangedMeanwhile):
            skill_service.install_skill({"SKILL.md": b"ours"}, tmp_path, force=False)
    else:
        skill_service.install_skill({"SKILL.md": b"ours"}, tmp_path, force=False)
    assert contents(tmp_path) == {"SKILL.md": b"theirs" if taken else b"ours"}


@pytest.mark.parametrize("present", [None, b"theirs"])
def test_a_write_that_fails_leaves_no_partial_file(tmp_path, monkeypatch, present):
    """A disk that fills up at the second file leaves the first whole, the entry as it was and no temporary file, so
    SKILL.md never links to a reference that is missing, and the same command completes the skill."""
    if present is not None:
        (tmp_path / "SKILL.md").write_bytes(present)
    ours = {"SKILL.md": b"ours", REFERENCE: b"reference"}
    written = []

    def full(descriptor, mode):
        """The file as the program opened it, on a disk with room for one file."""
        file = os.fdopen(descriptor, mode)
        if mode == "wb":
            written.append(descriptor)
            if len(written) == 2:
                file.close()
                raise OSError(errno.ENOSPC, "No space left on device")
        return file

    with monkeypatch.context() as disk:
        disk.setattr(skill_service, "os", SimpleNamespace(**{**vars(os), "fdopen": full}))
        with pytest.raises(OSError, match="No space"):
            skill_service.install_skill(ours, tmp_path, force=True)
    entry = {} if present is None else {"SKILL.md": present}
    assert contents(tmp_path) == {REFERENCE: b"reference", **entry}
    skill_service.install_skill(ours, tmp_path, force=present is not None)
    assert contents(tmp_path) == ours


@pytest.mark.parametrize("package", ["venv/lib/python3.13/site-packages/limn/administration", "/limn/administration"])
def test_an_installed_package_without_its_skill_says_so(tmp_path, monkeypatch, package):
    """A skills/limn folder that happens to lie beside the environment is somebody else's."""
    monkeypatch.setattr(skill_service, "HERE", tmp_path / package)
    stray = tmp_path / "venv/lib/python3.13/skills/limn"
    stray.mkdir(parents=True)
    (stray / "SKILL.md").write_text("somebody else's")
    with pytest.raises(CliError, match="reinstall"):
        skill_service.read_skill()
