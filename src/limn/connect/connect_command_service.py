"""The `limn connect` command line: what it takes, and what it tells the person."""

import argparse
import re
import socket
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from limn.connect.address_parse import BadAddress, home_address
from limn.connect.checkout_service import project_here
from limn.connect.connect_service import (
    CodeRefused,
    Connected,
    HomeTrouble,
    Redirected,
    TokenNotKept,
    TokenPlaceRefusal,
    TooManyTries,
    connect,
)
from limn.connect.home_answer_parse import NotAHome
from limn.connect.home_call_service import AnswerLost, ForeignListener, HomeLine, NotReached, OwnListener
from limn.connect.install_service import (
    agreed,
    chose_here,
    install_command,
    installed_command,
    knows_homes,
    may_ask,
    run_install,
)
from limn.connect.links_store import Links, Unusable
from limn.connect.values import HomeAddress
from limn.platform.private_token import NoTokenFile, RefusedTokenFile, StoredToken

_DEVICE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,39}")
_CODE = re.compile(r"[!-~]{1,200}")

DESCRIPTION = """\
Connect the agents of this computer to a Limn home, which serves many papers from one address. In the home, [에이전트 연결]
(Connect agent) shows the command with a one-time code, under "다른 방법" (Other ways). The code is exchanged for a token, which is kept in a file only this
account can read and is never printed. The agent skill is installed as well: for every folder of this computer, or only
for the project you are in. It is one small file that sends an agent to `limn skill`, and that prints the skill as the
newest connected home knows it, so there is nothing to update."""

MORE = """\
A home is connected once for each computer; connecting again replaces its token. Several homes may be connected.
`limn connect --mcp` alone prints only how to register the MCP server `limn mcp` with an agent.

exit status: 0 done, 1 refused or failed, 2 wrong usage"""


@dataclass(frozen=True)
class ConnectTools:
    """What the command needs of the rest of limn."""

    config: Path
    version: str
    own_listener: OwnListener
    token_refusal: TokenPlaceRefusal
    has_skill: Callable[[Path], bool]  # whether agents find a skill named limn under this folder
    has_limns_skill: Callable[[Path], bool]  # the same, and limn published its text
    install_skills: Callable[[Path], Sequence[str]]  # installs it there, and says in lines what it did


class ConnectOptions(argparse.Namespace):
    """The options of `limn connect` as argparse fills them in."""

    address: str | None = None
    code: str | None = None
    device: str | None = None
    mcp: bool = False
    skill: str | None = None
    list: bool = False
    forget: str | None = None


