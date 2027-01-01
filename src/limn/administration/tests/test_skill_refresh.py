"""An agent skill installed earlier follows the server's version by itself, and nothing of the user's is replaced."""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from limn.administration import skill_refresh_service, skill_service
from limn.administration.skill_refresh_service import AGENT_FOLDERS, refresh_installed_skills
from limn.administration.skill_service import digest, published_editions, read_skill

ROOT = Path(__file__).resolve().parents[4]
SKILL = ROOT / "skills" / "limn"
REFERENCE = "references/serving.md"  # one of the skill's reference files
OLD = {"SKILL.md": b"the entry as an earlier version published it\n", REFERENCE: b"an earlier reference\n"}


def contents(folder: Path) -> dict[str, bytes]:
    """Every file under a folder by its path within it."""
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def put(folder: Path, files: dict[str, bytes]) -> Path:
    """Write files under a folder and return it."""
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(text)
    return folder


def package(administration: Path) -> None:
    """Give a folder what the wheel carries beside the skill code: this version's skill and the list of editions, to
    which the OLD texts are added as an earlier version's."""
    shutil.copytree(SKILL, administration / "skill")
    for name in (skill_service.STUB, skill_service.STUB_EDITIONS):
        shutil.copy(skill_service.HERE / name, administration / name)
    listed = (skill_service.HERE / skill_service.EDITIONS).read_text()
    (administration / skill_service.EDITIONS).write_text(listed + "".join(digest(t) + "\n" for t in OLD.values()))


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    """An account's empty home folder, with this limn running from an installed package."""
    package(tmp_path / "package")
    monkeypatch.setattr(skill_service, "HERE", tmp_path / "package")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    return tmp_path / "home"


@pytest.mark.parametrize("name", AGENT_FOLDERS)
@pytest.mark.parametrize("installed", [OLD, {"SKILL.md": OLD["SKILL.md"]}], ids=["whole", "entry-only"])
def test_an_earlier_versions_skill_is_brought_to_this_version(home, capsys, name, installed):
    """Also one that was a single file, as before the skill had references. The user's own file stays, and the second
    start finds nothing to do and says nothing."""
    folder = put(home / name, {**installed, "mine.md": b"my own notes"})
    refresh_installed_skills()
    assert contents(folder) == {**contents(SKILL), "mine.md": b"my own notes"}
    assert capsys.readouterr().err == "limn: updated the agent skill in %s to this version\n" % folder
    refresh_installed_skills()
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("name", ["SKILL.md", REFERENCE])
def test_a_skill_with_an_edited_file_is_kept_whole_and_named(home, capsys, name):
    """One edited file keeps all of them, so its text never sits among another version's files."""
    installed = {**OLD, name: b"my own rules"}
    folder = put(home / AGENT_FOLDERS[0], installed)
    refresh_installed_skills()
    assert contents(folder) == installed
    said = capsys.readouterr().err
    assert said.count("\n") == 1
    assert str(folder / name) in said
    assert "--force" in said


def test_a_stub_stays_a_stub_and_an_earlier_one_is_brought_to_this_versions(home, capsys):
    """It sends the agent to `limn skill`, and a copy in its place would grow old."""
    stubs = skill_service.HERE / skill_service.STUB_EDITIONS
    stubs.write_text(stubs.read_text() + digest(b"earlier stub") + "\n")
    folder = put(home / AGENT_FOLDERS[0], {"SKILL.md": b"earlier stub"})
    refresh_installed_skills()
    assert contents(folder) == skill_service.read_stub()
    capsys.readouterr()
    refresh_installed_skills()
    assert contents(folder) == skill_service.read_stub()
    assert capsys.readouterr().err == ""


def test_an_account_without_the_skill_gets_none(home, capsys):
    """Neither a missing folder nor one without SKILL.md is an installed skill."""
    folder = put(home / AGENT_FOLDERS[0], {"notes.md": b"mine"})
    refresh_installed_skills()
    assert contents(home) == {"%s/notes.md" % AGENT_FOLDERS[0]: b"mine"}
    assert not (folder / "references").exists()
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("linked", ["", "SKILL.md"])
def test_a_linked_skill_is_left_to_whoever_manages_it(home, tmp_path, capsys, linked):
    """A link to a checkout or a skill manager's copy is normal, so it is not worth a line at every start."""
    managed = put(tmp_path / "managed", OLD)
    link = home / AGENT_FOLDERS[0] / linked
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(managed / linked)
    refresh_installed_skills()
    assert link.is_symlink()
    assert contents(managed) == OLD
    assert capsys.readouterr().err == ""


