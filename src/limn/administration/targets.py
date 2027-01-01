"""Resolve a CLI instance or explicit state directory and bind the audit sink."""

import argparse
import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import NamedTuple, TypeAlias

from limn.administration.instance_config_store import (
    CliError as CliError,
    NoConfig,
    config_file,
    env_get as env_get,
    xdg,
)
from limn.security.audit import append_audit, audit_action, audit_entry, os_actor

# One CLI state change audit: (action, details) -> append to audit.jsonl as the OS account.
# The state writer calls it under its lock after the file change; I/O failure only warns.
AuditSink: TypeAlias = Callable[[str, Mapping[str, object]], object]


class Target(NamedTuple):
    """What a `limn token` or `limn member` command line names: the state folder to work on, the words after the
    instance, and the instance (None with --state-dir: a plain `limn serve` has none, so no token file either)."""

    state: Path
    operands: list[str]
    instance: str | None


class TargetOptions(argparse.Namespace):
    """The options every such command has, as argparse fills them in; a command with options of its own adds them in a
    subclass. args is no list while it is empty: before Python 3.12 parse_intermixed_args warns of one."""

    state_dir: str | None = None
    args: Sequence[str] = ()


def instance_state_dir(name: str) -> Path:
    """STATE_DIR of instance <name>: $LIMN_CONFIG_DIR/<name>.env (default $XDG_CONFIG_HOME/limn; then the
    $LIMN_SOURCE_DIR copy), key STATE_DIR, default $LIMN_DATA_ROOT/<name> (default $XDG_DATA_HOME/limn). Of a home of
    many papers (KIND=home) it is the folder in there that holds its people and tokens."""
    try:
        f = config_file(name)
    except NoConfig as missing:
        raise CliError("%s (or use --state-dir <dir>)" % missing) from missing
    state = env_get(f, "STATE_DIR")
    if state:
        return Path(state) / "access" if env_get(f, "KIND") == "home" else Path(state)
    data_root = Path(os.environ.get("LIMN_DATA_ROOT") or xdg("XDG_DATA_HOME", ".local/share") / "limn")
    return data_root / name


def unknown_command(group: str, given: str, takes: str) -> int:
    """Say that `limn <group>` has no such command, or that it needs one -> 2, the exit status of a command line that is
    written wrongly."""
    wrong = "unknown %s command: %s" % (group, given) if given else "%s needs a command" % group
    print("limn: %s (%s)" % (wrong, takes), file=sys.stderr)
    return 2


def target_parser(prog: str, description: str, operands: Sequence[str] = ()) -> argparse.ArgumentParser:
    """The parser of '<instance> <operands...> [options]' or '--state-dir DIR <operands...> [options]', to which a
    command adds its own options. operands names the words after the instance and description says what the command
    does, for the usage text."""
    after = "".join(f" {operand}" for operand in operands)
    ap = argparse.ArgumentParser(
        usage=f"{prog} <instance>{after} [options]\n       {prog} --state-dir <dir>{after} [options]",
        description=description,
    )
    ap.add_argument(
        "--state-dir", metavar="<dir>", help="state directory of a plain `limn serve` instead of an instance name"
    )
    ap.add_argument("args", nargs="*", help=argparse.SUPPRESS)
    return ap


def read_target(
    ap: argparse.ArgumentParser, argv: Sequence[str], options: TargetOptions, operands: Sequence[str] = ()
) -> Target:
    """Parse argv with target_parser's ap -> Target; what was given of the options is in options afterwards.

    -h and --help print the usage and exit 0. Wrong usage - no instance, or not one positional per operand - exits through argparse (usage on stderr, status 2);
    an invalid or unconfigured instance name raises CliError."""
    ap.parse_intermixed_args(argv, options)
    instance = None
    pos = list(options.args)
    if options.state_dir:
        state = Path(options.state_dir).expanduser().resolve()
    else:
        if not pos:
            ap.error("an instance name (or --state-dir <dir>) is required")
        instance = pos.pop(0)
        state = instance_state_dir(instance)
    if len(pos) != len(operands):
        ap.error(
            "expected %d argument(s) after the instance, got %d: %s"
            % (len(operands), len(pos), " ".join(pos) or "(none)")
        )
    return Target(state, pos, instance)


def split_target(prog: str, description: str, argv: Sequence[str], operands: Sequence[str] = ()) -> Target:
    """The target of a command without options of its own: target_parser and read_target in one."""
    return read_target(target_parser(prog, description, operands), argv, TargetOptions(), operands)


def missing_note(state: Path) -> str:
    """What the answer that something is not in the state folder adds when the folder itself is not there, "" when it
    is: `limn token create` and `limn member add` make the folder, so its absence is no error, but the reader may have
    a drive to mount."""
    if state.is_dir():
        return ""
    return " - that folder is not there: the instance was never started, or the drive it is on is not mounted"


def cli_audit(state: Path) -> Callable[[str, Mapping[str, object]], bool]:
    """The audit sink of `limn token` / `limn member` on state (AuditSink): each change becomes one
    audit.jsonl line (limn.security.audit) as the OS account running the command (os_actor), via "cli", stamped with the clock
    when it is recorded. The action is narrowed by audit_action (ValueError for one limn.security.audit does not name - a
    defect of the caller). A failed write only warns on stderr and returns False, as append_audit does."""

    def record(action: str, details: Mapping[str, object]) -> bool:
        """Append one audit line for action with details."""
        return append_audit(state, audit_entry(audit_action(action), os_actor(), "cli", details, time.time()))

    return record
