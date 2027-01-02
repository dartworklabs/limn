"""Select the `limn` command and hand it to its feature owner.

Version and instance commands avoid loading the server or token and member stores.
"""

import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from functools import partial
from pathlib import Path

from limn import __version__
from limn.administration import command_help
from limn.platform.text import one_reason
from limn.platform.utf8_mode import enter_utf8_mode

HERE = Path(__file__).resolve().parent

HELP = """\
limn {version} — pin a spot in a manuscript PDF and get back the source lines

  limn serve --manuscript <dir> [server options]  run one server now (limn serve --help)
  limn doctor [folder|file]                       say how to open what is there: what is missing, whether it is open
                                                  already, and the command to run next. It changes nothing
  limn demo [--ui-lang ko|en] [--keep <dir>]      open a sample document with pins; Ctrl+C deletes it
  limn wait <instance> [--quiet MIN] [--timeout MIN] [--json]
                                                  wait until pins are ready for an agent; also --url <address>
  limn connect <address> --code <code> [--skill all|here|none] [--device NAME] [--mcp] | --list | --forget <address>
                                                  connect the agents of this computer to a home of many papers
  limn mcp                                        give an agent the pins of connected papers as MCP tools
  limn home init <name> | import <instance> | add <folder> | papers | github | roots | backup | restore ...
                                                  run one address for many papers, with one list of people
                                                  (limn home --help)
  limn para show|set|insert|delete <document> ... | setup
                                                  show or change one paragraph of a HWP or Word document
  limn skill [references/<name>.md] | --install <dir> [--force]
                                                  print the agent skill, as the newest connected home knows
                                                  it, or write this version's into <dir>
  limn version                                    print the installed version
  limn auto-update allow-viewer INSTANCE PROVIDER LOGIN [LOGIN ...] | deny-viewer
  limn auto-update enable|disable|check|status     manage hourly updates for this Linux account
  limn migrate [--dry-run] [--move-state] ...     move instances from the old install (limn migrate --help)

Access (per instance, or --state-dir <dir> for a plain `limn serve`):
  limn token create <instance> [--name NAME]      create an agent API token (shown once)
      [--save [--force] [--print]]                ...and write it to the instance's token file instead of printing it
  limn token path <instance>                      the token file agents on this machine read (~/.config/limn/<instance>.token)
  limn token list <instance>                      list tokens (id, name, created; never the token)
  limn token revoke <instance> <id|name>          revoke a token (the running server stops accepting it at once;
                                                  the token file goes too if it held that token)
  limn member add <instance> <login> [--role editor] [--name NAME]
  limn member list <instance>                     people.json: login, role, name, last seen
  limn member remove <instance> <login>
  limn member role <instance> <login> <owner|editor|viewer|agent>

`limn <command> --help` prints the usage of one command.

Instances (one systemd user unit limn@<name> per manuscript):
"""


def limn_bin() -> str:
    """The limn executable to put into the systemd unit's ExecStart — prefer the one running now."""
    argv0 = Path(sys.argv[0])
    if argv0.name == "limn" and argv0.exists():
        # Do not resolve symlinks: uv's bin dir (~/.local/bin/limn) is the path that survives upgrades.
        return os.path.abspath(argv0)
    return shutil.which("limn") or str(Path.home() / ".local" / "bin" / "limn")


def instances_env() -> dict[str, str]:
    """The environment instances.sh runs in: the caller's, plus where this install keeps its interpreter, server,
    unit template and limn executable (LIMN_PYTHON, LIMN_SERVER, LIMN_UNIT_TEMPLATE, LIMN_BIN; a value the caller
    already set wins), and LIMN_VERSION, which is always this package's version. The Python programs it starts read and
    write UTF-8 as this one does (enter_utf8_mode)."""
    env = dict(os.environ)
    env.setdefault("LIMN_PYTHON", sys.executable)
    env.setdefault("LIMN_SERVER", str(HERE / "server.py"))
    env.setdefault("LIMN_UNIT_TEMPLATE", str(HERE / "administration" / "systemd" / "limn@.service"))
    env.setdefault("LIMN_BIN", limn_bin())
    env["LIMN_VERSION"] = __version__
    if sys.flags.utf8_mode:
        env.setdefault("PYTHONUTF8", "1")
    return env


