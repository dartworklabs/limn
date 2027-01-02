"""Command-line words -> the usage text `limn` prints for them, or None when the command prints its own.

instances.sh takes an instance name first, so it would read `--help` as a name. The text is answered here instead,
before a command starts: it needs no bash, systemd, instance or readable config, and changes nothing. `serve`,
`migrate`, `auto-update` and the subcommands of `token` and `member` print their own usage.
"""

from collections.abc import Sequence

HELP_FLAGS = frozenset({"-h", "--help"})
# Second name -> the command it stands for, where the dispatcher takes both.
ALIASES = {"ls": "list", "rm": "remove", "doc rm": "doc remove"}
# Commands whose second word is a subcommand rather than an instance name.
GROUPS = frozenset({"doc", "token", "member"})

COMMAND_HELP = {
    "version": """\
usage: limn version

Print the installed version, as `limn --version` and `limn -V` do.
""",
    "add": """\
usage: limn add <name> --manuscript <dir> [options]

Register a manuscript as an instance: choose its ports, write its config, start its systemd user unit, publish it with
`tailscale serve`, and print the text to paste into the manuscript repository's AGENTS.md. Without --main or --doc the
documents are detected from the folder.

  <name>                    instance name: a-z, 0-9 and -, starting with a letter or digit; not `serve`
  --manuscript <dir>        the manuscript folder (required)
  --main <file>             the main .tex or .typ file at the top of the folder; not together with --doc
  --doc <key>=<name>:<path> a document tab; repeat it for more documents
  --stage auto|initial|revision
                            which documents detection looks for; not together with --main or --doc
  --port N, --ts-port N     the local and tailnet ports (default: chosen automatically)
  --auth tailscale|local|trusted-proxy
                            who may open it (default tailscale); local and trusted-proxy need --no-serve
  --label <text>            the name shown in the viewer, up to 40 characters
  --accent <#rrggbb>        the accent color
  --ui-lang ko|en           the viewer's default language (default: the browser's)
  --state-dir <dir>         where pins and builds are kept; an absolute path
  --git-pull                fast-forward the checkout before each rebuild
  --extra "<args>"          more `limn serve` arguments (default --no-build)
  --no-serve                do not publish it with `tailscale serve`
  --no-start                write the config only; `limn start <name>` turns it on later
  --ignore-claims           serve a document even when another instance claims it
""",
    "start": """\
usage: limn start <name> [--no-serve] [--ignore-claims]

Turn on an instance that already has a config, and wait until it answers.

  --no-serve        do not publish it with `tailscale serve`
  --ignore-claims   serve a document even when another instance claims it; the config keeps this
""",
    "stop": """\
usage: limn stop <name>

Stop and disable the instance's unit. Its config, ports and `tailscale serve` entry stay; `limn start <name>` turns it
back on.
""",
    "update": """\
usage: limn update [--ref <tag|branch>] [--from <install source>] [--dry-run] [--force] [--no-restart]

Reinstalls limn with `uv tool install --force` and restarts the instances that were running. State dirs are never
touched. A limn installed another way, with pip for example, is not replaced: the command says so and exits 1.
To roll back, install the previous tag: limn update --ref v<previous version>.

  --ref <tag|branch>   what to install (default: the highest v* tag on the remote)
  --from <source>      install from this source (a checkout or a git URL) instead; not together with --ref
  --dry-run, -n        show what would be installed and restarted, and do nothing
  --force              reinstall even when <ref> is the version that is installed, go back to an older one that
                       cannot serve every document or pin that is here, and install one that failed its trial
  --no-restart         install only; the running servers keep the version they loaded until they restart

What it does and does not do:
  - When <ref> is the installed version and --force is not given, it prints "already vX — not reinstalling" and exits
    0 without installing or restarting anything. A server that is still running an older version stays on it
    and is named; use --force to reinstall and restart. --from has no such check.
  - When <ref> is an older release that does not know the kind of a registered document, or that saves no pin while a
    pin on a HWP or Word file is open, it installs nothing and says what to remove or close first.
  - The new version is first installed apart and starts a server there on a document of one line. When that server does not
    answer as that version, nothing is installed and the running servers go on.
  - Once the installation has begun, a closed terminal or a lost connection does not end it. Ctrl-C does.
  - Only instances that were active before the install are restarted. A stopped instance stays stopped and starts on
    the new version when you start it.
  - Each restarted instance is checked until it answers HTTP 200 (LIMN_WAIT seconds, 240 by default - the first
    boot waits for the build). A 401 means the server is up but refused the check (no usable token file, or a revoked
    one): that is a warning and not a failure, the same as in `limn start`.
  - Every instance is tried even after one failed; the failures are named in one line at the end.

Exit status:
  0  nothing failed. This includes "already vX", --dry-run, --no-restart and no running instance.
  1  an error before any instance was restarted: bad arguments, a limn that uv tool did not install, another update is
     running, no remote tag, an older release that cannot serve what is here, a new one whose server does not start, the
     install failed (limn stays on the current version), the installed limn command does not run, or the unit file could
     not be written.
  3  limn is installed, but at least one instance that was running did not come back: its restart failed, its unit
     failed, it did not answer 200 in time, or another program answers on its port. Look at `limn status <name>` and
     journalctl; to go back, limn update --ref v<previous version>.
""",
    "list": """\
usage: limn list

Print the instances of this account: name, label, ports, status, open pins, documents and manuscript folder. `limn ls`
is the same command.
""",
    "status": """\
usage: limn status [<name>]

Print the details of one instance, or of all: unit, address, documents, open pins, config file and logs.
""",
    "url": """\
usage: limn url [<name>]

Print the tailnet address of one instance, or of all.
""",
    "snippet": """\
usage: limn snippet <name>

Print the text to paste into the manuscript repository's AGENTS.md, and the entry to commit to its .limn/claims.json.
It only prints; no file is changed.
""",
    "tailnet-setup": """\
usage: limn tailnet-setup

Print the commands with which an administrator installs limn-tailnet, once per machine. The accounts of one group can then
publish what they run - Limn or any other server - on the tailnet without root and without being the Tailscale operator.
Run it from the administrator's own account. It only prints; nothing is installed.
""",
    "remove": """\
usage: limn remove <name>

Stop and disable the instance's unit, take down its `tailscale serve` entry and delete its config, which frees its
ports. The state folder with the pins is kept, and so is the token file (<config dir>/<name>.token): its token works
again once an instance uses that state folder. `limn rm` is the same command.
""",
    "run": """\
usage: limn run <name>

Read the instance's config and become its server. The systemd unit runs this; to turn an instance on yourself, use
`limn start <name>`.
""",
    "doc": """\
usage: limn doc <subcommand> ...

  list <name>                                  the documents of an instance
  add <name> --doc '<key>=<name>:<path>' ...   add documents
  remove <name> <key>                          remove a document
  build <name> <key> <path> | --clear          set or clear a figure document's build command
  pair <name> <source key> <translation key>   declare a translation pair
  unpair <name> <key>                          remove a translation pair
  suggest --manuscript <dir>                   print the documents detection would choose

`limn doc <subcommand> --help` prints the options of one subcommand.
""",
    "doc list": """\
usage: limn doc list <name>

Print the key, name and path of each document, with build commands and translation pairs.
""",
    "doc add": """\
usage: limn doc add <name> --doc '<key>=<name>:<path>' [--build <path>] [--doc ...] [--restart] [--ignore-claims]

Add documents to an existing instance. An instance made with --main moves that file into its first document.

  --doc <key>=<name>:<path>   a document; <path> is relative to the manuscript folder
  --build <path>              the build command of the figure document in the --doc before it
  --restart                   restart the instance so it serves the change
  --ignore-claims             add a document even when another instance claims it
""",
    "doc remove": """\
usage: limn doc remove <name> <key> [--restart]

Remove the document <key> from an instance, with its build command and translation pair. The last document cannot be
removed. `limn doc rm` is the same command.

  --restart   restart the instance so it serves the change
""",
    "doc build": """\
usage: limn doc build <name> <key> <path> [--restart] [--ignore-claims]
       limn doc build <name> <key> --clear [--restart]

Set or clear the build command of the figure document <key>. <path> is an executable file of the manuscript, relative
to its folder.

  --clear           remove the build command
  --restart         restart the instance so it uses the change
  --ignore-claims   go on even when another instance claims a document
""",
    "doc pair": """\
usage: limn doc pair <name> <source key> <translation key> [--restart]

Declare two LaTeX documents of an instance as an original and its translation.

  --restart   restart the instance so it uses the change
""",
    "doc unpair": """\
usage: limn doc unpair <name> <key> [--restart]

Remove the translation pair that the document <key> is a side of.

  --restart   restart the instance so it uses the change
""",
    "doc suggest": """\
usage: limn doc suggest --manuscript <dir> [--stage auto|initial|revision]

Print the documents `limn add` would detect in a folder laid out as manuscript/<round>/<main>.tex. For any other folder
it fails, although `limn add` can still find a single main file at the top. It only reads.
""",
    "home": """\
usage: limn home <command> ... [--home NAME]

One address for many papers: people open it, choose a paper and review it there. One list of people decides who comes
in. Each paper keeps its own pins. --home names the home when this account has several.

  init <name> [--owner LOGIN] [--auth tailscale|local|trusted-proxy] [--data DIR]
                              set a home up and start it; afterwards limn start, stop, status, url, update and
                              limn member, token take its name as they take an instance's
  run [<name>]                serve it in this terminal until Ctrl+C, where there is no systemd
  papers                      the papers, and whether each is up
  import <instance> [--with-people] [--clone] [--owners-only] [--yes]
                              bring an instance of this account in with its pins; its old address keeps working
  settle <paper>              close that old address, once the repository names the new one
  add <folder> [--main FILE] [--doc '<key>=<name>:<path>'] [--git-pull]
      [--owners-only]         put a folder of this machine on the list
  follow <paper> [--branch NAME] [--yes]
                              have a paper come from GitHub where it was a folder here, or from another branch; its
                              pins stay
  remove <paper> [--yes]      take a paper off the list; its pins are kept
  github [add <owner> | remove <owner>]
                              the GitHub tokens with which repositories are read; a token is asked for, or read from
                              standard input, never from the command line
  link [add <address> --title NAME [--owners-only] | remove <address>]
                              another Limn on the list, by its address; whoever runs it goes on running it
  roots [add <folder> | remove <folder>]
                              the folders of this machine whose manuscripts people may add from the page
  backup [--to DIR] [--at HH:MM] [--keep-days N]
                              make a backup now, or change when and where the daily one is made
  restore <file> [--paper <id> | --access] [--yes]
                              put pins back from a backup; --access puts back people, when their list was lost

`limn home <command> --help` prints the options of one command.
""",
    "token": """\
usage: limn token <subcommand> <instance> ...

  create <instance> [--name NAME] [--save]   create an agent API token
  path <instance>                            print where agents on this machine read the token
  list <instance>                            list tokens, never their values
  revoke <instance> <id|name>                revoke a token

`limn token <subcommand> --help` prints the options of one subcommand.
""",
    "member": """\
usage: limn member <subcommand> <instance> ...

  add <instance> <login> [--role ROLE] [--name NAME]    add a person
  list <instance>                                       list people and their roles
  remove <instance> <login>                             remove a person
  role <instance> <login> <owner|editor|viewer|agent>   change a role

`limn member <subcommand> --help` prints the options of one subcommand.
""",
}


def command_help(args: Sequence[str]) -> str | None:
    """The usage text `args` asks for with -h or --help anywhere after the command, or None: no such flag, a command
    that prints its own usage, or a name nobody knows (the dispatcher refuses that one)."""
    if len(args) < 2 or not HELP_FLAGS.intersection(args[1:]):
        return None
    if args[0] == "home" and args[1] not in HELP_FLAGS:
        return None  # each command of it prints its own
    name = f"{args[0]} {args[1]}" if args[0] in GROUPS and args[1] not in HELP_FLAGS else args[0]
    return COMMAND_HELP.get(ALIASES.get(name, name))