def test_a_checkout_refreshes_nothing(home, monkeypatch, capsys):
    """Its text may be unpublished, and a later version would then take it for an edited one."""
    folder = put(home / AGENT_FOLDERS[0], OLD)
    monkeypatch.setattr(skill_service, "HERE", ROOT / "src" / "limn" / "administration")
    refresh_installed_skills()
    assert contents(folder) == OLD
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("linked", ["", "SKILL.md"])
def test_a_link_to_nothing_is_named(home, tmp_path, capsys, linked):
    """The agent has lost its skill without a word, for example after a checkout moved."""
    link = home / AGENT_FOLDERS[0] / linked
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(tmp_path / "gone")
    refresh_installed_skills()
    assert capsys.readouterr().err == "limn: the agent skill %s is a link to nothing\n" % link


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every folder")
def test_a_folder_it_may_not_read_is_named(home, capsys):
    """Python 3.14's Path.is_file would call the skill absent."""
    folder = put(home / AGENT_FOLDERS[0], OLD)
    folder.chmod(0)
    try:
        refresh_installed_skills()
    finally:
        folder.chmod(0o755)
    assert "Permission denied" in capsys.readouterr().err
    assert contents(folder) == OLD


@pytest.mark.parametrize("installed", [OLD, {"SKILL.md": OLD["SKILL.md"]}], ids=["whole", "entry-only"])
def test_servers_that_start_together_do_not_report_each_other(home, monkeypatch, capsys, installed):
    """Another server that is a file ahead at every step has the same text; the folder is whole and no line says a
    file was kept."""
    folder = put(home / AGENT_FOLDERS[0], installed)
    real = skill_service.publish

    def after_the_other(place, name, text, replace):
        """The other server writes this file first."""
        real(place, name, text, replace)
        raise FileExistsError

    monkeypatch.setattr(skill_service, "publish", after_the_other)
    refresh_installed_skills()
    assert contents(folder) == contents(SKILL)
    assert "kept" not in capsys.readouterr().err


def test_a_log_that_takes_no_more_does_not_stop_the_server(home, monkeypatch):
    """Both lines, the one of a folder and the one of the installation, are lost quietly."""

    def full(*_args, **_kwargs):
        """A disk without room for the log."""
        raise OSError(28, "No space left on device")

    folder = put(home / AGENT_FOLDERS[0], OLD)
    monkeypatch.setattr(skill_refresh_service, "print", full, raising=False)
    refresh_installed_skills()
    assert contents(folder) == contents(SKILL)
    (skill_service.HERE / skill_service.EDITIONS).unlink()
    refresh_installed_skills()


def test_one_folder_that_fails_is_one_line_and_the_next_is_still_refreshed(home, monkeypatch, capsys):
    """The server that calls this goes on serving."""
    first, second = (put(home / name, OLD) for name in AGENT_FOLDERS[:2])
    real = skill_service.open_folder

    def refuse(name, within=None):
        """A first folder this account may not open."""
        if name == first:
            raise PermissionError(13, "Permission denied", str(first))
        return real(name, within)

    monkeypatch.setattr(skill_service, "open_folder", refuse)
    refresh_installed_skills()
    assert contents(first) == OLD
    assert contents(second) == contents(SKILL)
    said = capsys.readouterr().err.splitlines()
    assert len(said) == 2
    assert "Permission denied" in said[0]


def without_editions(administration: Path, _monkeypatch: pytest.MonkeyPatch) -> None:
    """A package that lost its list."""
    (administration / skill_service.EDITIONS).unlink()


