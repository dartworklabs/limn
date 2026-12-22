"""Where an instance's config lives and how one value is read from it, by the rules of instances.sh."""

import os
import re
from pathlib import Path

INSTANCE_RE = re.compile(r"[a-z0-9][a-z0-9-]*")


class CliError(Exception):
    """A refusal of a `limn` command the user can act on; main() prints its message as one `limn: ...` line on stderr
    and exits with status 1."""


class NoConfig(CliError):
    """The instance has no config on this account."""


def env_get(path: Path, key: str) -> str | None:
    """One KEY=VALUE from an instance config, read without a shell — the same rules as env_get in instances.sh:
    the last matching line wins, leading whitespace before KEY and trailing whitespace are dropped, and one layer
    of matching single or double quotes is removed. None if the key is absent."""
    val = None
    pat = re.compile(r"^[ \t\f\v]*" + re.escape(key) + "=")
    for raw in path.read_text(encoding="utf-8", errors="replace").split("\n"):
        line = raw[:-1] if raw.endswith("\r") else raw
        m = pat.match(line)
        if not m:
            continue
        v = line[m.end() :].rstrip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        val = v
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


def config_file(name: str) -> Path:
    """The config of instance <name>: $LIMN_CONFIG_DIR/<name>.env (default $XDG_CONFIG_HOME/limn), then the
    $LIMN_SOURCE_DIR copy. CliError for an invalid name, NoConfig when neither is there."""
    check_instance_name(name)
    cfg = config_dir()
    for folder in (cfg, Path(os.environ.get("LIMN_SOURCE_DIR") or cfg)):
        file = folder / ("%s.env" % name)
        if file.is_file():
            return file
    raise NoConfig("no config found: %s" % (cfg / ("%s.env" % name)))
