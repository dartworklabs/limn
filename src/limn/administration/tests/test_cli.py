"""The `limn` command surface: version, serve pass-through, help, and isolated token/member commands."""

import inspect
import json
import os
import subprocess
import sys
from importlib.metadata import distribution
from pathlib import Path

import pytest

from limn.runtime.args import serve_parser
from limn.runtime.startup import free_port

ROOT = Path(__file__).resolve().parents[4]
SRC = ROOT / "src"


def limn(*args, **kw):
    env = dict(os.environ, PYTHONPATH=str(SRC))
    return subprocess.run(
        [sys.executable, "-m", "limn", *args], capture_output=True, text=True, timeout=60, env=env, **kw, check=False
    )


def package_version():
    """The version installed for users of the command, independent of source layout."""
    return distribution("dartwork-limn").version


def test_version_command_prints_package_version():
    r = limn("version")
    assert r.returncode == 0
    assert r.stdout.strip() == "limn %s" % package_version()


@pytest.mark.parametrize("flag", ["--version", "-V"])
def test_version_flags(flag):
    assert limn(flag).stdout.strip() == "limn %s" % package_version()


def test_serve_version_flag_matches():
    r = limn("serve", "--version")
    assert r.returncode == 0
    assert r.stdout.strip() == "limn %s" % package_version()


def test_serve_help_lists_server_options():
    r = limn("serve", "--help")
    assert r.returncode == 0
    for opt in ("--manuscript", "--doc", "--port", "--state-dir", "--label", "--pdfjs-dir", "--version"):
        assert opt in r.stdout
    assert r.stdout.startswith("usage: limn serve")


def test_serve_help_says_what_every_option_does():
    """An option printed without a word of explanation leaves its unit and its default to a guess."""
    parser = serve_parser("Limn", "0", "figure,table")
    assert [a.option_strings for a in parser._actions if not a.help] == []


def test_serve_help_names_the_ports_and_the_defaults_the_server_uses():
    """The searched ports end where free_port stops, and the three build options say the value an omitted one has."""
    ports = inspect.signature(free_port).parameters
    parser = serve_parser("Limn", "0", "figure,table")
    texts = {option: a.help or "" for a in parser._actions for option in a.option_strings}
    assert f"{ports['start'].default}-{ports['end'].default - 1}" in texts["--port"]
    for option in ("--dpi", "--float-envs", "--build-timeout"):
        assert f"default {parser.get_default(option[2:].replace('-', '_'))}" in texts[option]


def test_serve_help_does_not_promise_agents_a_way_in_that_can_be_off():
    """`curl` with no header is refused under --no-agent-loopback, --auth trusted-proxy and a non-loopback --bind."""
    parser = serve_parser("Limn", "0", "figure,table")
    text = next(a.help or "" for a in parser._actions if "--allow" in a.option_strings)
    assert "always allowed" not in text
    assert "--no-agent-loopback" in text


def test_an_unknown_command_is_named_and_sent_to_the_overview():
    """A mistyped command says which word was wrong and where all commands are listed, not a part of the list."""
    r = limn("sevre", "--manuscript", ".")
    assert (r.returncode, r.stdout) == (2, "")
    assert r.stderr == "limn: unknown command: sevre (limn --help lists the commands)\n"


@pytest.mark.parametrize(
    ("line", "said"),
    [
        ("version extra", "limn: unknown argument: extra"),
        ("auto-update enabel", "limn: unknown auto-update command: enabel"),
        ("auto-update status paper", "limn: unknown argument: paper"),
        ("auto-update allow-viewer paper", "limn: allow-viewer needs INSTANCE, PROVIDER and LOGIN"),
        ("token mint paper", "limn: unknown token command: mint (create, path, list or revoke)"),
        ("token", "limn: token needs a command (create, path, list or revoke)"),
        ("member ad paper", "limn: unknown member command: ad (add, list, remove or role)"),
        ("doc ad paper", "limn: unknown doc command: ad (list, add, remove, build, pair, unpair or suggest)"),
        ("doc", "limn: doc needs a command (list, add, remove, build, pair, unpair or suggest)"),
        ("doc build paper", "limn: usage: limn doc build <name> <key> <path>"),
        ("list extra", "limn: unknown argument: extra"),
        ("add paper --port", "limn: --port needs a value"),
        ("add paper --mian x", "limn: unknown argument: --mian"),
        ("stop", "limn: a name is required"),
        ("tailnet-setup now", "limn: usage: limn tailnet-setup"),
    ],
)
def test_a_command_written_wrongly_says_what_it_takes_and_ends_with_2(tmp_path, line, said):
    """A script tells a wrong command line (2) from a command that could not be done (1), and a person reads on stderr
    which word was wrong. Nothing is written."""
    env = {"HOME": str(tmp_path), "PATH": os.environ["PATH"], "PYTHONPATH": str(SRC), "LC_ALL": "C.UTF-8"}
    r = subprocess.run(
        [sys.executable, "-m", "limn", *line.split()], capture_output=True, text=True, timeout=60, env=env, check=False
    )
    assert (r.returncode, r.stdout) == (2, ""), r.stderr
    assert r.stderr.startswith(said)
    assert not list(tmp_path.iterdir())


@pytest.mark.skipif(os.geteuid() == 0, reason="root may write to any folder")
@pytest.mark.parametrize(
    "line", ["token create --state-dir state --name a", "member add --state-dir state bob@example.com"]
)
def test_a_folder_that_cannot_be_written_is_named_without_a_number_of_the_system(tmp_path, line):
    """The person reads the path and the reason, not `[Errno 13]`."""
    (tmp_path / "state").mkdir(mode=0o500)
    env = {"HOME": str(tmp_path), "PATH": os.environ["PATH"], "PYTHONPATH": str(SRC), "LC_ALL": "C.UTF-8"}
    r = subprocess.run(
        [sys.executable, "-m", "limn", *line.split()],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        check=False,
        cwd=tmp_path,
    )
    assert (r.returncode, r.stdout) == (1, "")
    assert r.stderr.startswith("limn: ") and r.stderr.endswith(": Permission denied\n") and "Errno" not in r.stderr