def run_instances(args: Sequence[str]) -> int:
    """Replace this process with `bash instances.sh <args...>` in instances_env(). Returns 1 only when bash is not
    installed (after saying so on stderr); otherwise it never returns - the script's exit status is the process's.
    os.execve raises OSError if bash cannot be executed."""
    bash = shutil.which("bash")
    if not bash:
        print("limn: bash is required", file=sys.stderr)
        return 1
    os.execve(bash, [bash, str(HERE / "administration" / "instances.sh"), *args], instances_env())


def own_listener(port: int) -> bool:
    """Is every socket listening on this loopback port this account's? Answered by own_listener in instances.sh, the
    one place that decides whether an instance's token may go to a port. Without bash: no."""
    bash = shutil.which("bash")
    if not bash:
        return False
    script = str(HERE / "administration" / "instances.sh")
    asked = subprocess.run([bash, script, "_own-listener", str(port)], env=instances_env(), check=False)
    return asked.returncode == 0


def own_listener_for_token(port: int) -> bool:
    """own_listener for a command that has a token to send. Without bash nobody can tell whose the port is: a CliError says
    so, since "not this account's" would send a person after another account."""
    from limn.administration import CliError

    if shutil.which("bash") is None:
        raise CliError("bash is required to see whose server listens on port %d, so the token was not sent" % port)
    return own_listener(port)


def state_check(state: Path) -> list[str]:
    """What is wrong with a state folder, as lines for a person; none when nothing is. `limn status` prints them
    (instance_inspection.sh)."""
    from limn.administration import state_troubles, trouble_lines
    from limn.pins import pin_folder_troubles

    return trouble_lines(state_troubles(state, pin_folder_troubles))


