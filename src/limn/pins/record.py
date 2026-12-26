"""Which stored pin records the store accepts, parsed: one pins.jsonl or Trash line into its pin, or Broken
(docs/handbook/api.md §핀 레코드).

The store (limn.pins.store.PinStore) trusts and indexes a few fields of every record - id, where the pin is, the thread
the viewer renders as-is - so a line whose fields do not have their stored shape is treated as broken: kept aside
with its original bytes, never served or rewritten. Checking id alone is not enough: a single record with a string
lo or no file turns every GET/POST into a 500, and because the pins.jsonl write commits right before that 500, a
retry creates a duplicate pin (observed).

A record that passes is parsed into its state type (limn.pins.model.parse_pin, or TrashedPin for a Trash entry), so
a reader of the store holds a typed pin whose shared fields the check has already vouched for: an integer id, a
place (a LineSpan or a Region), a thread of well-formed entries, and every optional field either missing, null or
of its stored kind.

Every optional field may be missing (a legacy record), and a field this version does not know passes untouched (an
older server must not drop what a newer one wrote, docs/adr/0005-pin-scoped-changes.md, 0006). The check changes
when a stored field is added or its shape changes - together with the records limn.pins.editing.rules and
limn.pins.lifecycle.rules write.

Pure. Two shapes it checks are owned by modules that are not: a document key (limn.runtime.documents.DOC_KEY_RE) and a
recorded actor (limn.security.people_store.is_actor). The composition root passes both in (server.parse_record).
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from posixpath import isabs  # os.path.isabs on POSIX, the only platform Limn runs on - string work only
from typing import TypeGuard

from limn.pins.element import is_element_record
from limn.pins.model import (
    Pin,
    Record,
    TrashedPin,
    is_frac,
    is_kind_req,
    is_list,
    is_object,
    is_region_pin,
    is_texts,
    is_thread_ev,
    parse_pin,
)
from limn.pins.revision import valid_changes
from limn.pins.suggestion import is_suggest_record
from limn.platform.values import is_int, is_num

# How many levels below a stored record its values may lie. Answers copy and encode a record recursively, and values
# about 950 levels down end that in a RecursionError for every request that lists the pins. What Limn stores lies a
# handful of levels down.
MAX_NESTING = 100


def _is_text(v: object) -> bool:
    """A JSON string."""
    return isinstance(v, str)


def _is_flag(v: object) -> bool:
    """A JSON boolean."""
    return isinstance(v, bool)


# The kind of each optional field the check knows by its name; a null counts as missing. The viewer renders most of them
# as they are. Epoch seconds (is_num) are named apart from the *_at texts, but for synced_at.
_OPTIONAL: Mapping[str, Callable[[object], bool]] = {
    **dict.fromkeys(("note", "close_reply", "close_ref"), _is_text),
    **dict.fromkeys(("name", "kind", "via", "scope", "sync", "pdf_build", "frac_build", "file_rel"), _is_text),
    **dict.fromkeys(("raw_lo", "raw_hi", "rev"), is_int),
    **dict.fromkeys(("synced_at", "score", "fill", "claim_until", "claim_ts", "eta_ts"), is_num),
    **dict.fromkeys(("done", "stale", "review", "rival"), _is_flag),
    "changes": valid_changes,
    "el": is_element_record,  # a figure pin's element (limn.pins.element)
    "suggest": is_suggest_record,  # a suggested edit (limn.pins.suggestion)
    "kind_req": is_kind_req,
    "mentions": is_texts,
    "assignee": lambda v: isinstance(v, str) and v != "",
    "frac": is_frac,
}


@dataclass(frozen=True)
class Broken:
    """A stored line the store does not trust: not JSON, not an object, or a field it checks has the wrong shape. The
    store skips it, reports its line number, and keeps the file's original bytes before its next rewrite."""


def parse_record(r: object, is_doc_key: Callable[[str], object], is_actor: Callable[[object], bool]) -> Pin | Broken:
    """The pin a parsed pins.jsonl line holds (its state type, every field lifted or kept as stored), or Broken when
    the store may not trust it (fits_record). Never raises and never changes r."""
    if not fits_record(r, is_doc_key, is_actor):
        return Broken()
    return parse_pin(r)


def parse_trashed(
    r: object, is_doc_key: Callable[[str], object], is_actor: Callable[[object], bool]
) -> TrashedPin | Broken:
    """The Trash copy a parsed pins.dropped.jsonl line holds (TrashedPin: the drop lifted, the rest the pin it was), or
    Broken by the same check as a live pin (fits_record: dropped_at is an *_at time, dropped_by a *_by actor)."""
    if not fits_record(r, is_doc_key, is_actor):
        return Broken()
    return TrashedPin.from_record(r)


