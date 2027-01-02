"""The link state file pairs.json (spec §2): the four file states, what each reads as, and the bytes of the next write.

Reading is link_queries.read_links (never writes); what a read file says of one pair is link_parse.link_value, and
what a switch writes next is link_parse.next_bytes."""

import json
import os
from pathlib import Path

import pytest

from limn.pins.pairing.link_parse import FORMAT, link_value, next_bytes, parse_links
from limn.pins.pairing.link_queries import read_links
from limn.pins.pairing.model import (
    By,
    LinkDamaged,
    LinkMissing,
    LinkRead,
    LinkUnreadable,
    LinkValue,
    PairKey,
)

MS_EN = PairKey("ms=en")
A_B = PairKey("a=b")
ALICE = {"login": "alice@example.com", "name": "Alice Kim"}


def links_file(tmp_path: Path, obj: object) -> Path:
    """Write obj as pairs.json in tmp_path and answer its path."""
    path = tmp_path / "pairs.json"
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return path


def switch(file, declared, key, linked):
    """The next bytes of a switch of key to linked, at a fixed time by Alice."""
    return next_bytes(file, declared, key, linked, "2026-12-18 10:12:03", 1797556323.4, ALICE)


def test_no_file_reads_every_declared_pair_as_linked(tmp_path):
    file = read_links(tmp_path / "pairs.json")
    assert file == LinkMissing()
    assert link_value(file, MS_EN) == LinkValue(True, None, None, None)
    assert link_value(file, A_B) == LinkValue(True, None, None, None)


def test_a_readable_file_answers_the_entry_or_linked(tmp_path):
    path = links_file(
        tmp_path,
        {
            "format": FORMAT,
            "links": {"ms=en": {"linked": False, "at": "2026-12-18 10:12:03", "ts": 1.5, "by": ALICE}},
        },
    )
    file = read_links(path)
    assert isinstance(file, LinkRead)
    assert link_value(file, MS_EN) == LinkValue(
        False, None, "2026-12-18 10:12:03", By("alice@example.com", "Alice Kim")
    )
    assert link_value(file, A_B) == LinkValue(True, None, None, None)


@pytest.mark.parametrize(
    "data",
    [
        b"not json",
        b"[]",
        json.dumps({"format": "limn-pairs/2", "links": {}}).encode(),
        json.dumps({"links": {}}).encode(),
        json.dumps({"format": "limn-pairs/1", "links": []}).encode(),
        json.dumps({"format": "limn-pairs/1", "links": {"ms=en": {"linked": "false"}}}).encode(),
        json.dumps({"format": "limn-pairs/1", "links": {"ms=en": {"linked": 0}}}).encode(),
        json.dumps({"format": "limn-pairs/1", "links": {"ms=en": {}}}).encode(),
        json.dumps({"format": "limn-pairs/1", "links": {"ms=en": True}}).encode(),
        b"\xff\xfe",
    ],
)
def test_not_json_another_format_or_a_wrong_field_reads_every_pair_as_unlinked_and_damaged(tmp_path, data):
    path = tmp_path / "pairs.json"
    path.write_bytes(data)
    file = read_links(path)
    assert file == LinkDamaged(data)
    assert parse_links(data) == LinkDamaged(data)
    assert link_value(file, MS_EN) == LinkValue(False, "damaged", None, None)
    assert link_value(file, A_B) == LinkValue(False, "damaged", None, None)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file of mode 000")
def test_a_file_that_cannot_be_opened_reads_every_pair_as_unlinked_and_unreadable(tmp_path):
    path = links_file(tmp_path, {"format": FORMAT, "links": {}})
    path.chmod(0)
    try:
        assert read_links(path) == LinkUnreadable()
    finally:
        path.chmod(0o600)
    folder = tmp_path / "other"
    (folder / "pairs.json").mkdir(parents=True)
    file = read_links(folder / "pairs.json")
    assert file == LinkUnreadable()
    assert link_value(file, MS_EN) == LinkValue(False, "unreadable", None, None)


def test_a_link_in_place_of_the_file_is_not_followed(tmp_path):
    real = links_file(tmp_path, {"format": FORMAT, "links": {"ms=en": {"linked": False}}})
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "pairs.json").symlink_to(real)
    assert read_links(tmp_path / "state" / "pairs.json") == LinkUnreadable()


def test_reading_never_changes_the_file(tmp_path, capsys):
    data = b'{"format": "limn-pairs/9"}'
    path = tmp_path / "pairs.json"
    path.write_bytes(data)
    before = (path.stat().st_mtime_ns, sorted(p.name for p in tmp_path.iterdir()))
    read_links(path)
    read_links(path)
    assert path.read_bytes() == data
    assert (path.stat().st_mtime_ns, sorted(p.name for p in tmp_path.iterdir())) == before
    assert capsys.readouterr().err.count("pairs.json") == 1


