"""How `limn serve --home <launch file>` starts: the launch file read, the options it may not stand beside, the access
settings it gives, and the watch that ends the server with its home (docs/handbook/home.md)."""

import json
import os
import signal
import threading
from dataclasses import dataclass
from pathlib import Path

from limn.runtime import startup
from limn.runtime.args import ServeOptions
from limn.runtime.config import AccessOptions
from limn.runtime.home_launch import HomeLaunch
from limn.security.hosts_parse import parse_networks, parse_public_hosts
from limn.security.values import is_auth_provider

# The options a launch file decides, or that a home's server never has: naming one beside --home is a mistake about
# which of the two holds.
HOME_DECIDES = (
    "port",
    "max_connections",
    "allow",
    "no_origin_check",
    "instance_url",
    "ignore_claims",
    "auth",
    "agent_loopback",
    "tailnet_agent",
    "bind",
    "i_know_this_is_insecure",
    "public_host",
    "trusted_proxies",
    "proxy_user_header",
    "proxy_name_header",
    "proxy_email_header",
    "members_only",
    "local_user",
    "agent_token_file",
)


def launch_object(text: str) -> dict[str, object]:
    """The JSON object a launch file holds; empty for text that holds none."""
    try:
        return json.loads(text, object_pairs_hook=dict[str, object]) if text.startswith("{") else {}
    except (ValueError, RecursionError):
        return {}


def read_launch(path: Path) -> HomeLaunch | startup.StartupRefused:
    """The launch file at path, or the refusal to start: one that is missing, incomplete or of another version starts
    nothing, since what it leaves out could only be guessed."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError) as error:
        return startup.StartupRefused("cannot read the launch file %s: %s" % (path, error))
    match launch_object(text):
        case {
            "schema": "limn-launch/1",
            "paper": str(paper),
            "key": str(key),
            "socket": str(socket),
            "access": str(access),
            "port": int(port),
            "provider": str(provider),
            "public_hosts": str(hosts),
            "pull_branch": (str() | None) as pull_branch,
            "turns_folder": str(turns_folder),
            "turns": int(turns),
        } if paper and key and port > 0 and turns > 0 and is_auth_provider(provider):
            try:
                public_hosts = parse_public_hosts(hosts.split())
            except ValueError as error:
                return startup.StartupRefused("the launch file %s: %s" % (path, error))
            return HomeLaunch(
                paper=paper,
                key=key,
                socket=Path(socket),
                access=Path(access),
                port=port,
                provider=provider,
                public_hosts=public_hosts,
                pull_branch=pull_branch,
                turns_folder=Path(turns_folder),
                turns=turns,
            )
        case object():
            return startup.StartupRefused("the launch file %s is not one this version of Limn reads" % path)


def home_launch(a: ServeOptions, unset: ServeOptions) -> HomeLaunch | startup.StartupRefused | None:
    """The launch of a command line with --home, None for a server of its own, or the refusal of one that names what the
    home decides (HOME_DECIDES), a state folder left to chance, or a build on this machine: a figure document's command
    and the host's TeX would run a manuscript's code as the account that holds every paper. unset is the same command
    line with nothing given."""
    if a.home is None:
        return None
    given: list[str] = [name for name in HOME_DECIDES if vars(a)[name] != vars(unset)[name]]
    if given:
        return startup.StartupRefused(
            "--home decides %s itself" % ", ".join("--" + name.replace("_", "-") for name in given)
        )
    if a.state_dir is None:
        return startup.StartupRefused("--home needs --state-dir")
    if a.doc_build:
        return startup.StartupRefused(
            "--home runs no --doc-build: it would run the manuscript's own program without isolation"
        )
    if a.tex == "host":
        return startup.StartupRefused("--home builds in containers only, not with --tex host")
    return read_launch(Path(a.home))


def home_access(launch: HomeLaunch) -> AccessOptions:
    """The access options of a server under a home: people by the home's word alone, no headerless agent, and nobody who
    is not on the list."""
    return AccessOptions(
        auth="home",
        bind="127.0.0.1",
        agent_loopback=False,
        tailnet_agent=False,
        public_hosts=launch.public_hosts,
        trusted_proxies=parse_networks("127.0.0.1"),
        proxy_user_header="X-Forwarded-User",
        proxy_name_header="X-Forwarded-Preferred-Username",
        proxy_email_header=None,
        members_only=False,
        local_user=None,
        insecure=False,
        agent_token_file=None,
    )


def end_with_home(pipe: int = 0) -> threading.Thread:
    """End this process as SIGTERM does once pipe closes: the home holds the other end and writes nothing, so its end -
    also by SIGKILL - is the one thing that closes it. Returns the watching thread."""

    def watch() -> None:
        """Wait for the home's end."""
        try:
            while os.read(pipe, 1024):
                pass
        except OSError:
            pass
        os.kill(os.getpid(), signal.SIGTERM)

    thread = threading.Thread(target=watch, name="limn-home-watch", daemon=True)
    thread.start()
    return thread


@dataclass(frozen=True)
class WayIn:
    """How requests reach this server and who they can be: its access options, and the launch of its home under --home."""

    access: AccessOptions
    home: HomeLaunch | None


def way_in(a: ServeOptions, unset: ServeOptions) -> WayIn | startup.StartupRefused:
    """The access options of the command line, or of the launch file that --home names, or the refusal to start. Under a
    home the watch for its end begins here, before any build. unset is the same command line with nothing given."""
    match home_launch(a, unset):
        case startup.StartupRefused() as refused:
            return refused
        case HomeLaunch() as home:
            end_with_home()
            return WayIn(home_access(home), home)
        case None:
            pass
    match startup.access_options(a):
        case startup.StartupRefused() as refused:
            return refused
        case AccessOptions() as access_opts:
            return WayIn(access_opts, None)
