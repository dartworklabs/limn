"""Malformed token-store envelopes fail closed in HTTP and cannot be rewritten by the CLI."""

import json
import os
import subprocess
import sys

import pytest
from hypothesis import given, seed, settings, strategies as st

from limn.security import access
from limn.security.token_parse import token_rows

from helpers import Base, req, split_resp
from helpers_access import token_create, token_revoke

MALFORMED = [
    7,
    True,
    None,
    "invalid",
    [],
    {},
    {"tokens": 7},
    {"tokens": True},
    {"tokens": "invalid"},
    {"tokens": None},
    {"tokens": {"entry": {"id": "synthetic", "name": "agent", "hash": "ignored"}}},
]


@pytest.mark.parametrize("value", MALFORMED)
def test_unusable_token_file_returns_no_rows_and_strictly_rejects_without_writing(tmp_path, value):
    """Unreadable envelopes admit no tokens and both strict CLI mutations preserve the original file."""
    path = tmp_path / "tokens.json"
    raw = (json.dumps(value) + "\n").encode("utf-8")
    path.write_bytes(raw)
    before = path.stat().st_mtime_ns
    assert access.load_tokens(tmp_path) == []
    with pytest.raises(ValueError, match="not a Limn token file"):
        access.load_tokens(tmp_path, strict=True)
    for operation in (["create", "--name", "synthetic"], ["revoke", "synthetic"]):
        result = subprocess.run(
            [sys.executable, "-m", "limn", "token", *operation, "--state-dir", str(tmp_path)],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            env=dict(os.environ, PYTHONPATH=str(access.__file__).rsplit("/limn/", 1)[0]),
        )
        assert result.returncode != 0
        assert "not a Limn token file" in result.stderr
        assert path.read_bytes() == raw
        assert path.stat().st_mtime_ns == before
        assert not (tmp_path / "audit.jsonl").exists()


class MalformedTokenHTTP(Base):
    """Actual HTTP authentication never falls back to editor identity when the token store is unusable."""

    def test_scalar_tokens_are_401_without_pin_or_token_writes(self):
        """Every malformed envelope denies Bearer reads and writes as bad_token, including with human headers."""
        state = self.src.parent / "state"
        path = state / "tokens.json"
        pins = state / "pins.jsonl"
        for value in MALFORMED:
            raw = (json.dumps(value) + "\n").encode()
            path.write_bytes(raw)
            before = path.stat().st_mtime_ns
            pin_before = pins.read_bytes() if pins.exists() else None
            for method, endpoint, body in [
                ("GET", "/api/pins", b""),
                (
                    "POST",
                    "/api/pin",
                    json.dumps({"file": "main.tex", "lo": 1, "hi": 1, "note": "Must not be saved"}).encode(),
                ),
            ]:
                out = self.talk(
                    req(
                        method,
                        endpoint,
                        body,
                        headers={
                            "Authorization": "Bearer limn_synthetic_unknown",
                            "Tailscale-User-Login": "alice@example.com",
                            "Tailscale-User-Name": "Alice",
                            "Content-Type": "application/json",
                        },
                    )
                )
                code, _, payload = split_resp(out)
                self.assertEqual((code, json.loads(payload).get("reason")), (401, "bad_token"), value)
                self.assertEqual(path.read_bytes(), raw)
                self.assertEqual(path.stat().st_mtime_ns, before)
                self.assertEqual(pins.read_bytes() if pins.exists() else None, pin_before)

    def test_a_deeply_nested_token_file_is_bad_token_not_an_internal_error(self):
        """A tokens.json nested past the parser's depth is an unusable file like any other: the read answers no rows
        and the request is 401 bad_token. It used to raise RecursionError out of the loader, which no caller catches,
        so every bearer request answered 500 internal."""
        state = self.src.parent / "state"
        path = state / "tokens.json"
        path.write_text("[" * 200_000 + "]" * 200_000, encoding="utf-8")
        out = self.talk(
            req("GET", "/api/pins", b"", headers={"Authorization": "Bearer limn_synthetic_unknown"}),
        )
        code, _, payload = split_resp(out)
        self.assertEqual((code, json.loads(payload).get("reason")), (401, "bad_token"))

    def test_one_unusable_entry_shuts_out_nobody_else(self):
        """Half of a surrogate pair in one entry's hash was a 500 for every bearer request, whichever token it sent; in
        its name, one for that token. The entry accepts nothing, and every other token works. The command line lists
        and revokes tokens beside it."""
        state = self.src.parent / "state"
        good, plain = token_create(state, "good")
        for field in ("id", "name", "hash", "created"):
            with self.subTest(field=field):
                odd, odd_plain = token_create(state, "odd-" + field)
                path = state / "tokens.json"
                rows = json.loads(path.read_text())["tokens"]
                rows[-1][field] = "a\ud800b"
                path.write_text(json.dumps({"version": 1, "tokens": rows}))
                codes = []
                for token in (plain, odd_plain):
                    out = self.talk(req("GET", "/api/meta", headers={"Authorization": "Bearer " + token}))
                    codes.append(split_resp(out)[0])
                self.assertEqual(codes, [200, 200 if field == "created" else 401])
                token_revoke(state, "odd-" + field)
                self.assertIn(good["id"], [row["id"] for row in access.load_tokens(state, strict=True)])


def test_tokens_are_made_and_revoked_beside_a_field_that_no_utf_8_can_hold(tmp_path):
    """Half of a surrogate pair in a field this version does not read stopped every change of the token file. The entry
    keeps what it says, and a file without one keeps its letters as they are."""
    token_create(tmp_path, "older")
    path = tmp_path / "tokens.json"
    stored = json.loads(path.read_text(encoding="utf-8"))
    stored["tokens"][0]["note"] = "가\ud800"
    path.write_text(json.dumps(stored), encoding="utf-8")
    token_create(tmp_path, "newer")
    token_revoke(tmp_path, "newer")
    assert json.loads(path.read_text(encoding="utf-8")) == stored
    stored["tokens"][0]["note"] = "가"
    path.write_text(json.dumps(stored), encoding="utf-8")
    token_create(tmp_path, "newer")
    assert '"가"' in path.read_text(encoding="utf-8")


@seed(20261011)
@settings(max_examples=100, deadline=None, database=None)
@given(
    st.one_of(st.none(), st.booleans(), st.integers(), st.text(), st.dictionaries(st.text(), st.integers(), max_size=5))
)
def test_generated_nonlist_token_members_are_no_token_file(value):
    """The pure token-envelope parser refuses any generated nonlist member without an exception."""
    assert token_rows({"tokens": value}) is None
