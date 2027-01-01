"""Where a command that connects an account to a server puts the agent skill."""

import re
from pathlib import Path

import pytest

from limn.administration import skill_service
from limn.administration.skill_agents_service import has_agent_skill, install_agent_skills
from limn.administration.skill_service import digest, read_skill, read_stub, stub_editions

CLAUDE, CODEX, SHARED = (".claude/skills/limn", ".codex/skills/limn", ".agents/skills/limn")
STUB = read_stub()["SKILL.md"]


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    """An account's empty home folder."""
    made = tmp_path / "home"
    made.mkdir()
    monkeypatch.setenv("HOME", str(made))
    return made


def skills(root: Path) -> list[str]:
    """The folders under root with a skill."""
    return sorted(str(path.parent.relative_to(root)) for path in root.rglob("SKILL.md"))


@pytest.mark.parametrize(
    ("there", "installed"), [([], [SHARED]), ([".codex"], [SHARED]), ([".claude"], [SHARED, CLAUDE])]
)
def test_each_agent_of_the_account_finds_the_skill_once(home, there, installed):
    """Codex and most others read the shared folder, Claude Code its own. A second run changes nothing."""
    for name in there:
        (home / name).mkdir()
    assert not has_agent_skill(home)
    said = install_agent_skills(home)
    assert skills(home) == sorted(installed)
    assert len(said) == len(installed)
    assert has_agent_skill(home)
    assert install_agent_skills(home) == ()


def test_a_project_gets_its_own_and_the_account_none(home, tmp_path):
    """Claude Code's too when the person has it, or the project does."""
    (home / ".claude").mkdir()
    install_agent_skills(tmp_path / "paper")
    assert skills(tmp_path / "paper") == [SHARED, CLAUDE]
    assert skills(home) == []


def test_a_copy_that_limn_published_becomes_the_stub(home):
    """It would stay at its version otherwise. Codex keeps the one it has and gets no second."""
    for name in (CLAUDE, CODEX):
        skill_service.install_skill(read_skill(), home / name, force=False)
    assert len(install_agent_skills(home)) == 2
    assert skills(home) == [CLAUDE, CODEX]
    assert {(home / name / "SKILL.md").read_bytes() for name in (CLAUDE, CODEX)} == {STUB}


def test_an_edited_one_stays_and_the_person_hears_of_it(home):
    """Whoever wrote it meant it."""
    shared = home / SHARED
    shared.mkdir(parents=True)
    (shared / "SKILL.md").write_text("My own rules")
    (said,) = install_agent_skills(home)
    assert "edited" in said
    assert (shared / "SKILL.md").read_text() == "My own rules"


def test_a_folder_that_cannot_be_written_is_a_line_and_no_error(home):
    """The connection stands without the skill."""
    (home / ".claude").mkdir()
    (home / ".claude" / "skills").write_text("")
    said = install_agent_skills(home)
    assert ["not installed" in line for line in said] == [False, True]


def test_a_link_belongs_to_whoever_made_it(home, tmp_path):
    """A skill manager keeps its own copy. One whole folder may be a link to the other's: then one is written."""
    managed = tmp_path / "managed"
    managed.mkdir()
    for name in (CLAUDE, SHARED):
        (home / name).parent.mkdir(parents=True)
        (home / name).symlink_to(managed)
    assert install_agent_skills(home) == ()
    assert list(managed.iterdir()) == []
    project = tmp_path / "paper"
    (project / ".agents" / "skills").mkdir(parents=True)
    (project / ".claude").mkdir()
    (project / ".claude" / "skills").symlink_to("../.agents/skills")
    assert len(install_agent_skills(project)) == 1


def test_the_stub_is_found_for_the_same_words_as_the_skill_and_is_listed():
    """An agent picks a skill by its description. An unlisted text would look edited and stay for ever."""
    head = re.compile(rb"---\n.*?\n---\n", re.DOTALL)
    found, whole = head.match(STUB), head.match(read_skill()["SKILL.md"])
    assert found is not None and whole is not None
    assert found[0] == whole[0]
    assert digest(STUB) in stub_editions(), "add %s to %s, and keep the lines there" % (
        digest(STUB),
        skill_service.STUB_EDITIONS,
    )