def serve_an_agent(cmd: str, args: Sequence[str]) -> int:
    """`limn wait`, `limn connect` or `limn mcp` -> exit status: what an agent's own computer runs to reach a server. An
    error is one `limn: ...` line and status 1, Ctrl+C status 130."""
    from limn.administration import (
        CliError,
        cmd_wait,
        config_dir,
        has_agent_skill,
        has_limns_skill,
        install_agent_skills,
        repository_refusal,
    )
    from limn.connect import ConnectTools, cmd_connect, cmd_mcp, connected_token

    config = config_dir()
    try:
        if cmd == "wait":
            return cmd_wait(args, own_listener_for_token, partial(connected_token, config))
        if cmd == "mcp":
            return cmd_mcp(args, config, __version__, own_listener)
        refusal, listener = repository_refusal, own_listener_for_token
        tools = ConnectTools(
            config, __version__, listener, refusal, has_agent_skill, has_limns_skill, install_agent_skills
        )
        return cmd_connect(args, tools)
    except (CliError, ValueError, OSError) as e:
        print(f"limn: {one_reason(e)}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def instances_said(args: Sequence[str]) -> str:
    """What the instance manager prints for these words. CliError with its own words when it fails."""
    from limn.administration import CliError

    command = [shutil.which("bash") or "bash", str(HERE / "administration" / "instances.sh"), *args]
    env = {**instances_env(), **({"LIMN_PRINT_ARGV": "1"} if args[0] == "run" else {})}
    asked = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
    if asked.returncode != 0:
        raise CliError((asked.stderr.strip() or "limn %s failed" % " ".join(args)).removeprefix("limn: "))
    return asked.stdout


def manage_instances(args: Sequence[str]) -> int:
    """Have the instance manager do something and come back -> its exit status."""
    command = [shutil.which("bash") or "bash", str(HERE / "administration" / "instances.sh"), *args]
    sys.stdout.flush()
    return subprocess.run(command, env=instances_env(), check=False).returncode


def instance_runs(name: str) -> bool:
    """Whether the instance's unit is on."""
    if shutil.which("systemctl") is None:
        return False
    asked = ["systemctl", "--user", "--quiet", "is-active", "limn@%s" % name]
    return subprocess.run(asked, check=False, stderr=subprocess.DEVNULL).returncode == 0


def run_home_command(args: Sequence[str]) -> int:
    """`limn home ...` -> exit status. An error is one `limn: ...` line and status 1, Ctrl+C status 130."""
    from limn.administration import (
        CliError,
        HomeTools,
        chosen_home,
        cmd_home_import,
        cmd_home_init,
        confirmed,
        instance_at,
    )
    from limn.home import CommandTools, asked, cmd_home
    from limn.pins import folder_tally

    verb = args[0]
    try:
        if verb == "init":
            return cmd_home_init(args[1:], manage_instances)
        if verb == "import":
            tools = HomeTools(manage_instances, instances_said, asked, folder_tally, instance_runs)
            return cmd_home_import(args[1:], tools)
        return cmd_home(
            args, CommandTools(chosen_home, lambda name: run_instances(["run", name]), confirmed, instance_at)
        )
    except (CliError, ValueError, OSError, subprocess.SubprocessError) as e:
        print(f"limn: {one_reason(e)}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def main(argv: Sequence[str] | None = None) -> int:
    """The `limn` entry point -> exit status. serve, demo, doctor, version, migrate, auto-update, wait, connect, mcp,
    home, para, skill, token and member run here in Python; every other command execs instances.sh (so this returns only for
    those). -h or --help anywhere after a command prints that command's usage and runs nothing. A CliError, bad value, OS
    or subprocess error of `token` / `member` is one `limn: ...` line on stderr and status 1, or 2 when the command line
    is wrong. Ctrl+C ends serve and wait with status 130. The command line of this process (argv None) is read in UTF-8
    mode."""
    if argv is None:
        enter_utf8_mode()
        # Closed by the caller, print() would write what belongs there to stdout, beside the answer.
        if sys.stderr is None:
            sys.stderr = open(os.devnull, "w")  # noqa: SIM115 - it stays open as long as the program runs
    args = list(sys.argv[1:] if argv is None else argv)
    cmd = args[0] if args else ""
    if (usage := command_help(args if args != ["home"] else ["home", "--help"])) is not None:
        sys.stdout.write(usage)
        return 0
    if cmd in ("version", "--version", "-V"):
        if len(args) > 1:
            print(f"limn: unknown argument: {args[1]}", file=sys.stderr)
            return 2
        print("limn %s" % __version__)
        return 0
    if cmd == "serve":
        try:
            from limn import server

            sys.argv = ["limn serve", *args[1:]]
            server.main()
        except KeyboardInterrupt:  # how a person ends it; what it had open is closed by now
            return 130
        return 0
    if cmd == "demo":
        from limn import server
        from limn.administration import run_demo, temporary_token

        try:
            return run_demo(
                args[1:],
                lambda options, listening: server.serve(server.parsed_options(options), listening),
                temporary_token,
            )
        except (RuntimeError, ValueError, OSError) as e:
            print(f"limn: {one_reason(e)}", file=sys.stderr)
            return 1
    if cmd == "doctor":
        from limn.administration import CliError, cmd_doctor
        from limn.builds import container_office, container_poppler, container_tex
        from limn.pins import pin_folder_troubles

        try:
            return cmd_doctor(
                args[1:], own_listener, container_tex, container_office, container_poppler, pin_folder_troubles
            )
        except (CliError, ValueError, OSError) as e:
            print(f"limn: {one_reason(e)}", file=sys.stderr)
            return 1
    if cmd == "migrate":
        from limn.administration import migrate_main

        return migrate_main(args[1:])
    if cmd in ("update", "auto-update"):
        from limn.administration import cmd_auto_update, manual_update_lock

        try:
            if cmd == "auto-update":
                return cmd_auto_update(args[1:], Path(limn_bin()), __version__)
            if "--dry-run" in args or "-n" in args:
                return run_instances(args)
            with manual_update_lock():
                return run_instances(args)
        except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as e:
            print(f"limn: {one_reason(e)}", file=sys.stderr)
            return 1
    if cmd in ("wait", "connect", "mcp"):
        return serve_an_agent(cmd, args[1:])
    if cmd == "home":
        return run_home_command(args[1:])
    if cmd == "para":
        from limn.builds import set_up_office
        from limn.paragraph_edit import cmd_para

        return cmd_para(args[1:], set_up_office)
    if cmd == "skill":
        from limn.administration import CliError, cmd_skill, config_dir
        from limn.connect import newer_skill

        try:
            return cmd_skill(args[1:], partial(newer_skill, config_dir(), __version__, own_listener_for_token))
        except (CliError, OSError) as e:
            print(f"limn: {one_reason(e)}", file=sys.stderr)
            return 1
    if cmd in ("token", "member"):
        from limn.administration import CliError, cmd_member, cmd_token

        try:
            return (cmd_token if cmd == "token" else cmd_member)(args[1:])
        except (CliError, ValueError, OSError, subprocess.SubprocessError) as e:
            print(f"limn: {one_reason(e)}", file=sys.stderr)
            return 1
    if cmd in ("", "-h", "--help", "help"):
        sys.stdout.write(HELP.format(version=__version__))
        sys.stdout.flush()
        if shutil.which("bash") is None:
            print("  (not listed: these commands need bash, which is not on PATH)")
            return 0
    return run_instances(args)


if __name__ == "__main__":
    raise SystemExit(main())