def test_the_overview_says_a_build_root_is_for_typst_too():
    """`<build root>::<main.typ>` is accepted, so the text beside it does not say LaTeX only."""
    assert "LaTeX only" not in limn("--help").stdout


def test_help_shows_serve_and_instance_commands():
    r = limn("help")
    assert r.returncode == 0
    for word in ("limn serve", "limn version", "limn migrate", "limn add", "limn update", "limn status"):
        assert word in r.stdout


def test_server_reports_the_same_version_when_run_by_path():
    code = (
        "import importlib.util as u; s=u.spec_from_file_location('s', %r); m=u.module_from_spec(s); "
        "s.loader.exec_module(m); print(m.app_version())" % str(SRC / "limn" / "server.py")
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=False)
    assert r.stdout.strip() == package_version()


def test_installed_command_prints_package_version():
    """The installed command starts and reports its package version."""
    command = Path(sys.executable).with_name("limn")
    result = subprocess.run([str(command), "version"], capture_output=True, text=True, timeout=60, check=False)
    assert result.returncode == 0
    assert result.stdout.strip() == "limn %s" % package_version()


# Every `limn token` / `limn member` subcommand, run in one fresh interpreter in which importing limn.server fails (the
# None entry in sys.modules makes `import limn.server` raise ImportError, as a broken server or viewer part would). The
# script prints each exit status, then whether the server or the viewer assembly got imported.
NO_SERVER_SCRIPT = """
import json, sys
sys.modules["limn.server"] = None
from limn import cli
state = sys.argv[1]
calls = [
    ["token", "create", "--state-dir", state, "--name", "ci"],
    ["token", "list", "--state-dir", state],
    ["token", "path", "paper"],
    ["token", "revoke", "--state-dir", state, "ci"],
    ["member", "add", "--state-dir", state, "alice@example.com"],
    ["member", "list", "--state-dir", state],
    ["member", "role", "--state-dir", state, "alice@example.com", "viewer"],
    ["member", "remove", "--state-dir", state, "alice@example.com"],
]
codes = [cli.main(c) for c in calls]
print(json.dumps({"codes": codes, "loaded": sorted(m for m in sys.modules if m in ("limn.server", "limn.viewer.assemble") and sys.modules[m] is not None)}))
"""


def test_token_and_member_commands_run_without_the_server(tmp_path):
    """`limn token` and `limn member` never import limn.server: with the server unimportable every subcommand still
    exits 0, neither the server nor the viewer assembly it runs at import is loaded, and each change is audited."""
    env = dict(os.environ, PYTHONPATH=str(SRC), LIMN_CONFIG_DIR=str(tmp_path / "cfg"))
    r = subprocess.run(
        [sys.executable, "-c", NO_SERVER_SCRIPT, str(tmp_path / "state")],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        check=False,
    )
    assert r.returncode == 0, r.stderr
    result = json.loads(r.stdout.strip().splitlines()[-1])
    assert result == {"codes": [0] * 8, "loaded": []}
    actions = [json.loads(line)["action"] for line in (tmp_path / "state" / "audit.jsonl").read_text().splitlines()]
    assert actions == ["token_created", "token_revoked", "member_added", "member_role", "member_removed"]


class TestMemberCliLastOwner:
    """`limn member remove|role` refuse to leave an instance without an owner (owner's decision, 2026-11-22)."""

    @staticmethod
    def _members(tmp_path, *pairs):
        state = str(tmp_path / "state")
        for login, role in pairs:
            assert limn("member", "add", "--state-dir", state, login, "--role", role).returncode == 0
        return state

    @staticmethod
    def _roles(state):
        rows = json.loads((Path(state) / "people.json").read_text(encoding="utf-8"))["people"]
        return {x["login"]: x["role"] for x in rows}

    def test_member_remove_refuses_last_owner(self, tmp_path):
        state = self._members(tmp_path, ("a@example.com", "owner"), ("b@example.com", "editor"))
        r = limn("member", "remove", "--state-dir", state, "a@example.com")
        assert r.returncode == 1
        assert r.stderr.startswith("limn: ") and len(r.stderr.strip().splitlines()) == 1 and "a@example.com" in r.stderr
        assert self._roles(state) == {"a@example.com": "owner", "b@example.com": "editor"}

    def test_member_role_refuses_demoting_last_owner(self, tmp_path):
        state = self._members(tmp_path, ("a@example.com", "owner"))
        r = limn("member", "role", "--state-dir", state, "a@example.com", "viewer")
        assert r.returncode == 1
        assert r.stderr.startswith("limn: ") and len(r.stderr.strip().splitlines()) == 1
        assert self._roles(state) == {"a@example.com": "owner"}

    def test_add_new_owner_then_remove_old_works(self, tmp_path):
        state = self._members(tmp_path, ("a@example.com", "owner"))
        assert limn("member", "add", "--state-dir", state, "b@example.com", "--role", "owner").returncode == 0
        assert limn("member", "remove", "--state-dir", state, "a@example.com").returncode == 0
        assert self._roles(state) == {"b@example.com": "owner"}

    def test_two_owners_allow_demoting_one(self, tmp_path):
        state = self._members(tmp_path, ("a@example.com", "owner"), ("b@example.com", "owner"))
        assert limn("member", "role", "--state-dir", state, "a@example.com", "editor").returncode == 0