def parse_connect(argv: Sequence[str]) -> ConnectOptions:
    """The options of `limn connect`; wrong usage and --help exit through argparse."""
    parser = argparse.ArgumentParser(
        usage="limn connect <address> --code <code> [--device NAME] [--mcp]\n"
        "                     [--skill all|here|none]\n"
        "       limn connect --list\n"
        "       limn connect --forget <address>\n"
        "       limn connect --mcp",
        description=DESCRIPTION,
        epilog=MORE,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("address", nargs="?", help=argparse.SUPPRESS)
    parser.add_argument("--code", metavar="<code>", help="the one-time code the home shows")
    parser.add_argument("--device", metavar="NAME", help="this computer's name in the home (default: its host name)")
    parser.add_argument(
        "--mcp", action="store_true", help="print how to register `limn mcp` with Claude Code and Codex"
    )
    parser.add_argument(
        "--skill",
        choices=("all", "here", "none"),
        help="where agents get the skill: everywhere on this computer, only in this project, or not at all "
        "(default: asked on a terminal when there is none yet, and otherwise all)",
    )
    parser.add_argument("--list", action="store_true", help="print each connected home and its token file")
    parser.add_argument("--forget", metavar="<address>", help="remove the token of a home from this computer")
    options = parser.parse_args(argv, ConnectOptions())
    connecting = options.address is not None or options.code is not None
    if sum((connecting, options.list, options.forget is not None)) != 1 and not (options.mcp and not connecting):
        parser.error("give an address with --code, or --list, or --forget <address>")
    if connecting and (options.address is None or options.code is None):
        parser.error("connecting needs both the address of the home and --code <code>")
    if options.mcp and (options.list or options.forget is not None):
        parser.error("--mcp does not go with --list or --forget")
    if not connecting and (options.device is not None or options.skill is not None):
        parser.error("--device and --skill only go with an address")
    if options.code is not None and not _CODE.fullmatch(options.code):
        parser.error("the code is one word, as the home shows it")
    if options.device is not None and not _DEVICE.fullmatch(options.device):
        parser.error("--device takes up to 40 letters, digits, '.', '_' and '-', and starts with a letter or digit")
    return options


def device_name(host: str) -> str:
    """A name for this computer out of its host name: the first label, in the characters a home takes."""
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", host.partition(".")[0]).strip("-_")[:40]
    return name or "computer"


def cmd_connect(argv: Sequence[str], tools: ConnectTools) -> int:
    """`limn connect` -> exit status. Raises OSError when the configuration folder cannot be used."""
    options = parse_connect(argv)
    links = Links(tools.config)
    if options.list:
        return _list(links)
    if options.forget is not None:
        return _forget(links, options.forget)
    if options.address is not None:
        home = home_address(options.address)
        match home:
            case BadAddress(why):
                return _refused(why)
            case HomeAddress():
                pass
        device = options.device or device_name(socket.gethostname())
        line = HomeLine(tools.own_listener)
        outcome = connect(line, links, home, options.code or "", device, tools.token_refusal)
        match outcome:
            case Connected(person, token_file):
                who = " as %s" % person if person else ""
                print("Connected to %s%s. The token is in %s; nobody has to copy it." % (home.url(), who, token_file))
            case (
                CodeRefused()
                | TooManyTries()
                | Redirected()
                | HomeTrouble()
                | TokenNotKept()
                | Unusable()
                | NotAHome()
                | NotReached()
                | AnswerLost()
                | ForeignListener()
            ):
                return _refused(_why_not(outcome, home, device))
        for said in _skill_lines(options.skill, tools):
            print(said)
        print("Now ask your agent, in the folder of a paper:")
        print('  "Check the Limn pins of this paper and work through them."')
    if options.mcp:
        print("To give an agent the pins as MCP tools, register the server with it once:")
        print("  Claude Code, in the folder of the paper (or add `--scope user` after `add`, for every folder):")
        print("    claude mcp add limn -- limn mcp")
        print("  Codex:")
        print("    codex mcp add limn -- limn mcp")
    _offer_install(tools.version)
    return 0


def _skill_lines(asked: str | None, tools: ConnectTools) -> Sequence[str]:
    """Install the skill where `asked` says, or else where the person says, and say what was done. Nobody is asked where
    agents have it already, or where nobody could answer. A skill of another text that the project brought is no answer."""
    if asked == "none":
        return ()
    try:
        home = Path.home()
    except RuntimeError as error:
        return ("The agent skill was not installed: %s" % error,)
    project = project_here()
    if asked == "here":
        return (
            ("The agent skill was not installed: this folder is gone",)
            if project is None
            else tools.install_skills(project)
        )
    if asked is not None or project is None or project == home.resolve():
        return tools.install_skills(home)
    if tools.has_skill(home):
        return tools.install_skills(home)
    if tools.has_limns_skill(project) or (may_ask() and chose_here(project)):
        return tools.install_skills(project)
    return tools.install_skills(home)


def _refused(why: str) -> int:
    """Say why on stderr; the status of a command that did nothing."""
    print("limn: %s" % why, file=sys.stderr)
    return 1


def _list(links: Links) -> int:
    """Print `<address> TAB <token file>` for each home, and on stderr what is wrong with a file."""
    homes = links.homes()
    for home in homes:
        match links.read(home):
            case StoredToken():
                print("%s\t%s" % (home.url(), links.path(home)))
            case RefusedTokenFile(why):
                print("limn: %s is not usable: %s" % (home.url(), why), file=sys.stderr)
            case NoTokenFile():
                pass  # forgotten by another command just now
    if not homes:
        print(
            "limn: no home is connected; a home shows the command under [에이전트 연결] (Connect agent)",
            file=sys.stderr,
        )
    return 0


def _forget(links: Links, address: str) -> int:
    """Remove one home's token."""
    home = home_address(address)
    match home:
        case BadAddress(why):
            return _refused(why)
        case HomeAddress():
            pass
    if not links.forget(home):
        return _refused("%s is not connected; limn connect --list shows what is" % home.url())
    print("Removed the token of %s from this computer." % home.url())
    print("The token itself stays valid until you end it in the home under [에이전트 연결] (Connect agent).")
    return 0


def _why_not(
    outcome: CodeRefused
    | TooManyTries
    | Redirected
    | HomeTrouble
    | TokenNotKept
    | Unusable
    | NotAHome
    | NotReached
    | AnswerLost
    | ForeignListener,
    home: HomeAddress,
    device: str,
) -> str:
    """Why there is no connection, and what to do about it, in one line."""
    url = home.url()
    match outcome:
        case CodeRefused(sentence):
            return (
                "the home did not take the code: it has expired, was used already or is mistyped. Get a new one under "
                "[에이전트 연결] (Connect agent) at %s. The home said: %s" % (url, sentence)
            )
        case TooManyTries():
            return "the home takes no more codes from this computer for now; wait a minute and try again"
        case Redirected():
            return (
                "%s redirects to another address, and the code was not sent there; give the address that the browser "
                "shows when the home is open" % url
            )
        case HomeTrouble(status):
            return "%s answered with an error (HTTP %d); try again later" % (url, status)
        case NotAHome():
            return (
                "%s is not a Limn home; check the address. A server of one paper takes a token of its own instead "
                "(limn token create)" % url
            )
        case NotReached(why):
            return "could not reach %s: %s" % (url, why)
        case AnswerLost(why):
            return "%s gave no whole answer: %s. The code may be used up; when it is refused, get a new one" % (
                url,
                why,
            )
        case ForeignListener(port):
            return "port %d of this computer is not served by this account, so the code was not sent" % port
        case Unusable(why):
            return why
        case TokenNotKept(why):
            return (
                "the token could not be written: %s. The home now lists an agent named %s that nobody can use; end it "
                "there, repair the cause and connect with a new code" % (why, device)
            )


def _offer_install(version: str) -> None:
    """When `limn` is not a command that an agent would find, offer to install it, or say how. One that is too old for
    homes is only named: servers of this computer may run on it, and `limn update` restarts them."""
    found = installed_command()
    if found is not None:
        if not knows_homes(found):
            print("The limn of this computer (%s) is too old for a home, and agents take their instructions" % found)
            print("from it. Bring it up to date with:\n  limn update")
        return
    command = install_command(version)
    text = " ".join(command)
    print("limn is not installed as a command on this computer, and agents need it there.")
    if may_ask() and agreed("Install it now with `%s`?" % text):
        if run_install(command):
            return
        print("The installation failed.")
    print("Install it with:\n  %s" % text)
