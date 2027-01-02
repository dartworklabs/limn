#!/usr/bin/env python3
"""Limn's home: one address for many papers (docs/handbook/home.md).

`limn run` starts it from the config of a home (KIND=home). It lets people in by one list, shows them the papers, and
hands each request for a paper to that paper's own `limn serve`, which it starts and keeps. Nothing but 127.0.0.1 is
listened on unless an authenticating proxy stands in front (--auth trusted-proxy).

Python 3.10 standard library only.
"""

import os
import secrets
import signal
import sys
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from pathlib import Path

if __package__ in (None, ""):
    # Run as a file (python .../limn/home_server.py, how instances start): make the sibling modules importable as limn.*.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from limn.administration import (
    AgentOf,
    config_dir,
    instances_serving,
    paper_claimed,
    papers_elsewhere,
    token_create,
    token_revoke,
)
from limn.connect import served_message
from limn.home import (
    Home,
    HomeNeeds,
    HomeOptions,
    InstanceName,
    Opened,
    Other,
    OtherHome,
    OtherInstance,
    PaperId,
    assemble_home,
    open_home,
)
from limn.platform.files import FolderHold
from limn.platform.lasting_output import lasting_output
from limn.platform.readiness import start_readiness
from limn.platform.spare_memory import return_spare_memory
from limn.platform.utf8_mode import enter_utf8_mode
from limn.runtime import startup
from limn.runtime.activity import StatusReporter
from limn.runtime.config import AccessOptions
from limn.runtime.home_args import HomeArguments, as_serve_options, home_arguments
from limn.runtime.startup import APP_NAME, StartupRefused, app_version
from limn.viewer import read_shared_look
from limn.web.connections import BoundedServer, BoundedServer6
from limn.web.guarded import Server

CONNECTIONS = 512  # at once: each open viewer keeps a few


@dataclass(frozen=True)
class StartedHome:
    """A home that listens, and its hold on its folder."""

    home: Home
    server: Server
    hold: FolderHold


def now() -> str:
    """This server's wall-clock time as every stored moment has it."""
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")


def say(line: str) -> None:
    """Print a line of the log at once."""
    print(line, flush=True)


def others(data: Path, manuscript: Path, args: tuple[str, ...], repository: str | None, main: str) -> tuple[Other, ...]:
    """What else of this account has a manuscript of the home whose folder is data."""
    homes = papers_elsewhere(data, manuscript, args, repository, main)
    return (
        *(OtherHome(InstanceName(one.home), PaperId(one.paper), one.state) for one in homes),
        *(
            OtherInstance(InstanceName(one.name), one.state)
            for one in instances_serving(manuscript, args, repository, main)
        ),
    )


def needs(address: str | None, data: Path) -> HomeNeeds:
    """What the other features do for the home of the folder data, at this address."""
    look = read_shared_look()
    return HomeNeeds(
        claimed=partial(paper_claimed, address),
        others=partial(others, data),
        one_start=config_dir() / ".homes.lock",
        create_token=lambda folder, login, device, record: token_create(folder, None, record, AgentOf(login, device)),
        revoke_token=token_revoke,
        mcp=served_message,
        tokens_css=look.tokens,
        font_version=look.font_version,
        messages=look.messages,
        shared_file=look.file,
        now=now,
        say=say,
    )


def turns(asked: int | None) -> int:
    """How many builds run at once: a quarter of the CPUs, two at least, as nobody waits alone for one of them."""
    return asked or max(2, (os.cpu_count() or 1) // 4)


def listen(home: Home, options: AccessOptions, port: int) -> Server | StartupRefused:
    """Listen on the home's port."""
    listener = BoundedServer6 if ":" in options.bind else BoundedServer
    try:
        return listener((options.bind, port), home.handler(), max_connections=CONNECTIONS)
    except OSError as error:
        return startup.listen_refusal(options.bind, port, error)


def start(a: HomeArguments) -> StartedHome | StartupRefused:
    """Every step of the start until one refuses. People are answered before the papers' servers are: the list shows
    those that are not there yet."""
    match startup.access_options(as_serve_options(a)):
        case StartupRefused() as refused:
            return refused
        case AccessOptions() as options:
            pass
    address = a.address.rstrip("/") if a.address else None
    data = Path(a.data).expanduser().resolve()
    match open_home(a.name, data, options):
        case StartupRefused() as refused:
            return refused
        case Opened(folders=folders, hold=hold):
            pass
    asked = HomeOptions(
        folders=folders,
        port=a.port,
        address=address,
        access=options,
        ui_lang=a.ui_lang,
        turns=turns(a.builds),
        key=secrets.token_urlsafe(32),
        name=APP_NAME,
        version=app_version(),
        name_of_home=a.name,
    )
    try:
        home = assemble_home(asked, needs(address, data))
    except (OSError, ValueError, RuntimeError) as error:
        hold.release()
        return StartupRefused("limn home: %s" % error)
    match listen(home, options, a.port):
        case StartupRefused() as refused:
            hold.release()
            return refused
        case Server() as server:
            pass
    home.start()
    report_to_manager(home, server)
    say("limn home '%s' — %s" % (a.name, address or "http://%s:%d" % (options.bind, server.server_port)))
    say("  papers  %d, pins and people in %s" % (len(home.desk.listed()), data))
    say("  access  %s, builds at once %d" % (options.auth, asked.turns))
    return StartedHome(home, server, hold)


def report_to_manager(home: Home, server: Server) -> None:
    """Tell systemd, where it runs the home, whether the home is in use: an update waits for a quiet moment."""
    address = os.environ.get("NOTIFY_SOCKET")
    if not address:
        return
    server.report_activity = StatusReporter(address, home.web.activity, home.busy)
    if name := os.environ.get("LIMN_READINESS_INSTANCE"):
        try:
            server.readiness = start_readiness(name, server.server_port)
        except (OSError, ValueError):
            print("warning: managed version checks unavailable", file=sys.stderr)


def _end(signum: int, _frame: object) -> None:
    """End the home as a managed stop does; the same signal again ends the process at once."""
    signal.signal(signum, signal.SIG_DFL)
    raise SystemExit(0)


@lasting_output()
def serve(a: HomeArguments) -> None:
    """Start the home and serve until stopped. Then nothing new is let in, what was being answered is given a moment, and
    every paper's server ends."""
    return_spare_memory()
    for name in (signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(name) is signal.SIG_DFL:
            signal.signal(name, _end)
    match start(a):
        case StartupRefused() as refused:
            print(refused.message, file=sys.stderr)
            sys.exit(refused.status)
        case StartedHome() as started:
            pass
    try:
        started.server.serve_forever()
    finally:
        try:
            started.server.server_close()
        finally:
            started.home.close()
            started.home.web.activity.wait_answered()
            started.hold.release()


def main() -> None:
    """Serve the home of this process's command line."""
    serve(home_arguments("%s %s" % (APP_NAME, app_version())))


if __name__ == "__main__":
    enter_utf8_mode()
    main()
