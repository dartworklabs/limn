"""The `limn wait` command line: which server to ask, with which token, and what to print."""

import argparse
import json
import os
import socket
import sys
from collections.abc import Callable, Sequence
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import SplitResult, urlsplit

from limn.administration.answer_output_service import hand_over
from limn.administration.instance_config_store import CliError, config_dir, config_file, env_get, new_token_command
from limn.administration.wait_service import (
    Advice,
    Clock,
    Failed,
    Gone,
    Limits,
    NobodyListens,
    NoNewPins,
    NoToken,
    Target,
    Token,
    TokenChoice,
    TokenUnusable,
    wait_for_pins,
)
from limn.administration.wait_values import Ready
from limn.platform.private_token import (
    NoTokenFile,
    RefusedTokenFile,
    StoredToken,
    read_private_token,
)
from limn.platform.text import one_reason

TIMED_OUT = 3
# The token file of a connected home for an address under one of its papers, None for any other address (limn.connect)
ConnectedToken = Callable[[str], Path | None]
# Is every socket listening on this port this account's? (own_listener in instances.sh)
OwnListener = Callable[[int], bool]

DESCRIPTION = """\
Wait until pins are ready for an agent, then print their numbers and exit. A pin is ready when it is open, not handed
to a person, not claimed, and its last word is not an agent's. The command returns once nobody has touched a pin for
the quiet time, so the person can finish marking. A pin you answered and left open is not reported again until a
person replies to it or edits it.

With --url the command cannot tell how old a touch is, so it counts the quiet time from its own start and needs
a --timeout at least a minute longer than --quiet.

It only reads. It needs an agent token: for an instance name the token file (limn token path), for --url the
environment variable LIMN_TOKEN, or without it the token that `limn connect` kept when the address is a paper of a
connected home."""

EXITS = """\
exit status:
  0    pins are ready
  1    waiting is pointless: no such instance, the token was refused, or the server is gone
  2    wrong usage
  3    the time is up and no pin is ready"""


class WaitOptions(argparse.Namespace):
    """The options of `limn wait` as argparse fills them in."""

    instance: str | None = None
    url: str | None = None
    quiet: float = 5.0
    timeout: float = 60.0
    json: bool = False


def minutes(text: str) -> float:
    """A number of minutes from 0 to a week."""
    value = float(text)
    if not 0 <= value <= 7 * 24 * 60:
        raise argparse.ArgumentTypeError("must be from 0 to 10080 minutes")
    return value


