"""Where a command that connects an account to a server puts the agent skill."""

from pathlib import Path

import pytest

from limn.administration.skill_agents_service import install_agent_skills

CLAUDE, CODEX, SHARED = (".claude/skills/limn", ".codex/skills/limn", ".agents/skills/limn")


@pytest.mark.parametrize(
    ("there", "installed"),
    [
        ([], [SHARED]),
        ([".claude"], [CLAUDE]),
        ([".codex"], [CODEX]),
        ([".claude", ".codex"], [CLAUDE, CODEX]),
        ([".agents"], [SHARED]),
    ],
)
def test_each_agent_of_the_account_gets_the_skill_once(tmp_path, monkeypatch, there, installed):
    """An account with no agent known here gets it in the shared folder, and a second run changes nothing."""
    monkeypatch.setenv("HOME", str(tmp_path))
    for name in there:
        (tmp_path / name).mkdir()
    said = install_agent_skills()
    assert [str(path.parent.relative_to(tmp_path)) for path in sorted(tmp_path.rglob("SKILL.md"))] == installed
    assert len(said) == len(installed)
    assert install_agent_skills() == ()


def test_codex_reads_the_shared_copy_and_an_old_or_edited_one_is_told(tmp_path, monkeypatch):
    """A file somebody edited stays, and the person hears of it."""
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".codex").mkdir()
    shared = tmp_path / SHARED
    shared.mkdir(parents=True)
    (shared / "SKILL.md").write_text("My own rules")
    (said,) = install_agent_skills()
    assert "edited" in said
    assert (shared / "SKILL.md").read_text() == "My own rules"
    assert not (tmp_path / CODEX).exists()


def test_a_folder_that_cannot_be_written_is_a_line_and_no_error(tmp_path, monkeypatch):
    """The connection stands without the skill."""
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "skills").write_text("")
    (said,) = install_agent_skills()
    assert "not installed" in said


def test_a_link_belongs_to_whoever_made_it(tmp_path, monkeypatch):
    """A skill manager keeps its own copy."""
    monkeypatch.setenv("HOME", str(tmp_path))
    managed = tmp_path / "managed"
    managed.mkdir()
    link = Path(tmp_path / CLAUDE)
    link.parent.mkdir(parents=True)
    link.symlink_to(managed)
    assert install_agent_skills() == ()
    assert list(managed.iterdir()) == []
