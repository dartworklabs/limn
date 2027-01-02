"""`limn home init` and the folder of a home that the other commands work on (docs/handbook/home.md, §설치와 수명)."""

import argparse
import getpass
import os
import shutil
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

from limn.administration.doctor_answer_parse import tailnet_identity
from limn.administration.doctor_values import CannotPublish
from limn.administration.instance_config_store import (
    INSTANCE_RE,
    CliError,
    NoConfig,
    check_instance_name,
    config_dir,
    config_file,
    env_get,
    xdg,
)
from limn.administration.targets import instance_state_dir
from limn.administration.token_state import now_str
from limn.platform.files import atomic_write
from limn.runtime.paths import ACCESS_FILE, PEOPLE_FILE
from limn.security.access_store import access_text, read_access
from limn.security.people_store import PeopleUnreadable, add_member, load_people, people_text
from limn.security.values import AUTH_PROVIDERS

Manage = Callable[[Sequence[str]], int]  # the instance manager (instances.sh), its exit status back
ACCESS = "access"


class InitOptions(argparse.Namespace):
    """The options of `limn home init`."""

    name: str = ""
    owner: str | None = None
    owner_name: str | None = None
    data: str | None = None
    auth: str = "tailscale"
    port: str | None = None
    ts_port: str | None = None
    address: str | None = None
    ui_lang: str | None = None
    bind: str | None = None
    public_host: Sequence[str] = ()
    trusted_proxies: str | None = None
    proxy_user_header: str | None = None
    proxy_name_header: str | None = None
    proxy_email_header: str | None = None
    no_serve: bool = False
    no_start: bool = False


def _init_parser() -> argparse.ArgumentParser:
    """The command line of `limn home init`."""
    ap = argparse.ArgumentParser(
        prog="limn home init",
        description="Set up a home: one address for many papers. It makes the folder, puts you on its list as the "
        "owner, reserves a port pair and starts it.",
    )
    ap.add_argument("name", help="name of the home, as limn start takes it (a-z, 0-9 and -)")
    ap.add_argument("--owner", metavar="LOGIN", help="the owner's login (default: this machine's tailnet user, or you)")
    ap.add_argument("--owner-name", metavar="NAME", help="the owner's name as people see it")
    ap.add_argument(
        "--auth",
        choices=AUTH_PROVIDERS,
        help="who says who people are: tailscale (default), local for this computer alone, or trusted-proxy behind "
        "your own login page",
    )
    ap.add_argument("--data", metavar="DIR", help="the folder of everything it keeps; an earlier home's is taken over")
    ap.add_argument("--address", metavar="URL", help="where people open it, when not its tailnet address")
    ap.add_argument("--port", help="port on this machine (default: chosen)")
    ap.add_argument("--ts-port", help="port on the tailnet (default: chosen)")
    ap.add_argument("--ui-lang", choices=("ko", "en"), help="language for a browser that has chosen none")
    ap.add_argument("--bind", help="listen address; anything but 127.0.0.1 needs --auth trusted-proxy")
    ap.add_argument("--public-host", action="append", default=[], metavar="NAME[:PORT]", help="a public name of it")
    ap.add_argument("--trusted-proxies", metavar="IP/CIDR,...", help="the proxies --auth trusted-proxy believes")
    for which in ("user", "name", "email"):
        ap.add_argument("--proxy-%s-header" % which, metavar="NAME", help="the proxy's header with the %s" % which)
    ap.add_argument("--no-serve", action="store_true", help="do not publish it with `tailscale serve`")
    ap.add_argument("--no-start", action="store_true", help="set it up only; limn start <name> turns it on")
    return ap


def _said(*command: str) -> str:
    """What a program prints; nothing when it is not there or fails."""
    if shutil.which(command[0]) is None:
        return ""
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout if done.returncode == 0 else ""


def default_owner(auth: str) -> str:
    """The login of the person who sets the home up. CliError when nobody can tell."""
    if auth == "local":
        return getpass.getuser()
    if auth == "tailscale":
        match tailnet_identity(_said("tailscale", "status", "--json") or "{}"):
            case (_host, login):
                if login is not None:
                    return login
            case CannotPublish():
                pass
    raise CliError("give the owner's login, as people sign in with it: --owner alice@example.com")


def default_folder(name: str) -> Path:
    """Where a home keeps everything when nobody says: $LIMN_DATA_ROOT/home/<name>."""
    root = Path(os.environ.get("LIMN_DATA_ROOT") or xdg("XDG_DATA_HOME", ".local/share") / "limn")
    return root / "home" / name


def make_people(data: Path, owner: str, name: str | None) -> bool:
    """Give the home's folder its list of people with this owner, and the word that the list decides who comes in. True
    when it was made; a folder that has an owner already keeps its people."""
    access = data / ACCESS
    for folder in (data, access):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder.chmod(0o700)
    match load_people(access / PEOPLE_FILE):
        case PeopleUnreadable(reason=reason):
            raise CliError(reason)
        case list() as rows:
            pass
    made = not any(row.get("role") == "owner" for row in rows)
    if made:
        try:
            add_member(rows, owner, "owner", name)
        except ValueError as error:
            raise CliError(str(error)) from error
        atomic_write(access / PEOPLE_FILE, people_text(rows), mode=0o600)
    if read_access(access / ACCESS_FILE).managed != "managed":
        atomic_write(access / ACCESS_FILE, access_text(True, now_str(), owner), mode=0o600)
    return made


