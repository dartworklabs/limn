"""@-tags: resolving '@name' in a note, reply or reason to logins, and whom a pin addresses (docs/handbook/api.md
§@태그·사람·이벤트, §담당).

Post text keeps '@name' as-is; only the resolved login is recorded in `mentions`. The candidates come from
limn.security.people_store.known_people(). A note save notifies the people it newly tags, at most once per NOTE_MENTION_COOLDOWN_S per
(editor, person, pin) - note_mention_targets() decides that from the recent events.jsonl records the caller reads.

Pure: no files, no clock, no HTTP, no server. Every fact (the people, the records, the time) comes in as an argument.
"""

import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import NamedTuple, TypeAlias

from limn.pins.editing.values import ASSIGNEE_AGENT
from limn.pins.model import Pin, ThreadEntry, is_object, is_texts
from limn.pins.thread import round_marks
from limn.platform.values import is_num

# A person of the @-tag candidates or an events.jsonl record as read from JSON.
Row: TypeAlias = Mapping[str, object]

TAG_WORD_MAX = 100  # the characters read of a tag that names nobody
NOTE_MENTION_COOLDOWN_S = 600  # a note save re-tagging the same person on the same pin notifies them at most this often per editor (issue #10 L3)


def thread_round(thread: Sequence[ThreadEntry] | None) -> list[ThreadEntry]:
    """The entries of a pin's thread (PinCore.thread) in the currently open round - posts after the last close
    (ev=close). Everything, if never closed.
    For a reopened pin, starts from (and includes) the reopen reason (ev=reopen) - this is the part an agent
    needs to read when fixing it again. That only applies if the last reopen is after the last close -
    otherwise (still under review, not yet reopened), it's simply everything after the last close. Without
    this distinction, a reply posted during review (between close and reopen) leaked into the new round after
    reopening as a defect (e.g. that reply's @-tags incorrectly ended up in the new round's addressed_to)."""
    last_close, last_reopen = round_marks(thread)
    start = last_reopen if last_reopen > last_close else last_close + 1
    return list(thread or ())[start:]


def mention_tokens(people: Mapping[str, Row]) -> list[tuple[str, set[str]]]:
    """(text, {login...}) - longest first. Full name, login, the part of the login before @, and the first word of the name (multiple logins if they collide)."""
    toks: dict[str, set[str]] = {}
    for login, p in people.items():
        name = str(p.get("name") or "")
        for t in {name, login, login.split("@")[0], *(name.split()[:1] if len(name.split()) > 1 else ())}:
            if len(t) >= 2:
                toks.setdefault(t.lower(), set()).add(login)
    return sorted(toks.items(), key=lambda kv: -len(kv[0]))


def resolve_mentions(
    text: object, people: Mapping[str, Row], hints: Iterable[str] | None = None, exclude: str | None = None
) -> list[str]:
    """Resolves '@name' to a login (post text is left unchanged). Skipped if the character before '@' is
    alphanumeric (an email address); treated as a different word if an ASCII letter immediately follows a
    name ending in an ASCII letter (@Alicex). A Korean particle attached right after ('@서준님') is fine.
    When a token matches multiple people (same first word of the name), only those in the viewer-selected
    hints are included. Returned in first-seen order, no duplicates. `exclude` (usually the author's own
    login) is removed from the result - so self-@-tagging never turns into "a pin that called someone" /
    "I was called" (observed: a self-mention was picked up as addressed)."""
    return list(dict.fromkeys(mention_hits(text, people, hints, exclude)))


def mention_hits(
    text: object,
    people: Mapping[str, Row],
    hints: Iterable[str] | None = None,
    exclude: str | None = None,
    standing: Iterable[str] = (),
) -> list[str]:
    """Every resolved '@name' occurrence in text, in order and with repeats (resolve_mentions() is its de-duplicated
    form). Counting occurrences is what tells a note edit that *adds* another '@Bob' apart from one that only
    fixes a typo next to an existing '@Bob' (note_tags). The text is read with its letters composed (NFC), as the
    names of people come (limn.security.people_store.known_people): a tag may be written decomposed (macOS).
    standing is whom the text called before: a name that several people share is whom hints pick of them, and where they
    pick none, who of them is in standing."""
    return [lg for _, pick in _tags(text, people, hints, standing) for lg in pick if lg != exclude]