def parse_wait(argv: Sequence[str]) -> WaitOptions:
    """The options of `limn wait`; wrong usage and --help exit through argparse."""
    parser = argparse.ArgumentParser(
        usage="limn wait <instance> [options]\n       limn wait --url <address> [options]",
        description=DESCRIPTION,
        epilog=EXITS,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("instance", nargs="?", help=argparse.SUPPRESS)
    parser.add_argument("--url", metavar="<address>", help="a server's address instead of an instance name")
    parser.add_argument("--quiet", type=minutes, metavar="<min>", help="minutes without a touched pin (default 5)")
    parser.add_argument("--timeout", type=minutes, metavar="<min>", help="minutes to wait in all (default 60)")
    parser.add_argument("--json", action="store_true", help="print one JSON object instead of text")
    options = parser.parse_args(argv, WaitOptions())
    if (options.instance is None) == (options.url is None):
        parser.error("give an instance name or --url <address>")
    if options.url is not None and options.quiet > 0 and round(options.timeout - options.quiet, 6) < 1:
        parser.error(
            "with --url the quiet time counts from the start, so --timeout must be at least a minute longer than --quiet"
        )
    return options


def _listening(port: int) -> bool:
    """Does anything accept connections on this loopback port?"""
    try:
        socket.create_connection(("127.0.0.1", port), timeout=5).close()
    except OSError:
        return False
    return True


def guarded(token: Token, port: int, own_listener: OwnListener) -> TokenChoice:
    """The token, when this account's process listens on the loopback port it would go to. Another account's listener
    refuses it for good; a port nobody listens on may be a server that is restarting."""
    if own_listener(port):
        return token
    if not _listening(port):
        return NobodyListens()
    if own_listener(port):  # it came up between the two questions
        return token
    return TokenUnusable("port %d is not served by this account, so the token was not sent" % port)


def _instance_address(name: str) -> str:
    """The loopback address the config of the instance gives now. CliError without a config or a port in it."""
    config = config_file(name)
    if env_get(config, "KIND") == "home":
        raise CliError("%s is a home of several papers; name one of them: limn wait --url <its address>" % name)
    port = env_get(config, "PORT")
    if port is None or not port.isascii() or not port.isdigit():
        raise CliError("the config of %s has no usable PORT" % name)
    return f"http://127.0.0.1:{int(port)}"


def _port(base: str) -> int:
    """The port of an address, the scheme's own when it names none."""
    parts = urlsplit(base)
    return parts.port or (443 if parts.scheme == "https" else 80)


def instance_target(name: str, own_listener: OwnListener) -> Target:
    """The target `limn wait <instance>` asks: the instance's loopback port, with its config and its token file read
    each time. CliError when there is no such instance to begin with."""
    _instance_address(name)
    path = config_dir() / f"{name}.token"

    def base() -> str | Gone:
        """Where the instance is by its config, or that it was removed while the command waited."""
        try:
            return _instance_address(name)
        except (CliError, OSError) as gone:
            return Gone(str(gone))

    def token(address: str) -> TokenChoice:
        """The token in the instance's token file, if it may go to who listens now."""
        match read_private_token(path, new_token_command(name)):
            case NoTokenFile():
                return NoToken()
            case RefusedTokenFile(why):
                return TokenUnusable(why)
            case StoredToken(value):
                return guarded(Token(value), _port(address), own_listener)

    advice = Advice(
        refused="the token in %s was revoked, or another server answers on its port (limn list shows the ports). For a "
        "new token: limn token create %s --save --force" % (path, name),
        tokenless="it needs an agent token. The owner makes one: limn token create %s --save" % name,
        away="look at it with: limn status %s" % name,
    )
    return Target(name, base, token, same_clock=True, advice=advice)


def _is_loopback(host: str) -> bool:
    """Is this host this machine's loopback address?"""
    if host == "localhost":
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def _address(url: str) -> SplitResult:
    """The parts of an http(s) address; ValueError for anything else, and for one that carries a password or query."""
    parts = urlsplit(url)
    known = parts.scheme in ("http", "https") and parts.hostname and parts.port != 0
    if not known or parts.query or parts.fragment:
        raise ValueError("--url takes an address such as https://host.example.ts.net:8443")
    if parts.username is not None or parts.password is not None:
        raise ValueError("--url takes no user name or password; set LIMN_TOKEN")
    return parts


def url_target(url: str, value: str | None, own_listener: OwnListener, connected: ConnectedToken) -> Target:
    """The target `limn wait --url` asks, with the token of LIMN_TOKEN or else the one kept for the connected home the
    address is under. The token goes over https, or to this account's own listener on the loopback address; ValueError
    for plain http elsewhere, and for a token that no header can hold, without naming it: http.client would print it
    whole."""
    parts = _address(url)
    host = parts.hostname or ""
    if value and parts.scheme == "http" and not _is_loopback(host):
        raise ValueError("LIMN_TOKEN is not sent over plain http to %s; use its https address" % host)

    if value and not (value.isascii() and value.isprintable() and " " not in value):
        raise ValueError("LIMN_TOKEN holds a space, a line end or another character that no token has; set it again")

    kept = None if value else connected(url)
    if kept is not None:
        return _home_target(url.rstrip("/"), kept, own_listener)

    def token(address: str) -> TokenChoice:
        """The token of the environment, if it may go to who listens now."""
        if not value:
            return NoToken()
        return guarded(Token(value), _port(address), own_listener) if _is_loopback(host) else Token(value)

    base = url.rstrip("/")
    advice = Advice(
        refused="LIMN_TOKEN is not one of its tokens. Its owner makes one: limn token create <instance>",
        tokenless="set LIMN_TOKEN to an agent token of this server. Its owner makes one: limn token create <instance>",
        away="check the address, and whether the server runs: limn status <instance> on its machine",
    )
    return Target(base, lambda: base, token, same_clock=False, advice=advice)


def _home_target(base: str, path: Path, own_listener: OwnListener) -> Target:
    """The target for a paper of a connected home, whose token the file `path` holds. It is read each time: the user may
    connect again while the command waits."""

    def token(address: str) -> TokenChoice:
        """The token in the home's file, if it may go to who listens now."""
        match read_private_token(path, "connect to the home again with limn connect"):
            case NoTokenFile():
                return NoToken()
            case RefusedTokenFile(why):
                return TokenUnusable(why)
            case StoredToken(value):
                loopback = _is_loopback(urlsplit(address).hostname or "")
                return guarded(Token(value), _port(address), own_listener) if loopback else Token(value)

    advice = Advice(
        refused="the home does not accept the token in %s any more; connect again with limn connect" % path,
        tokenless="connect to the home with limn connect",
        away="check the address, and whether the home runs",
    )
    return Target(base, lambda: base, token, same_clock=False, advice=advice)


def _pins_md(now: str | Gone, at_first: str | Gone) -> str:
    """The address of the pin table: where the server is now, or was when an instance has been removed since."""
    match now, at_first:
        case (str(base), _) | (Gone(), str(base)):
            return base + "/pins.md"
        case Gone(), Gone():
            return ""


def cmd_wait(argv: Sequence[str], own_listener: OwnListener, connected: ConnectedToken) -> int:
    """`limn wait` -> exit status (EXITS). ValueError for an address or a config that cannot be used, and the refusal
    of instance_config_store for an unknown instance or a result that nobody got."""
    options = parse_wait(argv)
    if options.url is not None:
        target = url_target(options.url, os.environ.get("LIMN_TOKEN"), own_listener, connected)
    else:
        target = instance_target(options.instance or "", own_listener)
    print(
        "limn: waiting for pins on %s, up to %g minutes" % (target.name, options.timeout), file=sys.stderr, flush=True
    )
    at_first = target.base()
    outcome = wait_for_pins(target, Limits(options.quiet * 60, options.timeout * 60), Clock())
    pins_md = _pins_md(target.base(), at_first)
    match outcome:
        case Ready(pins):
            status, numbers = 0, [int(pin) for pin in pins]
            text = "%d pin%s ready: %s\nRead %s" % (
                len(numbers),
                " is" if len(numbers) == 1 else "s are",
                ", ".join(str(number) for number in numbers),
                pins_md,
            )
            wire: dict[str, object] = {"result": "ready", "pins": numbers, "pins_md": pins_md}
        case NoNewPins():
            status = TIMED_OUT
            text = "No pin is ready after %g minutes." % options.timeout
            wire = {"result": "timeout", "pins": [], "pins_md": pins_md}
        case Failed(why):
            print("limn: %s" % why, file=sys.stderr)
            status, text = 1, ""
            wire = {"result": "failed", "pins": [], "pins_md": pins_md, "message": why}
    if options.json:
        text = json.dumps(wire)
    if text:
        try:
            hand_over(text)
        except OSError as lost:
            raise CliError("the result could not be printed: %s" % one_reason(lost)) from lost
    return status