def _config_keys(options: InitOptions, data: Path, owner: str) -> list[str]:
    """The config's lines that the command line gives."""
    given: dict[str, str | None] = {
        "STATE_DIR": str(data),
        "AUTH": options.auth,
        "PORT": options.port,
        "TS_PORT": options.ts_port,
        "ADDRESS": options.address,
        "UI_LANG": options.ui_lang,
        "BIND": options.bind,
        "PUBLIC_HOSTS": ",".join(options.public_host) or None,
        "TRUSTED_PROXIES": options.trusted_proxies,
        "PROXY_USER_HEADER": options.proxy_user_header,
        "PROXY_NAME_HEADER": options.proxy_name_header,
        "PROXY_EMAIL_HEADER": options.proxy_email_header,
        "LOCAL_USER": owner if options.auth == "local" else None,
    }
    return ["%s=%s" % (key, value) for key, value in given.items() if value]


def _config_of(name: str) -> Path | None:
    """The config of this name, None when it is free."""
    try:
        return config_file(name)
    except NoConfig:
        return None


def _set_up_again(options: InitOptions, config: Path) -> int:
    """`limn home init` of a name that has a config: a home whose list of people was lost gets one, anything else is left
    alone."""
    if is_home(options.name):
        data = home_folder(options.name)
        owner = options.owner or default_owner(env_get(config, "AUTH") or "tailscale")
        if data.is_dir() and make_people(data, owner, options.owner_name):
            print("owner   %s - the list of people was empty: limn start %s" % (owner, options.name))
            print("the others come back from a backup: limn home restore --access <file>")
            return 0
    raise CliError("'%s' is set up already: %s - limn start %s turns it on" % (options.name, config, options.name))


def has_units() -> bool:
    """Whether this machine keeps servers running for an account (systemd)."""
    return shutil.which("systemctl") is not None


def cmd_home_init(argv: Sequence[str], manage: Manage) -> int:
    """`limn home init` -> exit status."""
    options = _init_parser().parse_args(argv, InitOptions())
    check_instance_name(options.name)
    if (known := _config_of(options.name)) is not None:
        return _set_up_again(options, known)
    owner = options.owner or default_owner(options.auth)
    data = Path(options.data).expanduser().resolve() if options.data else default_folder(options.name)
    if data.is_dir() and any(data.iterdir()) and not (data / ACCESS).is_dir():
        raise CliError("%s holds something else than a home - give an empty folder with --data" % data)
    made = make_people(data, owner, options.owner_name)
    if (status := manage(["_home-config", options.name, *_config_keys(options, data, owner)])) != 0:
        return status
    print("folder  %s" % data)
    print("owner   %s" % owner if made else "people  as the folder has them: limn member list %s" % options.name)
    if options.no_start or not has_units():
        print("not started - %s" % (("limn start %s" if has_units() else "limn home run %s") % options.name))
        return 0
    serve = ["--no-serve"] if options.no_serve or options.auth != "tailscale" else []
    status = manage(["start", options.name, *serve])
    if status == 0:
        print("next: limn home github add <owner>   to connect repositories of a GitHub user or organization")
        print("      limn home roots add <folder>   to connect folders of this machine")
        print("      limn home import <instance>    to bring an instance of this account in")
    return status


def is_home(name: str) -> bool:
    """Whether the instance of this name is a home."""
    return env_get(config_file(name), "KIND") == "home"


def home_folder(name: str) -> Path:
    """The folder of the home of this name. CliError when there is none."""
    config = config_file(name)
    state = env_get(config, "STATE_DIR")
    if not is_home(name) or not state:
        raise CliError("'%s' is an instance of one manuscript, not a home - limn home init sets one up" % name)
    return Path(state)


def _configs() -> list[str]:
    """The names of this account's instances, homes among them."""
    own = config_dir()
    folders = {own, Path(os.environ.get("LIMN_SOURCE_DIR") or own)}
    names = {config.stem for folder in folders for config in folder.glob("*.env") if config.is_file()}
    return sorted(name for name in names if INSTANCE_RE.fullmatch(name))


def chosen_home(name: str | None) -> tuple[str, Path]:
    """The home of this name and its folder; without a name the only one this account has. CliError when that is not one."""
    if name is not None:
        return name, home_folder(name)
    homes = [one for one in _configs() if is_home(one)]
    if len(homes) == 1:
        return homes[0], home_folder(homes[0])
    if not homes:
        raise CliError("this account has no home yet - limn home init <name> sets one up")
    raise CliError("this account has several homes: say which with --home (%s)" % ", ".join(homes))


def instance_at(port: int) -> tuple[str, Path] | None:
    """The instance of one manuscript whose config has this port, with its state folder."""
    for name in _configs():
        if not is_home(name) and env_get(config_file(name), "PORT") == str(port):
            return name, instance_state_dir(name)
    return None