def without_home(_administration: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An account whose home folder cannot be determined."""

    def nowhere() -> Path:
        """What pathlib does then."""
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(skill_refresh_service, "Path", type("NoHome", (), {"home": staticmethod(nowhere)}))


@pytest.mark.parametrize("broken", [without_editions, without_home])
def test_an_installation_it_cannot_use_is_one_line(home, monkeypatch, capsys, broken):
    """Nothing is written, and the server that calls this goes on serving."""
    folder = put(home / AGENT_FOLDERS[0], OLD)
    broken(skill_service.HERE, monkeypatch)
    refresh_installed_skills()
    assert contents(folder) == OLD
    assert capsys.readouterr().err.count("\n") == 1


def test_every_text_of_the_skill_is_listed_as_an_edition():
    """A later version recognizes this one's files by the list; an unlisted text would look edited and stay forever."""
    editions = published_editions()
    missing = {name: digest(text) for name, text in read_skill().items() if digest(text) not in editions}
    assert missing == {}, "add these digests to %s, sorted, and keep the lines already there" % skill_service.EDITIONS


@pytest.mark.parametrize(
    "released",
    [
        pytest.param("6f202c16dbb0a1f88249e04be7bf1f1b446929669aa3e52b423a17c9ee579773", id="v0.4.99-SKILL.md"),
        pytest.param("4f8e75ad9e7060e1b031c741cc1469df1968751c4c53c6800330441d8e67a040", id="v0.4.99-SKILL.ko.md"),
        pytest.param("0d75eda6763a91c608a935bb253e687267d00e565e609bfdbe19957e8c7ad841", id="v0.4.40-SKILL.md"),
        pytest.param("b9f00f0308a46f6860e0de813da7000161e036e2d4fabc95cac0b4d344800df9", id="v0.1.0-SKILL.md"),
    ],
)
def test_the_texts_people_installed_before_are_listed(released):
    """The digests of files as those releases carried them, taken from their tags."""
    assert released in published_editions()


def test_every_released_text_is_listed():
    """A line that got lost would leave the people of that release at its text. CI tests with the whole history."""

    def git(*args: str, given: bytes = b"") -> bytes:
        """What a git command prints in this repository."""
        return subprocess.run(["git", *args], cwd=ROOT, input=given, capture_output=True, check=True).stdout

    if not (ROOT / ".git").exists() or not (tags := git("tag", "--list", "v*").split()):
        pytest.skip("no release tags in this checkout")
    trees = [git("ls-tree", "-r", tag.decode(), "--", "skill", "skills/limn") for tag in tags]
    # A line is "<mode> <type> <object>\t<path>"; mode 120000 is the link the old path became, not a text.
    lines = [line.split() for tree in trees for line in tree.splitlines()]
    blobs = sorted({line[2] for line in lines if line[0] != b"120000"})
    answer, released = git("cat-file", "--batch", given=b"\n".join(blobs) + b"\n"), set()
    while answer:
        head, _, rest = answer.partition(b"\n")
        size = int(head.split()[2])
        released.add(digest(rest[:size]))
        answer = rest[size + 1 :]
    assert len(released) == len(blobs) > 0
    assert released - published_editions() == set()


def test_a_server_that_starts_refreshes_the_installed_skill(tmp_path):
    """What an update does to an account that never thinks of the skill: the new package's server starts."""
    package_root = tmp_path / "site" / "limn"
    shutil.copytree(ROOT / "src" / "limn", package_root, ignore=shutil.ignore_patterns("tests", "__pycache__"))
    (package_root / "administration" / skill_service.EDITIONS).unlink()
    package(package_root / "administration")
    folder = put(tmp_path / "home" / AGENT_FOLDERS[0], OLD)
    put(tmp_path / "ms", {"notes.md": b"# Notes\n"})
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {key: value for key, value in os.environ.items() if not key.startswith(("LIMN_", "XDG_", "PYTHONPATH"))}
    command = [
        *(sys.executable, str(package_root / "server.py"), "--manuscript", str(tmp_path / "ms")),
        *("--doc", "nt=Notes:notes.md", "--state-dir", str(tmp_path / "state"), "--port", str(port)),
    ]
    log = tmp_path / "server.log"
    with (
        log.open("wb") as out,
        subprocess.Popen(command, stdout=out, stderr=out, env={**env, "HOME": str(tmp_path / "home")}) as server,
    ):
        try:
            answered = None
            deadline = time.monotonic() + 60
            while answered is None and server.poll() is None and time.monotonic() < deadline:
                try:
                    with urllib.request.urlopen("http://127.0.0.1:%d/api/version" % port, timeout=5) as answer:
                        answered = json.loads(answer.read())["name"]
                except OSError:
                    time.sleep(0.1)
        finally:
            server.terminate()
            server.wait(30)
    assert answered == "limn", log.read_text()
    assert contents(folder) == contents(SKILL)
