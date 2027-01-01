"""Audited token issuance and revocation for the `limn token` command.

The request authentication boundary reads tokens through limn.security.access. This module owns
CLI writes under the tokens store lock and never persists or audits a plaintext token.
"""

import json
import re
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from limn.administration.targets import AuditSink
from limn.platform.files import atomic_write, is_away, store_lock
from limn.platform.text import is_text
from limn.security.access import load_tokens, token_hash
from limn.security.token_parse import TokenRow

TOKEN_PREFIX = "limn_"
TOKEN_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,39}")


def _write_tokens(state: Path, rows: list[TokenRow]) -> None:
    """Replace <state>/tokens.json with rows (atomically, mode 0600). A field this version does not read may hold what
    UTF-8 cannot (limn.platform.text.is_text): the text is then all ASCII, which says the same."""
    document = {"version": 1, "tokens": rows}
    text = json.dumps(document, ensure_ascii=False, indent=1) + "\n"
    whole = text if is_text(text) else json.dumps(document, indent=1) + "\n"
    atomic_write(Path(state) / "tokens.json", whole, mode=0o600)


def now_str() -> str:
    """The local wall-clock time as every *_at / created field records it ('YYYY-MM-DD HH:MM:SS')."""
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")


@dataclass(frozen=True)
class AgentOf:
    """Whose agent a token is for: a person's login, and the computer it runs on."""

    owner: str
    device: str


@dataclass(frozen=True)
class ForPaper:
    """The one paper of a home a token is good for."""

    paper: str


def token_create(
    state: Path, name: str | None, audit: AuditSink, whose: AgentOf | ForPaper | None = None
) -> tuple[TokenRow, str]:
    """Creates a token -> (entry, plaintext). Only the hash is stored; the plaintext is returned once and never again.
    With whose the entry says so, and the name of a token nobody named comes from the computer's. Records
    `token_created` {id, name} (and owner, device, or paper) through audit - never the token or its hash. Raises ValueError for a bad or
    taken name, or an unreadable tokens.json (nothing is written then)."""
    state = Path(state)
    if name is not None and not TOKEN_NAME_RE.fullmatch(name):
        raise ValueError("token name must match [A-Za-z0-9][A-Za-z0-9._-]{0,39}: %r" % name)
    state.mkdir(parents=True, exist_ok=True)
    with store_lock(state, "tokens"):
        rows = load_tokens(state, strict=True)
        names = {t["name"] for t in rows}
        if name is None:
            device = whose.device if type(whose) is AgentOf else ""
            named = re.sub(r"[^A-Za-z0-9._-]+", "-", device).strip("-._")[:30]
            base = name = named or "agent"
            n = 1
            while name in names:
                n += 1
                name = "%s-%d" % (base, n)
        elif name in names:
            raise ValueError("a token named %r already exists (revoke it first, or pick another --name)" % name)
        ids = {t["id"] for t in rows}
        tid = secrets.token_hex(4)
        while tid in ids:
            tid = secrets.token_hex(4)
        plain = TOKEN_PREFIX + secrets.token_urlsafe(32)
        entry: TokenRow = {"id": tid, "name": name, "hash": token_hash(plain), "created": now_str()}
        said = {"id": tid, "name": name}
        match whose:
            case AgentOf(owner=owner, device=device):
                entry.update(owner=owner, device=device)
                said.update(owner=owner, device=device)
            case ForPaper(paper=paper):
                entry.update(paper=paper)
                said.update(paper=paper)
            case None:
                pass
        _write_tokens(state, rows + [entry])
        audit("token_created", said)
    return entry, plain


def tokens_adopt(state: Path, rows: Sequence[TokenRow], paper: str, audit: AuditSink) -> int:
    """Takes the tokens of an instance that became a paper of a home into the home's tokens.json, each good for that
    paper alone -> how many are good there now. One that is there already is left as it is; a name that is taken gets a
    number. Records `token_created` {id, name, paper} for each. Raises ValueError for an unreadable tokens.json."""
    if not rows:
        return 0
    with store_lock(state, "tokens"):
        held = load_tokens(state, strict=True)
        names, ids, hashes = ({str(t[key]) for t in held} for key in ("name", "id", "hash"))
        for row in rows:
            if row["hash"] in hashes:
                continue
            name, n = row["name"], 1
            while name in names:
                n += 1
                name = "%s-%d" % (row["name"], n)
            tid = row["id"]
            while tid in ids:
                tid = secrets.token_hex(4)
            entry = row.copy()
            entry.update(id=tid, name=name, paper=paper)
            held.append(entry)
            names.add(name)
            ids.add(tid)
            audit("token_created", {"id": tid, "name": name, "paper": paper})
        _write_tokens(state, held)
    return sum(t.get("paper") == paper for t in held)


def token_revoke(state: Path, ref: str, audit: AuditSink) -> TokenRow | None:
    """Removes the token whose id or name is ref -> the removed entry, or None if there is none. A removal records
    `token_revoked` {id, name} through audit; None writes nothing. ValueError or OSError when the tokens cannot be
    read, so that a token is never said to be gone that comes back with the drive it is on."""
    state = Path(state)
    tokens = state / "tokens.json"
    if not tokens.exists() and not is_away(tokens):
        return None
    with store_lock(state, "tokens"):
        rows = load_tokens(state, strict=True)
        hit = [t for t in rows if t["id"] == ref] or [t for t in rows if t["name"] == ref]
        if not hit:
            return None
        _write_tokens(state, [t for t in rows if t is not hit[0]])
        audit("token_revoked", {"id": hit[0]["id"], "name": hit[0]["name"]})
    return hit[0]
