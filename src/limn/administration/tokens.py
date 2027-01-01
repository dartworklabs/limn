"""The `limn token` command and saved-token transaction."""

import argparse
import shlex
import sys
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from pathlib import Path

from limn.administration import token_files, token_state
from limn.administration.answer_output_service import hand_over
from limn.administration.instance_config_store import config_file, env_get, new_token_command
from limn.administration.targets import (
    CliError,
    Target,
    TargetOptions,
    cli_audit,
    missing_note,
    read_target,
    split_target,
    target_parser,
    unknown_command,
)
from limn.platform.private_token import NoTokenFile, RefusedTokenFile, StoredToken, read_private_token
from limn.platform.text import one_reason
from limn.security.token_parse import TokenRow


class CreateOptions(TargetOptions):
    """The options of `limn token create`."""

    name: str | None = None
    save: bool = False
    force: bool = False
    print: bool = False


class PathOptions(argparse.Namespace):
    """The words of `limn token path`."""

    instance: str = ""


@contextmanager
def temporary_token(state: Path, name: str) -> Generator[str]:
    """An agent token of the server on `state`, revoked when the `with` block ends however it ends."""
    _, plain = token_state.token_create(state, name, cli_audit(state))
    try:
        yield plain
    finally:
        token_state.token_revoke(state, name, cli_audit(state))


def create_saved_token(target: Target, options: CreateOptions) -> int:
    """`limn token create <instance> --save`: check the target, create the token, write it to the token file.

    Every check runs before the token exists, and a failed write revokes the new token again, so a failure never
    leaves a valid token nobody holds. The token is printed only with --print."""
    from limn.security import access

    state, _, instance = target
    if instance is None:
        raise CliError(
            "--save needs an instance name: the token file is <config dir>/<instance>.token "
            "(see limn token path <instance>)"
        )
    path = token_files.token_file_path(instance)
    previous = token_files.read_token_file(path) if options.force else None
    refusal = token_files.save_refusal(token_files.inspect_save_target(path), path, options.force)
    if refusal:
        raise CliError(refusal)
    entry, plain = token_state.token_create(state, options.name, cli_audit(state))
    try:
        token_files.write_token_file(path, plain, replace=options.force)
    except OSError as e:
        try:
            token_state.token_revoke(state, entry["id"], cli_audit(state))
        except (OSError, ValueError) as undo:
            raise CliError(
                "could not write %s: %s - and could not revoke the new token (%s), so it is still valid; "
                "revoke it: limn token revoke %s %s" % (path, e, undo, instance, entry["id"])
            ) from e
        raise CliError("could not write %s: %s - the new token %s was revoked again" % (path, e, entry["id"])) from e
    lost, shown = None, ", not printed"
    if options.print:
        lost, shown = _print_token(plain), ""
    print(
        "limn: created token %s (name %s) in %s" % (entry["id"], entry["name"], state / "tokens.json"), file=sys.stderr
    )
    quoted = shlex.quote(str(path))
    print(
        "limn: saved it to %s (mode 0600)%s. Agents on this machine send it with\n"
        "        curl --noproxy '*' -H \"Authorization: Bearer $(cat %s)\" %s/pins.md\n"
        "      A running server accepts it on the next request." % (path, shown, quoted, _loopback_address(instance)),
        file=sys.stderr,
    )
    if previous:
        old = [t for t in access.load_tokens(state) if t["hash"] == access.token_hash(previous)]
        if old:
            print(
                "limn: the token that was in the file (id %s, name %s) is still valid - revoke it if nothing else "
                "uses it: limn token revoke %s %s" % (old[0]["id"], old[0]["name"], instance, old[0]["id"]),
                file=sys.stderr,
            )
    if lost:
        raise CliError("the token could not be printed: %s. It is in %s" % (lost, path))
    return 0


def _print_token(plain: str) -> str | None:
    """Print a new token -> None, or why it reached nobody."""
    try:
        hand_over(plain)
    except OSError as lost:
        return one_reason(lost)
    return None


def _loopback_address(instance: str) -> str:
    """Where agents on this machine reach the instance, for a line to copy: `<base>` when its config has no port."""
    port = env_get(config_file(instance), "PORT")
    return "http://127.0.0.1:%s" % port if port and port.isascii() and port.isdigit() else "<base>"


def _with_what_address(instance: str | None) -> str:
    """Where the base address of the line with the token comes from: a home has one for each of its papers."""
    if instance is None:
        return ""
    if env_get(config_file(instance), "KIND") == "home":
        return " with a paper's address: what `limn url %s` prints, then p/<paper>" % instance
    return " with the address that `limn snippet %s` prints" % instance


