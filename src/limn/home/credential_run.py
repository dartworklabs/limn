"""git's credential question, answered for a home's repositories: `python -I credential_run.py <github.json> get`.

git runs this with the question on its standard input (gitcredentials(7)). Only https://github.com is answered, and only
for a repository whose owner has a token. It is a program of its own that needs nothing of Limn, so that git starts it in
a few milliseconds, whatever folder it is in."""

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TypeGuard

_loads: Callable[[str], object] = json.loads


def answer(question: str, held: object) -> str:
    """What git is told: a user name and the token, or nothing."""
    asked = dict(line.split("=", 1) for line in question.splitlines() if "=" in line)
    if asked.get("protocol") != "https" or asked.get("host", "").lower() != "github.com":
        return ""
    owner = asked.get("path", "").partition("/")[0].lower()
    for token in _tokens(held):
        match token:
            case {"owner": str(name), "token": str(secret)} if name.lower() == owner and "\n" not in secret:
                return "username=x-access-token\npassword=%s\n" % secret
            case object():
                continue
    return ""


def _is_list(value: object) -> TypeGuard[list[object]]:
    """Whether value is a JSON list."""
    return type(value) is list


def _tokens(held: object) -> list[object]:
    """The entries of github.json."""
    match held:
        case {"version": 1, "tokens": object() as tokens} if _is_list(tokens):
            return tokens
        case object():
            return []


def main(argv: list[str]) -> int:
    """Answer one question. Storing and erasing are not done: the home alone writes its tokens."""
    if len(argv) != 2 or argv[1] != "get":
        return 0
    try:
        held = _loads(Path(argv[0]).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return 0
    sys.stdout.write(answer(sys.stdin.read(65536), held))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