def test_the_same_value_on_a_readable_file_writes_nothing(tmp_path):
    assert switch(LinkMissing(), [MS_EN], MS_EN, True) is None
    path = links_file(tmp_path, {"format": FORMAT, "links": {"ms=en": {"linked": False}}})
    file = read_links(path)
    assert switch(file, [MS_EN], MS_EN, False) is None
    assert switch(file, [MS_EN, A_B], A_B, True) is None


def test_a_damaged_file_is_rewritten_with_every_declared_pair_named(tmp_path):
    damaged = LinkDamaged(b"oops")
    written = json.loads(switch(damaged, [MS_EN, A_B], MS_EN, True))
    assert written["format"] == FORMAT
    assert written["links"]["ms=en"]["linked"] is True
    assert written["links"]["a=b"] == {"linked": False}
    assert link_value(parse_links(switch(damaged, [MS_EN, A_B], A_B, False)), MS_EN).linked is False
    assert switch(damaged, [MS_EN], MS_EN, False) is not None


def test_a_time_no_float_holds_leaves_the_link_as_it_says():
    """A ts edited by hand is no reason to fail: the entry is read, and the next switch writes a time of its own."""
    huge = b'{"format": "limn-pairs/1", "links": {"ms=en": {"linked": false, "ts": 1' + b"0" * 400 + b"}}}"
    file = parse_links(huge)
    assert link_value(file, MS_EN) == LinkValue(False, None, None, None)
    assert json.loads(switch(file, [MS_EN], MS_EN, True))["links"]["ms=en"]["ts"] < 10**12


def test_an_entry_of_an_undeclared_key_is_not_read_and_not_deleted(tmp_path):
    path = links_file(tmp_path, {"format": FORMAT, "links": {"old=gone": {"linked": False}}})
    file = read_links(path)
    assert link_value(file, MS_EN) == LinkValue(True, None, None, None)
    written = json.loads(switch(file, [MS_EN], MS_EN, False))
    assert written["links"]["old=gone"] == {"linked": False}
    assert written["links"]["ms=en"]["linked"] is False


def test_unknown_entry_fields_and_undeclared_keys_survive_a_write(tmp_path):
    original = {
        "format": FORMAT,
        "note": {"kept": [1, 2]},
        "links": {
            "ms=en": {"linked": True, "color": "red"},
            "a=b": {"linked": False, "future": {"x": 1}},
        },
    }
    file = read_links(links_file(tmp_path, original))
    written = json.loads(switch(file, [MS_EN, A_B], MS_EN, False))
    assert written["note"] == {"kept": [1, 2]}
    assert written["links"]["ms=en"]["color"] == "red"
    assert written["links"]["ms=en"]["linked"] is False
    assert written["links"]["a=b"] == {"linked": False, "future": {"x": 1}}
    # The pair reversed since (en=ms) has no entry of its own: it starts linked.
    reversed_pair = PairKey("en=ms")
    assert link_value(parse_links(json.dumps(written).encode()), reversed_pair) == LinkValue(True, None, None, None)


def test_half_a_character_in_a_field_never_stops_a_switch():
    """A JSON escape may name half a surrogate pair. The pair is switched all the same, and the field stays as it was."""
    original = (
        b'{"format": "limn-pairs/1", "links": {"ms=en": {"linked": true, "later": "a\\ud800"}}, "top": "\xea\xb0\x80"}'
    )
    written = switch(parse_links(original), [MS_EN], MS_EN, False)
    assert written is not None
    file = parse_links(written)
    assert link_value(file, MS_EN).linked is False
    obj = json.loads(written)
    assert (obj["links"]["ms=en"]["later"], obj["top"]) == ("a\ud800", "가")


def test_the_written_entry_has_linked_at_ts_and_by():
    written = json.loads(switch(LinkMissing(), [MS_EN], MS_EN, False))
    assert written == {
        "format": FORMAT,
        "links": {"ms=en": {"linked": False, "at": "2026-12-18 10:12:03", "ts": 1797556323.4, "by": ALICE}},
    }
    by = {"login": "alice@example.com", "name": "Alice Kim", "pic": "https://example.com/a.png"}
    entry = json.loads(next_bytes(LinkMissing(), [MS_EN], MS_EN, False, "x", 1.0, by))["links"]["ms=en"]
    assert entry["by"] == ALICE


def test_an_unreadable_file_gives_nothing_to_write():
    assert switch(LinkUnreadable(), [MS_EN], MS_EN, True) is None
