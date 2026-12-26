"""Resolve a CLI instance or explicit state directory and bind the audit sink."""

import argparse
import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, TypeAlias

from limn.administration.instance_config_store import (
    CliError as CliError,
    NoConfig,
    config_file,
    env_get as env_get,
    xdg,
)
from limn.security.audit import append_audit, audit_action, audit_entry, os_actor

OptionSpec: TypeAlias = tuple[tuple[str, ...], dict[str, Any]]

# One CLI state change audit: (action, details) -> append to audit.jsonl as the OS account.
# The state writer calls it under its lock after the file change; I/O failure only warns.
AuditSink: TypeAlias = Callable[[str, Mapping[str, object]], object]


class Target(NamedTuple):
    """What a `limn token` or `limn member` command line names: the state folder to work on, the words after the
    instance, the instance (None with --state-dir: a plain `limn serve` has none, so no token file either), and the
    command's own options."""

    state: Path
    operands: list[str]
    instance: str | None
    options: argparse.Namespace


def instance_state_dir(name: str) -> Path:
    """STATE_DIR of instance <name>: $LIMN_CONFIG_DIR/<name>.env (default $XDG_CONFIG_HOME/limn; then the
    $LIMN_SOURCE_DIR copy), key STATE_DIR, default $LIMN_DATA_ROOT/<name> (default $XDG_DATA_HOME/limn)."""
    try:
        f = config_file(name)
    except NoConfig as missing:
        raise CliError("%s (or use --state-dir <dir>)" % missing) from missing
    state = env_get(f, "STATE_DIR")
    if state:
        return Path(state)
    data_root = Path(os.environ.get("LIMN_DATA_ROOT") or xdg("XDG_DATA_HOME", ".local/share") / "limn")
    return data_root / name


def unknown_command(group: str, given: str, takes: str) -> int:
    """Say that `limn <group>` has no such command, or that it needs one -> 2, the exit status of a command line that is
    written wrongly."""
    wrong = "unknown %s command: %s" % (group, given) if given else "%s needs a command" % group
    print("limn: %s (%s)" % (wrong, takes), file=sys.stderr)
    return 2


def split_target(
    prog: str,
    description: str,
    argv: Sequence[str],
    operands: Sequence[str] = (),
    extra: Sequence[OptionSpec] | None = None,
) -> Target:
    """Parses '<instance> <positionals...> [options]' or '--state-dir DIR <positionals...> [options]'
    -> Target. operands names the positionals after the instance and description says what the command does, for its
    usage text. extra adds options (OptionSpec).

    -h and --help print the usage and exit 0. Wrong usage - no instance, or not one positional per operand - exits through argparse (usage on stderr, status 2);
    an invalid or unconfigured instance name raises CliError."""
    after = "".join(f" {operand}" for operand in operands)
    ap = argparse.ArgumentParser(
        usage=f"{prog} <instance>{after} [options]\n       {prog} --state-dir <dir>{after} [options]",
        description=description,
    )
    ap.add_argument(
        "--state-dir", metavar="<dir>", help="state directory of a plain `limn serve` instead of an instance name"
    )
    for args, kw in extra or []:
        ap.add_argument(*args, **kw)
    ap.add_argument("args", nargs="*", help=argparse.SUPPRESS)
    ns = ap.parse_intermixed_args(argv)
    pos: list[str]
    instance = None
    pos = list(ns.args)
    if ns.state_dir:
        state = Path(ns.state_dir).expanduser().resolve()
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
    return Target(state, pos, instance, ns)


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
