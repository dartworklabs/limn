"""The command line of a home's server (docs/handbook/home.md), which `limn run` writes from the home's config."""

import argparse
from collections.abc import Sequence
from typing import Literal

from limn.runtime.args import ServeOptions, positive_integer
from limn.runtime.config import UI_LANGS, UiLang
from limn.security.values import AUTH_PROVIDERS


class HomeArguments(argparse.Namespace):
    """The options of a home's server, each with what holds when it is not given."""

    def __init__(self) -> None:
        """What holds without an argument."""
        super().__init__()
        self.name: str = ""  # required
        self.data: str = ""  # required
        self.port: int = 0  # required
        self.address: str | None = None
        self.ui_lang: UiLang | None = None
        self.builds: int | None = None
        self.auth: Literal["tailscale", "local", "trusted-proxy"] = "tailscale"
        self.bind: str = "127.0.0.1"
        self.public_host: list[str] = []
        self.trusted_proxies: str = "127.0.0.1,::1"
        self.proxy_user_header: str = "X-Forwarded-User"
        self.proxy_name_header: str = "X-Forwarded-Preferred-Username"
        self.proxy_email_header: str | None = None
        self.local_user: str | None = None


def home_arguments(version: str, argv: Sequence[str] | None = None) -> HomeArguments:
    """The options of argv, or of this process without one. Wrong ones end the process with argparse's message."""
    ap = argparse.ArgumentParser(prog="limn home run", description="Serve the papers of one home")
    ap.add_argument("--version", action="version", version=version)
    ap.add_argument("--name", required=True, help="The home's name, as limn start takes it")
    ap.add_argument("--data", required=True, metavar="DIR", help="The home's folder: its list, its people and its pins")
    ap.add_argument("--port", required=True, type=positive_integer, help="Port on this machine")
    ap.add_argument("--address", metavar="URL", help="Where people open the home, such as https://limn.example.ts.net")
    ap.add_argument("--ui-lang", choices=UI_LANGS, help="Interface language for a browser that has chosen none")
    ap.add_argument(
        "--builds", type=positive_integer, help="Builds that may run at once (default: a quarter of the CPUs)"
    )
    ap.add_argument("--auth", choices=AUTH_PROVIDERS, help="Who says who people are (see limn serve --help)")
    ap.add_argument("--bind", help="Listen address; anything but 127.0.0.1 needs --auth trusted-proxy")
    ap.add_argument("--public-host", action="append", metavar="NAME[:PORT]", help="A public name of this home")
    ap.add_argument("--trusted-proxies", metavar="IP/CIDR,...", help="The proxies --auth trusted-proxy believes")
    ap.add_argument("--proxy-user-header", help="Header with the user")
    ap.add_argument("--proxy-name-header", help="Header with the display name")
    ap.add_argument("--proxy-email-header", help="Header with the e-mail, used as the login when present")
    ap.add_argument("--local-user", help="The owner's login under --auth local")
    ap.set_defaults(**vars(HomeArguments()))
    return ap.parse_args(argv, HomeArguments())


def as_serve_options(a: HomeArguments) -> ServeOptions:
    """The access part of the options, as limn.runtime.startup.access_options judges it for every server."""
    options = ServeOptions("")
    options.auth, options.bind = a.auth, a.bind
    options.public_host, options.trusted_proxies = a.public_host, a.trusted_proxies
    options.proxy_user_header, options.proxy_name_header = a.proxy_user_header, a.proxy_name_header
    options.proxy_email_header, options.local_user = a.proxy_email_header, a.local_user
    return options
