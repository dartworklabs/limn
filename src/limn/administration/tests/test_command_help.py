"""`--help` on every `limn` command: the command list comes from the code that dispatches, never from a copy of it.

A command added to cli.py, instances.sh, `limn doc`, `limn token`, `limn member` or `limn auto-update` without usage
text fails here, because the names below are read from those dispatchers. The command lines the documents tell a person or
an agent to type are held against the same help, and the operator guide's command table against the same list.
"""

import ast
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
SRC = ROOT / "src"
ADMINISTRATION = SRC / "limn" / "administration"


def compared_names(source: Path, function: str, subject: str) -> set[str]:
    """The string constants that function `function` of module `source` compares the expression `subject` with."""
    tree = ast.parse(source.read_text(encoding="utf-8"))
    body = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == function)
    return {
        constant.value
        for node in ast.walk(body)
        if isinstance(node, ast.Compare) and ast.unparse(node.left) == subject
        for side in node.comparators
        for constant in ast.walk(side)
        if isinstance(constant, ast.Constant) and isinstance(constant.value, str)
    }


def case_labels(source: Path, function: str) -> set[str]:
    """The case labels of shell function `function` that call another function: `list | ls) cmd_list`."""
    text = source.read_text(encoding="utf-8")
    body = re.search(rf"^{function}\(\) {{\n(.*?)^}}", text, re.MULTILINE | re.DOTALL)
    assert body is not None
    rows = re.findall(r"^ +([\w| -]+)\) (?:cmd_|ensure_|auto_)\w+", body[1], re.MULTILINE)
    return {label.strip() for row in rows for label in row.split("|")}


def public(names: set[str]) -> list[str]:
    """The names a person types: without flags, the empty command, `help`, and internal `_` commands."""
    return sorted(name for name in names if name and name != "help" and name[0] not in "-_")


def every_command() -> list[tuple[str, ...]]:
    """Each command and each subcommand the dispatchers accept, aliases included."""
    groups = {
        "doc": case_labels(ADMINISTRATION / "instance_documents.sh", "cmd_doc"),
        "token": compared_names(ADMINISTRATION / "tokens.py", "cmd_token", "sub"),
        "member": compared_names(ADMINISTRATION / "members.py", "cmd_member", "sub"),
        "auto-update": compared_names(ADMINISTRATION / "update_schedule_service.py", "_misused", "command"),
    }
    top = compared_names(SRC / "limn" / "cli.py", "main", "cmd") | case_labels(ADMINISTRATION / "instances.sh", "main")
    return [(name,) for name in public(top)] + [
        (group, name) for group, names in groups.items() for name in public(names)
    ]


COMMANDS = every_command()
ALIASES = {("ls",): "list", ("rm",): "remove", ("member", "ls"): "list", ("token", "rm"): "revoke"}


