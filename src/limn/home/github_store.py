"""github.json (0600): the one place a GitHub token is kept. Its text goes to GitHub and to git's credential question
(limn.home.credential_run), and nowhere else."""

import json
import secrets
from collections.abc import Callable
from pathlib import Path

from limn.home.github_parse import GithubToken, tokens_document, tokens_in
from limn.platform.files import atomic_write, store_lock

FILE = "github.json"
_loads: Callable[[str], object] = json.loads


class TokensUnusable(ValueError):
    """github.json is there and cannot be used. The text says nothing of what it holds."""


def read_tokens(data: Path) -> tuple[GithubToken, ...]:
    """The tokens, none before the first. TokensUnusable for a file that holds anything else."""
    path = data / FILE
    try:
        found = tokens_in(_loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return ()
    except OSError as error:
        raise TokensUnusable("cannot read %s: %s" % (path, error.strerror)) from error
    except (ValueError, RecursionError):
        raise TokensUnusable("%s is no JSON" % path) from None
    if found is None:
        raise TokensUnusable("%s is not a token file of this version" % path)
    return found


def _write(data: Path, tokens: tuple[GithubToken, ...]) -> None:
    """Replace the file."""
    atomic_write(data / FILE, json.dumps(tokens_document(tokens), indent=1) + "\n", 0o600)


def add_token(data: Path, owner: str, secret: str, now: str) -> GithubToken:
    """Keep a token for the repositories of owner. One it had before is replaced: a token is renewed by adding it."""
    with store_lock(data, "github"):
        added = GithubToken(secrets.token_hex(4), owner, secret, now)
        _write(data, (*(t for t in read_tokens(data) if t.owner.lower() != owner.lower()), added))
    return added


def remove_token(data: Path, which: str) -> GithubToken | None:
    """Forget the token of this id or owner; None when there is none."""
    with store_lock(data, "github"):
        held = read_tokens(data)
        gone = next((t for t in held if which in (t.id, t.owner)), None)
        if gone is not None:
            _write(data, tuple(t for t in held if t is not gone))
    return gone