def fits_record(
    r: object, is_doc_key: Callable[[str], object], is_actor: Callable[[object], bool]
) -> TypeGuard[dict[str, object]]:
    """Is r a pin record the store may trust? False if even one field it checks has the wrong shape.

    is_doc_key(s) is truthy when s is a document key (the stored `doc`; a document no longer configured is still a
    valid key, so its pins are not broken); is_actor(v) tells whether v is a recorded actor ({login, name, pic?}
    strings - author and every *_by). A view-only PDF's pin (is_region_pin) is placed by pdf (absolute path), page and
    frac instead of file/lo/hi; a figure pin's `el`, when present, has its element shape
    (limn.pins.element.is_element_record), and a suggested edit's `suggest` its {base, text} shape
    (limn.pins.suggestion.is_suggest_record). All strings, including unknown nested keys and values, must encode
    as UTF-8, and no value may lie more than MAX_NESTING levels down, so the accepted row can be served and rewritten.
    Never raises and never changes r."""
    if not _servable(r) or not _is_stored(r) or not is_int(r.get("id")):
        return False
    doc, thread = r.get("doc"), r.get("thread")
    if doc is not None and not (isinstance(doc, str) and is_doc_key(doc)):
        return False
    if not _is_placed(r) or ("page" in r and not is_int(r["page"])) or ("anchor" in r and not is_object(r["anchor"])):
        return False
    if not all(fits(r[key]) for key, fits in _OPTIONAL.items() if r.get(key) is not None):
        return False
    if thread is not None and not (is_list(thread) and all(_is_entry(entry, is_actor) for entry in thread)):
        return False
    for k, v in r.items():
        if v is None or k == "synced_at":
            continue
        if (k == "at" or k.endswith("_at")) and not isinstance(v, str):
            return False
        if (k == "author" or k.endswith("_by")) and not is_actor(v):
            return False
    return True


def _is_stored(r: object) -> TypeGuard[dict[str, object]]:
    """A JSON object as json.loads gives it."""
    return isinstance(r, dict)


def _is_placed(r: Record) -> bool:
    """Whether the fields that say where a pin is are whole: of a region pin an absolute pdf, a page from 1, a frac and no
    lines; of any other an absolute file and lines 1 <= lo <= hi. A relative path would point at a different file
    depending on the server's cwd."""
    lo, hi = r.get("lo"), r.get("hi")
    if is_region_pin(r):
        pdf, page = r.get("pdf"), r.get("page")
        placed = isinstance(pdf, str) and isabs(pdf) and is_int(page) and page >= 1
        return placed and lo is None and hi is None and r.get("frac") is not None
    file = r.get("file")
    return isinstance(file, str) and isabs(file) and is_int(lo) and is_int(hi) and 1 <= lo <= hi


def _servable(value: object) -> bool:
    """Whether a JSON-decoded value can go into an answer and back into the file: every string in it, unknown object
    keys included, encodes as UTF-8 (a lone surrogate is refused rather than repaired), and no value or key in it lies
    more than MAX_NESTING levels below it.

    Walks it level by level, without recursion - the depth is what it checks - and changes nothing."""
    level = [value]
    for _ in range(MAX_NESTING + 1):
        inner: list[object] = []
        for item in level:
            if isinstance(item, str):
                try:
                    item.encode("utf-8")
                except UnicodeEncodeError:
                    return False
            elif is_object(item):
                inner.extend(item)
                inner.extend(item.values())
            elif is_list(item):
                inner.extend(item)
        if not inner:
            return True
        level = inner
    return False


def _is_entry(entry: object, is_actor: Callable[[object], bool]) -> bool:
    """One entry of a thread, {id, by, at, text, ev?, ref?, mentions?}. The viewer renders by.name/text as-is, so it needs
    an integer id, text and at strings and a recorded actor (is_actor); ev, when present, is a THREAD_EVENTS mark."""
    if not is_object(entry):
        return False
    ev, ref, mentions = entry.get("ev"), entry.get("ref"), entry.get("mentions")
    return (
        is_int(entry.get("id"))
        and isinstance(entry.get("text"), str)
        and isinstance(entry.get("at"), str)
        and is_actor(entry.get("by"))
        and (ev is None or is_thread_ev(ev))
        and (ref is None or isinstance(ref, str))
        and (mentions is None or is_texts(mentions))
    )