def limn(home: Path, *args: str, path: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run `limn` with an empty home and no LIMN_* or XDG_* setting of the machine running the test."""
    env = {key: value for key, value in os.environ.items() if not key.startswith(("LIMN_", "XDG_"))}
    env.update(PYTHONPATH=str(SRC), HOME=str(home), PYTHONDONTWRITEBYTECODE="1")
    if path is not None:
        env["PATH"] = path
    return subprocess.run(
        [sys.executable, "-m", "limn", *args], capture_output=True, text=True, timeout=60, env=env, check=False
    )


def named(command: tuple[str, ...]) -> str:
    """The name the usage text gives the command: an alias is explained under the name it stands for."""
    return ALIASES.get(command, "remove" if command[-1] == "rm" else command[-1])


def usage_names(output: str, command: tuple[str, ...]) -> bool:
    """Does the usage text start with this command, subcommand included? `limn auto-update` has one text for its six
    subcommands, whose first line lists each of them."""
    words = ("limn", *command[:-1], named(command))
    if command[0] == "auto-update":
        first = output.split("\n\n")[0]
        return (
            first.startswith("usage: limn auto-update")
            and re.search(rf"(?<![\w-]){words[-1]}(?![\w-])", first) is not None
        )
    return re.match(rf"usage: {re.escape(' '.join(words))}(?![\w-])", output) is not None


def typed_commands(text: str) -> list[tuple[str, ...]]:
    """The words of each `limn ...` a Markdown text gives to type: a code span, or a line of a fenced block (one that ends
    in a backslash goes on), up to a pipe, a semicolon or a comment. Quoted words count as one empty word."""
    found, fenced, held = [], False, ""
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced, held = not fenced, ""
            continue
        held += line.strip().removesuffix("\\") + " "
        if fenced and line.rstrip().endswith("\\"):
            continue
        spans = [held] if fenced else re.findall(r"`(limn [^`]*)`", held)
        for span in spans:
            bare = re.sub(r"'[^']*'|\"[^\"]*\"", "''", span)
            found += [tuple(m.split()) for m in re.findall(r"(?<![\w./@~-])limn ([a-z][^|;&#`]*)", bare)]
        held = ""
    return found


def documents() -> list[Path]:
    """What tells a person or an agent which command to type: both READMEs, the skill and the Handbook."""
    skill = sorted((ROOT / "skills" / "limn").rglob("*.md"))
    return [ROOT / "README.md", ROOT / "README.ko.md", *skill, *sorted((ROOT / "docs" / "handbook").glob("*.md"))]


def test_the_documents_type_only_commands_and_options_that_the_help_knows(tmp_path):
    """A command line copied out of a document is not refused for an option or a command that is no more."""
    names = {name for name, *_ in COMMANDS} | {"help"}
    groups = {command[0] for command in COMMANDS if len(command) > 1}
    texts: dict[tuple[str, ...], str] = {}
    unknown = []
    for path in documents():
        for words in typed_commands(path.read_text(encoding="utf-8")):
            grouped = words[0] in groups and len(words) > 1 and re.fullmatch("[a-z][a-z-]*", words[1])
            if words[0].strip(",.:") not in names or (grouped and words[:2] not in COMMANDS):
                unknown.append(f"{path.name}: limn {' '.join(words)}")
                continue
            command = words[:2] if words[:2] in COMMANDS or words[0] == "para" else words[:1]
            for option in (word.strip("[](),.").split("=")[0] for word in words if re.match(r"\[?--[a-z]", word)):
                if command not in texts:
                    texts[command] = limn(tmp_path, *command, "--help").stdout
                if not re.search(rf"(?<![\w-]){re.escape(option)}(?![\w-])", texts[command]) and option != "--help":
                    unknown.append(f"{path.name}: limn {' '.join(command)} {option}")
    assert len(texts) > 10
    assert sorted(set(unknown)) == []


def test_the_operator_guide_lists_every_command():
    """docs/handbook/instances.md §명령 has a row that names each command a person can type, subcommands included."""
    guide = (ROOT / "docs" / "handbook" / "instances.md").read_text(encoding="utf-8")
    section = guide.split("\n## 명령\n")[1].split("\n## ")[0]
    rows = [line.split(" | ")[0] for line in section.splitlines() if line.startswith("| `")]
    missing = [
        " ".join(command)
        for command in COMMANDS
        if not any(
            re.search(rf"\blimn {command[0] if len(command) > 1 else named(command)}(?![\w-])", row)
            and re.search(rf"[ `(]{re.escape(named(command))}(?![\w-])", row)
            for row in rows
        )
    ]
    assert missing == []


def test_the_command_list_is_read_from_every_dispatcher():
    """A dispatcher whose shape the readers above no longer match would leave its commands untested."""
    assert {("add",), ("ls",), ("serve",), ("version",), ("update",), ("migrate",)} <= set(COMMANDS)
    assert {("doc", "build"), ("doc", "rm"), ("token", "create"), ("member", "role")} <= set(COMMANDS)
    assert {("auto-update", "enable"), ("auto-update", "allow-viewer")} <= set(COMMANDS)


@pytest.mark.parametrize("flag", ["--help", "-h"])
@pytest.mark.parametrize("command", COMMANDS, ids=" ".join)
def test_help_prints_the_usage_of_that_command_and_changes_nothing(tmp_path, command, flag):
    """Usage on stdout that names the command, exit 0, nothing on stderr and nothing written to the home folder."""
    r = limn(tmp_path, *command, flag)
    assert (r.returncode, r.stderr) == (0, "")
    assert usage_names(r.stdout, command)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "command",
    [
        ("add", "paper", "--manuscript", "/nowhere"),
        ("stop", "paper"),
        ("update", "--dry-run", "--no-restart", "--ref"),
        ("doc", "add", "paper"),
        ("token", "revoke", "paper"),
    ],
    ids=" ".join,
)
def test_help_after_other_arguments_wins_over_running_the_command(tmp_path, command):
    """`limn stop paper --help` explains stop; it neither stops the instance nor looks its config up."""
    r = limn(tmp_path, *command, "--help")
    assert (r.returncode, r.stderr) == (0, "")
    assert r.stdout.startswith(f"usage: limn {command[0]}")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(("command", "fact"), [("remove", "token file"), ("update", "another update is running")])
def test_help_names_what_the_command_leaves_or_refuses(tmp_path, command, fact):
    """The kept token still works, and an update that ends with 1 because of another one has not failed."""
    assert fact in " ".join(limn(tmp_path, command, "--help").stdout.split())


@pytest.mark.parametrize("command", COMMANDS, ids=" ".join)
def test_help_needs_neither_bash_nor_systemd(tmp_path, command):
    """The usage of an instance command prints on a machine whose PATH holds no program at all."""
    r = limn(tmp_path, *command, "--help", path=str(tmp_path / "empty"))
    assert (r.returncode, r.stderr) == (0, "")
    assert usage_names(r.stdout, command)


def test_the_command_overview_needs_no_bash(tmp_path):
    """`limn --help` lists the Python commands, and says why the instance commands are missing, without bash."""
    r = limn(tmp_path, "--help", path=str(tmp_path / "empty"))
    assert (r.returncode, r.stderr) == (0, "")
    assert "limn demo" in r.stdout
    assert "need bash" in r.stdout


def test_the_command_overview_reads_without_korean(tmp_path):
    """`limn help` is English to its last word: a reference to a Handbook page names the file and says it is in Korean,
    rather than a Korean section title that a reader can neither read nor look for."""
    r = limn(tmp_path, "help")
    assert (r.returncode, r.stderr) == (0, "")
    assert "docs/handbook/instances.md, in Korean" in r.stdout
    assert [line for line in r.stdout.splitlines() if re.search("[가-힣]", line)] == []


@pytest.mark.parametrize(
    "command", [("nonsense",), ("doc", "nonsense"), ("doc", "ls"), ("token", "nonsense"), ("auto-update", "x")]
)
def test_help_on_an_unknown_command_still_fails(tmp_path, command):
    """A mistyped name is not answered with another command's usage and success."""
    assert limn(tmp_path, *command, "--help").returncode != 0