def _print_new_token(state: Path, instance: str | None, entry: TokenRow, plain: str) -> int:
    """`limn token create` without --save: print the token just created, this once. One that could not be printed is
    revoked again, since nobody holds it."""
    if lost := _print_token(plain):
        token_state.token_revoke(state, entry["id"], cli_audit(state))
        raise CliError("the token could not be printed: %s - the new token %s was revoked again" % (lost, entry["id"]))
    print(
        "limn: created token %s (name %s) in %s" % (entry["id"], entry["name"], state / "tokens.json"),
        file=sys.stderr,
    )
    print(
        "limn: this is the only time the token is shown; only its hash is stored. Give it to the agent%s, e.g.\n"
        "        export LIMN_TOKEN=<the token above>\n"
        '        curl -s -H "Authorization: Bearer $LIMN_TOKEN" <base>/pins.md\n'
        "      A running server accepts it on the next request." % _with_what_address(instance),
        file=sys.stderr,
    )
    return 0


def _create_token(argv: Sequence[str]) -> int:
    """`limn token create`: a new token, printed once or written to the instance's token file (--save)."""
    ap = target_parser(
        "limn token create",
        "Create an API token for an agent. The server stores only its hash. The token itself is printed once, or "
        "with --save written to the token file of an instance, readable by this account alone.",
    )
    ap.add_argument("--name", help="token name (default agent, agent-2, ...)")
    ap.add_argument(
        "--save",
        action="store_true",
        help="write the token to the instance's token file (limn token path) instead of printing it; needs "
        "an instance name, not --state-dir",
    )
    ap.add_argument("--force", action="store_true", help="with --save: replace an existing token file")
    ap.add_argument("--print", action="store_true", help="with --save: print the token as well")
    options = CreateOptions()
    target = read_target(ap, argv, options)
    if options.save:
        return create_saved_token(target, options)
    if options.force or options.print:
        raise CliError("--force and --print only go with --save")
    entry, plain = token_state.token_create(target.state, options.name, cli_audit(target.state))
    return _print_new_token(target.state, target.instance, entry, plain)


def cmd_token(argv: Sequence[str]) -> int:
    """`limn token create|path|list|revoke ...` -> exit status.

    Edit <state>/tokens.json through token_state, with cli_audit, and an instance's
    token file as specified by ADR-0007. Refusals raise CliError for main() to print.
    """
    sub = argv[0] if argv else ""
    rest = argv[1:]
    from limn.security import access

    if sub == "create":
        return _create_token(rest)
    if sub == "path":
        ap = argparse.ArgumentParser(
            usage="limn token path <instance>",
            description="Print the path of the token file agents on this machine read. The file is not read here.",
        )
        ap.add_argument("instance", help=argparse.SUPPRESS)
        print(token_files.token_file_path(ap.parse_args(rest, PathOptions()).instance))
        return 0
    if sub == "list":
        state, _, instance = split_target(
            "limn token list", "List tokens: id, name and creation time, never the token itself.", rest
        )
        rows = access.load_tokens(state, strict=True) if state.is_dir() else []
        if not rows:
            print("no tokens in %s%s" % (state, missing_note(state)))
            return 0
        print("%-10s %-24s %s" % ("ID", "NAME", "CREATED"))
        for t in rows:
            print("%-10s %-24s %s" % (t["id"], t["name"], t.get("created", "")))
        saved = token_files.read_token_file(token_files.token_file_path(instance)) if instance else None
        held = [t for t in rows if saved is not None and t["hash"] == access.token_hash(saved)]
        if instance and held:
            print(
                "token file %s holds %s (name %s)"
                % (token_files.token_file_path(instance), held[0]["id"], held[0]["name"])
            )
        if instance:
            remedy = new_token_command(instance)
            match read_private_token(token_files.token_file_path(instance), remedy):
                case RefusedTokenFile(why):
                    print("it is not used: %s" % why)
                case NoTokenFile() | StoredToken():
                    pass
        return 0
    if sub in ("revoke", "rm"):
        state, pos, instance = split_target(
            "limn token revoke",
            "Revoke a token. A running server refuses it from the next request.",
            rest,
            ("<id|name>",),
        )
        revoked = token_state.token_revoke(state, pos[0], cli_audit(state)) if state.is_dir() else None
        if revoked is None:
            raise CliError("no token with id or name %r in %s%s" % (pos[0], state, missing_note(state)))
        print(
            "revoked token %s (name %s) — the running server refuses it from the next request"
            % (revoked["id"], revoked["name"])
        )
        note = (
            token_files.forget_saved_token(token_files.token_file_path(instance), revoked, access.token_hash)
            if instance
            else None
        )
        if note:
            print(note)
        return 0
    return unknown_command("token", sub, "create, path, list or revoke")
