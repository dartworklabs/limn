"""Where an instance's config lives and how one value is read from it, by the rules of instances.sh."""

import os
import re
from pathlib import Path

INSTANCE_RE = re.compile(r"[a-z0-9][a-z0-9-]*")
# White space in a config: what [[:space:]] matches in instances.sh. str.strip() would also take a no-break space, for example.
CONFIG_SPACE = " \t\n\v\f\r"


class CliError(Exception):
    """A refusal of a `limn` command the user can act on; main() prints its message as one `limn: ...` line on stderr
    and exits with status 1."""


class NoConfig(CliError):
    """The instance has no config on this account."""


def config_text(path: Path, errors: str = "strict") -> str:
    """The text of a config as the file holds it. A CR stays a CR, where Path.read_text() would make a line end of it."""
    with path.open(encoding="utf-8", errors=errors, newline="") as file:
        return file.read()


def config_value(raw: str) -> str:
    """The value of a config line from the text after its "=": trailing white space is dropped, then one layer of matching
    single or double quotes. Leading white space stays, and nothing inside is unescaped."""
    v = raw.rstrip(CONFIG_SPACE)
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    return v


def env_get(path: Path, key: str) -> str | None:
    """One KEY=VALUE from an instance config, read without a shell — the same rules as env_get in instances.sh: a line ends
    at LF, with or without a CR before it, white space before KEY is skipped, config_value() takes the value and the last
    matching line wins. None if the key is absent."""
    val = None
    for raw in config_text(path, errors="replace").split("\n"):
        name, equals, value = raw.removesuffix("\r").partition("=")
        if equals and name.lstrip(CONFIG_SPACE) == key:
            val = config_value(value)
    return val


def xdg(var: str, default: str) -> Path:
    """The XDG base folder in environment variable var, or ~/<default> when it is unset or empty."""
    return Path(os.environ.get(var) or (Path.home() / default))


def check_instance_name(name: str) -> None:
    """Raise CliError unless name is a valid instance name - the rule of valid_name in instances.sh."""
    if not INSTANCE_RE.fullmatch(name or "") or name == "serve":
        raise CliError("name must match [a-z0-9-]+ (must start with a letter/digit, 'serve' is reserved): '%s'" % name)


def config_dir() -> Path:
    """The instance config folder, resolved as instances.sh does: $LIMN_CONFIG_DIR, else $XDG_CONFIG_HOME/limn,
    else ~/.config/limn."""
    return Path(os.environ.get("LIMN_CONFIG_DIR") or xdg("XDG_CONFIG_HOME", ".config") / "limn")


def new_token_command(name: str) -> str:
    """How the owner replaces the token file of instance <name> when it cannot be used."""
    return "make a new one: limn token create %s --save --force" % name


def config_file(name: str) -> Path:
    """The config of instance <name>: $LIMN_CONFIG_DIR/<name>.env (default $XDG_CONFIG_HOME/limn), then the
    $LIMN_SOURCE_DIR copy. CliError for an invalid name, NoConfig when neither is there."""
    check_instance_name(name)
    cfg = config_dir()
    for folder in (cfg, Path(os.environ.get("LIMN_SOURCE_DIR") or cfg)):
        file = folder / ("%s.env" % name)
        if file.is_file():
            return file
    raise NoConfig("no config found: %s; limn list shows the instances there are" % (cfg / ("%s.env" % name)))