def _tags(
    text: object, people: Mapping[str, Row], hints: Iterable[str] | None, standing: Iterable[str]
) -> Iterator[tuple[str, list[str]]]:
    """Every '@name' of text in order: what it says, in lower case, and the logins it names by mention_hits' rules. It
    says the name that matched, or, where nobody has one (no logins), its first word without the punctuation after it."""
    text = unicodedata.normalize("NFC", str(text or ""))
    if "@" not in text:
        return
    toks, hint_set, called = mention_tokens(people), set(hints or ()), set(standing)
    # What one tag can need: the longest candidate and the character after it. Lower case never has fewer characters.
    reach = max((len(tok) for tok, _ in toks), default=0) + 1
    for i, ch in enumerate(text):
        if ch != "@" or (i > 0 and (text[i - 1].isalnum() or text[i - 1] in "._-")):
            continue
        # Cut first: a letter can lower-case to two, which would shift every index after it.
        rest = text[i + 1 : i + 1 + reach].lower()
        for tok, logins in toks:
            if not rest.startswith(tok):
                continue
            nxt = rest[len(tok) : len(tok) + 1]
            if tok[-1].isascii() and tok[-1].isalnum() and nxt.isascii() and (nxt.isalnum() or nxt == "_"):
                continue
            pick = logins if len(logins) == 1 else (logins & hint_set) or (logins & called)
            if pick:
                yield tok, sorted(pick)
                break
        else:
            yield _first_word(text[i + 1 : i + 1 + TAG_WORD_MAX].lower()), []


def _first_word(text: str) -> str:
    """The word that text begins with, without the punctuation after it; "" when it begins with none."""
    word = text.split(None, 1)[0] if text[:1].strip() else ""
    return word[: next((n for n in range(len(word), 0, -1) if word[n - 1].isalnum()), 0)]


def pin_mentions_all(pin: Pin) -> list[str]:
    """Every person called out on this pin (note + the entire thread), first-seen order."""
    return _with_entry_mentions(pin.core.mentions, pin.core.thread or ())


def round_mentions(pin: Pin) -> list[str]:
    """The note's @-tags plus @-tags in the current round's (thread_round) thread posts - shared material for addressed_to/fyi_mentions_to."""
    return _with_entry_mentions(pin.core.mentions, thread_round(pin.core.thread))


def _with_entry_mentions(note: Sequence[str] | None, entries: Sequence[ThreadEntry]) -> list[str]:
    """The stored note tags followed by each new thread tag in first-seen order.

    Keep even duplicate note tags from old records as stored; only thread tags already seen are skipped.
    """
    out = list(note or [])
    seen = set(out)
    for entry in entries:
        for lg in entry.mentions or []:
            if lg not in seen:
                out.append(lg)
                seen.add(lg)
    return out


def addressed_to(pin: Pin) -> list[str]:
    """Is this a pin that **asked** a person something - only meaningful for a question pin (kind_req=question). pins.md marks it
    '→ @name', and an agent skips it (unless the requesting user says otherwise). A fix pin's @-tags are just
    for reference, not something a person must answer to close it, so they don't go here - fyi_mentions_to()
    handles those instead (observed: a fix pin that FYI-tagged someone was picked up as '→ @name' and an agent
    skipped it forever). A closed-then-reopened pin doesn't count posts from the old round (thread_round)."""
    a = pin.core.assignee
    if a:  # a pin with an assignee: if it's a person, it was handed to them; if it's the agent, no one was called
        return [] if a == ASSIGNEE_AGENT else [a]
    if pin.core.kind_req != "question":
        return []
    return round_mentions(pin)


def fyi_mentions_to(pin: Pin) -> list[str]:
    """People called for reference on a fix pin (kind_req != question) - never skipped, only shown in pins.md as '참고 @name'.
    The opposite of addressed_to() (non-question pins). On a pin with an assignee, every @-tag other than the assignee is FYI."""
    assignee = pin.core.assignee
    if not assignee and pin.core.kind_req == "question":
        return []
    mentions = round_mentions(pin)
    if assignee and assignee != ASSIGNEE_AGENT:
        return [login for login in mentions if login != assignee]
    return mentions


