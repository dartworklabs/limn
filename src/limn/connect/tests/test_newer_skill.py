"""`limn skill` on a computer that is connected to a home of a newer version."""

import time

import pytest

from limn import __version__
from limn.connect.home_answer_parse import release, version_answer

from helpers_computer import Computer
from helpers_fake_home import TOKEN, FakeHome, serving

NEWER = "%d.0.0" % (int(__version__.split(".")[0]) + 1)
UV = """#!/bin/sh
echo "$PWD $LIMN_SKILL_AS_IT_IS $*" >> "$HOME/uv-ran"
[ -e "$HOME/broken" ] && exit 1
case "$*" in *@v9999.*) exit 1;; esac
echo "the newer text"
"""


@pytest.fixture
def home():
    """A fake home that answers."""
    with serving(FakeHome()) as served:
        yield served


@pytest.fixture
def computer(tmp_path, home):
    """A computer connected to the home, with a uv that notes how it was called."""
    made = Computer(tmp_path)
    (made.bin / "uv").write_text(UV)
    (made.bin / "uv").chmod(0o755)
    assert made.limn("connect", home.address, "--code", "GOOD-CODE", "--skill", "none").returncode == 0
    home.seen.clear()
    return made


def asked_of_uv(computer: Computer) -> list[str]:
    """Each run of uv: its folder, what tells the release to print its own text, and its arguments."""
    ran = computer.home / "uv-ran"
    return ran.read_text().splitlines() if ran.exists() else []


@pytest.mark.parametrize("file", ["SKILL.md", "references/serving.md", "references/not-here-yet.md"])
def test_the_text_of_a_newer_home_comes_from_limns_own_release(computer, home, file):
    """The home says a number; the release on GitHub says what to do. A file that only the newer one has is had too."""
    home.version = NEWER
    ran = computer.limn("skill", file)
    assert (ran.returncode, ran.stdout) == (0, "the newer text\n")
    assert NEWER in ran.stderr and __version__ in ran.stderr and ran.stderr.count("\n") == 1
    source = "git+https://github.com/dartworklabs/limn@v%s" % NEWER
    assert asked_of_uv(computer) == ["/ 1 tool run --from %s limn skill %s" % (source, file)]
    (seen,) = home.seen
    assert (seen.path, seen.headers["authorization"]) == ("/api/version", "Bearer " + TOKEN)


@pytest.mark.parametrize(
    "version",
    [__version__, "0.0.1", "", "9", "99.0.0.dev1", "99.0.0 --with evil", "9.0.0\n", "٩.0.0", "99999.0.0", None],
)
def test_an_older_an_equal_and_an_odd_version_change_nothing(computer, home, version):
    """Nothing of what a home says reaches a command but three numbers."""
    home.version = version
    ran = computer.limn("skill")
    assert (ran.returncode, ran.stderr, asked_of_uv(computer)) == (0, "", [])
    assert ran.stdout.startswith("---\nname: limn\n") and "## Processing pins" in ran.stdout


def test_without_the_release_this_versions_text_is_printed_and_the_reason_told(computer, home):
    """No network to GitHub, no such release, or no uv: an older text is better than none."""
    home.version = NEWER
    (computer.home / "broken").touch()
    for _ in range(2):
        ran = computer.limn("skill")
        assert (ran.returncode, "## Processing pins" in ran.stdout) == (0, True)
        assert "did not come" in ran.stderr
        (computer.bin / "uv").unlink(missing_ok=True)


def test_the_newest_of_several_homes_counts_and_a_silent_one_holds_nobody_up(computer, home):
    """One is older, one never answers, one is newer."""
    with serving(FakeHome(version=NEWER)) as newer, serving(FakeHome()) as silent:
        for other in (newer, silent):
            assert computer.limn("connect", other.address, "--code", "GOOD-CODE", "--skill", "none").returncode == 0
        silent.instead["/api/version"] = lambda _handler: time.sleep(5)
        began = time.monotonic()
        ran = computer.limn("skill")
        assert ran.stdout == "the newer text\n"
        assert time.monotonic() - began < 4.9


def test_a_version_that_was_never_released_hides_no_real_one(computer, home):
    """One home tells a number that nobody released. What another one runs is asked for next, and no third."""
    home.version = NEWER
    with serving(FakeHome(version="9999.0.0")) as odd, serving(FakeHome(version="9999.0.1")) as odder:
        assert computer.limn("connect", odd.address, "--code", "GOOD-CODE", "--skill", "none").returncode == 0
        ran = computer.limn("skill")
        assert (ran.stdout, ran.stderr.count("\n")) == ("the newer text\n", 1)
        assert "the skill of %s" % NEWER in ran.stderr
        assert computer.limn("connect", odder.address, "--code", "GOOD-CODE", "--skill", "none").returncode == 0
        ran = computer.limn("skill")
        assert ("## Processing pins" in ran.stdout, "did not come" in ran.stderr) == (True, True)
        assert len(asked_of_uv(computer)) == 4


@pytest.mark.parametrize("missing", ["bash", "connections"])
def test_a_computer_that_cannot_ask_has_this_versions_text(computer, home, missing):
    """The address is this computer's own, so who listens there is looked up with a tool; or the tokens cannot be read."""
    home.version = NEWER
    if missing == "connections":
        folder = next((computer.home / ".config" / "limn").rglob("*.token")).parent
        folder.chmod(0)
        ran = computer.limn("skill")
        folder.chmod(0o700)
    else:
        ran = computer.limn("skill", PATH=str(computer.bin))
    assert (ran.returncode, "## Processing pins" in ran.stdout) == (0, True)
    assert ran.stderr.count("\n") == 1


def test_the_release_that_is_asked_asks_nobody(computer, home):
    """Or two versions could send each other round for ever."""
    home.version = NEWER
    ran = computer.limn("skill", LIMN_SKILL_AS_IT_IS="1")
    assert ("## Processing pins" in ran.stdout, home.seen, asked_of_uv(computer)) == (True, [], [])


def test_installing_writes_this_versions_own(computer, home):
    """A copy is kept at the version of the server beside it."""
    home.version = NEWER
    assert computer.limn("skill", "--install", str(computer.home / "s")).returncode == 0
    assert "## Processing pins" in (computer.home / "s" / "SKILL.md").read_text()
    assert asked_of_uv(computer) == []


def test_releases_are_compared_as_numbers():
    """0.10 comes after 0.9."""
    assert release("0.10.0") > release("0.9.12")
    assert version_answer(b'{"name": "other", "version": "9.0.0"}') is None