def note_mention_targets(
    added: Sequence[str],
    recent: Iterable[Row],
    by: str | None,
    pin: object,
    now: float,
) -> list[str]:
    """Which of `added` (people a note save newly tags, in order) get a mention event - the cooldown of issue #10 L3.

    A person is left out when `by` already sent them a note mention about the same pin in the last
    NOTE_MENTION_COOLDOWN_S seconds before `now`: toggling '@Bob' off and on through note edits would otherwise notify Bob on every edit. The key is
    (actor login, target login, pin id). Only note mentions count - `mention` records without `msg`; replies and reopen
    reasons carry their thread message id and keep notifying every time, since they leave a visible entry. A suppressed
    mention is never written, so the cooldown runs from the last one sent. A record counts when its `ts` lies less than
    the cooldown from `now` on either side - events.jsonl rounds ts to milliseconds, so the last mention can read as a
    moment ahead of the next save, and after the clock steps back a far-future record must not silence anyone for
    longer than the cooldown. Records without a numeric ts are ignored. Pure: `recent` (events.jsonl records) and `now`
    (epoch seconds) come from the caller."""
    cooled: set[str] = set()
    for e in recent:
        if e.get("type") != "mention" or "msg" in e or e.get("pin") != pin:
            continue
        sender, to, ts = e.get("by"), e.get("to"), e.get("ts")
        if (sender.get("login") if is_object(sender) else None) != by:
            continue
        if is_texts(to) and is_num(ts) and abs(now - ts) < NOTE_MENTION_COOLDOWN_S:
            cooled.update(to)
    return [lg for lg in added if lg not in cooled]


class NoteTags(NamedTuple):
    """What a note save means for @-tags: the note's resolved tags (the pin's mentions) and whom to notify now."""

    mentions: tuple[str, ...]
    notify: list[str]


def tag_note(
    note: str,
    old_note: str,
    people: Mapping[str, Row],
    hints: Sequence[str] | None,
    me: str | None,
    standing: Sequence[str] = (),
) -> NoteTags:
    """The saved note's @-tags and the people this save newly tags, before the cooldown.

    mentions is the note's resolved tags in first-seen order. standing names whom the note called before this save
    (none for a new pin): such a tag stays as long as its words do, whoever edits the rest - also `me`, who was called
    by somebody else, and the one of two people of the same first name who was picked then, unless hints pick the other
    now. A tag of `me` that did not stand is left out. Someone standing whom people no longer has (taken off the list,
    with no act on a pin) has no name to look for: what _said_of_gone() finds in the old note goes on calling them, and
    nobody else who has that first name. notify is everyone in people whose '@name' occurs more often in the new note
    than in old_note (the note before this edit, whose shared names are read as they stood; empty for a new pin). A typo
    fix next to an existing '@Bob' tags nobody new, while an edit or note_append that writes '@Bob' again does, even
    though the note already tagged him. The caller narrows notify with note_mention_targets() - reading the recent events
    only when notify is not empty."""
    gone = [lg for lg in standing if lg not in people]
    theirs = _said_of_gone(old_note, people, standing, gone)

    def calls(text: str, picked: Iterable[str]) -> list[str]:
        """Whom each tag of a text calls, a shared name whom picked has of them."""
        return [lg for said, pick in _tags(text, people, picked, standing) for lg in (gone if said in theirs else pick)]

    called = calls(note or "", hints or ())
    counts, before = (
        Counter(lg for lg in logins if lg != me and lg in people)
        for logins in (called, calls(old_note or "", standing))
    )
    return NoteTags(
        tuple(dict.fromkeys(lg for lg in called if lg != me or me in standing)),
        [lg for lg in counts if counts[lg] > before[lg]],
    )


def _said_of_gone(note: str, people: Mapping[str, Row], standing: Sequence[str], gone: Sequence[str]) -> set[str]:
    """What the tags of a note say that called gone, the people of standing whom people no longer has; empty without any.

    Those are the tags that name nobody now, or say the login of one of gone or its part before the @. Only where there
    is no such tag is it one that names somebody else who does not stand: a first name that the one gone shared. Beside
    such a tag it is a call of the person it names (the writer's own name, which calls nobody while they write it)."""
    if not gone:
        return set()
    logins = {word.lower() for login in gone for word in (login, login.split("@")[0])}
    loose = [
        (said, pick) for said, pick in _tags(note or "", people, standing, ()) if said and not {*pick} & {*standing}
    ]
    return {said for said, pick in loose if not pick or said in logins} or {said for said, _ in loose}


def note_tags(
    note: str,
    old_note: str,
    pins: Sequence[Pin],
    hints: Sequence[str] | None,
    actor: Mapping[str, str],
    pin: object,
    known_people: Callable[[Sequence[Row]], Mapping[str, Row]],
    recent_events: Callable[[], Iterable[Row]],
    now: Callable[[], float],
) -> NoteTags:
    """Resolve a saved note beside the tags that stand on the pin and apply the pin-owned notification cooldown."""
    me = actor.get("login")
    standing = next((item.core.mentions for item in pins if item.core.id == pin), None) or ()
    tags = tag_note(note, old_note, known_people([item.record for item in pins]), hints, me, standing)
    if not tags.notify:
        return tags
    return tags._replace(notify=note_mention_targets(tags.notify, recent_events(), me, pin, now()))
