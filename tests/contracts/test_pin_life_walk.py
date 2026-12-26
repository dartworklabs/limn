"""The life of pins walked at random over HTTP, beside what docs/handbook/api.md promises.

People and agents make, answer, edit, claim, close, confirm, reopen, delete and restore the same few pins in an order
nobody chose, while the manuscript loses and regains its lines. A plain model written from the document says what each
request must be answered. A walk that breaks a promise is shortened before it is shown, so that the failure reads as
the few requests that bring it about.
"""

import json
import random
import re
import unittest
from dataclasses import dataclass, field
from pathlib import Path

from helpers import TEX, ps
from helpers_access import ALICE, BOB, CAROL, AccessBase, token_create

API = Path(__file__).resolve().parents[2] / "docs" / "handbook" / "api.md"
SEEDS = (1, 7, 8, 15, 27, 38, 41)
STEPS = 60
# Fields that a read computes and a write's answer leaves out (api.md §읽을 때 계산하는 상태 and the pin's schema).
COMPUTED = frozenset({"rel_path", "est", "rel", "addressed", "fyi", "superseded_by", "state", "suggest_state"})
OPERATIONS = (
    *("add", "reply", "close", "write") * 3,
    *("again", "edit", "append", "confirm", "reopen", "claim", "restore") * 2,
    *("drop", "unclaim", "purge", "stale", "malformed"),
)
HANDS = ("owner", "owner", "editor", "editor", "token", "token", "local", "viewer")
AGENTS = frozenset({"token", "local"})
# The manuscript as the walk leaves it: whole, moved down by two lines, and cut above the lines the pins are made on.
MANUSCRIPTS = (TEX, "% one\n% two\n" + TEX, "".join(TEX.splitlines(keepends=True)[:3]))
# What the walks of SEEDS must come across together: a walk that meets none of it would prove nothing.
SITUATIONS = frozenset(
    {
        "an agent closes an open pin",
        "a person closes an open pin",
        "a person's reply reopens a closed pin",
        "an agent's reply leaves a closed pin closed",
        "a pin awaiting review is confirmed",
        "a pin is claimed that another holds",
        "a closed pin comes back from the Trash",
        "a key is sent again after its lines are gone",
        "a key is sent again after its pin went to the Trash",
        "a pin is made on lines that are gone",
        "a number was deleted for good before a new pin",
    }
)
MALFORMED = (
    ("reply", {"text": ""}),
    ("close", {"changes": [{"file": "../outside.tex", "lo": 1, "hi": 1}]}),
    ("close", {"reply": 3}),
    ("edit", {"note": "no revision"}),
    ("claim", {"ttl_min": 0}),
)


@dataclass(frozen=True)
class Step:
    """One move of a walk: what is done, by whom, on which of the pins known then (a share of them) and with which
    variation. It names no pin number, so a walk with steps taken out is still a walk."""

    operation: str
    who: str
    pin: float
    draw: float


@dataclass
class Known:
    """What the model holds of one pin: its state (open, review, done or trash), the state it had before the Trash,
    who claims it, and how many entries its thread has."""

    state: str = "open"
    before: str = "open"
    claimed: str | None = None
    entries: int = 0


@dataclass
class Told:
    """A walk under way: the pins by number, the highest number given, the body each key was first sent with and its
    pin, the requests sent so far as lines to read, and which of SITUATIONS came about."""

    pins: dict[int, Known] = field(default_factory=dict)
    highest: int = 0
    keys: dict[str, tuple[int, dict[str, object]]] = field(default_factory=dict)
    lines: list[str] = field(default_factory=list)
    met: set[str] = field(default_factory=set)


class Broken(Exception):
    """A promise of the document that an answer did not keep; `rule` names it, whatever the pins and texts were."""

    def __init__(self, rule: str, seen: object):
        """Keep the rule's name for the shortener and what was seen for the reader."""
        super().__init__("%s: %s" % (rule, seen))
        self.rule = rule


def steps_of(seed: int) -> list[Step]:
    """The walk of a seed: always the same steps, the first three making pins with a key."""
    draw = random.Random(seed)
    first = [Step("add", "owner", 0.0, 0.0)] * 3
    return first + [
        Step(draw.choice(OPERATIONS), draw.choice(HANDS), draw.random(), draw.random()) for _ in range(STEPS)
    ]


def listed_reasons() -> frozenset[str]:
    """Every reason code of the table in api.md §오류 응답."""
    table = API.read_text(encoding="utf-8").split("| 묶음 | 상태 | 코드 |", 1)[1].split("\n\n", 1)[0]
    return frozenset(re.findall(r"`([a-z][a-z0-9_]*)`", table))


class PinLifeWalk(AccessBase):
    """Random walks through the real handler, each on a fresh server and a fresh manuscript."""

    reasons = listed_reasons()

    def start_again(self) -> None:
        """A server without pins whose people are an owner, an editor and a viewer, and an agent's token."""
        self.tearDown()
        self.setUp()
        rows = [("alice@example.com", "owner"), ("bob@example.com", "editor"), ("carol@example.com", "viewer")]
        self.set_people([{"login": login, "name": login.split("@")[0], "role": role} for login, role in rows])
        self.token = token_create(ps.APP.C.state)[1]

    def ask(self, told: Told, who: str, method: str, path: str, body: object = None) -> tuple[int, dict]:
        """One request by one of HANDS, kept as a line; it must not fail, and a refusal must say a listed reason."""
        headers = {"owner": ALICE, "editor": BOB, "viewer": CAROL}.get(who)
        code, answer = self.call(method, path, body, headers, token=self.token if who == "token" else None)
        if method == "POST":
            reason = answer.get("reason", "") if isinstance(answer, dict) else ""
            told.lines.append("%s %s %s -> %d %s" % (who, path, json.dumps(body, ensure_ascii=False), code, reason))
        if code >= 500:
            raise Broken("no request ends in an error of the server", (code, answer))
        if code >= 400 and answer.get("reason") not in self.reasons:
            raise Broken("a refusal says a reason that the document lists", answer)
        return code, answer

    def files(self) -> dict[str, bytes]:
        """The bytes of the files a pin write touches."""
        c = ps.APP.C
        paths = (c.pins_jsonl, c.pins_md, c.seq, c.dropped, c.events_file)
        return {p.name: p.read_bytes() for p in paths if p.exists()}

    def expect(self, told: Told, step: Step, path: str, body: object, code: int, reason: str = "") -> dict:
        """POST by the step's hand; the answer must have this status and reason, and a refusal must write nothing."""
        before = self.files()
        got, answer = self.ask(told, step.who, "POST", path, body)
        if (got, answer.get("reason", "")) != (code, reason):
            raise Broken("a request is answered as the document says", "expected %d %s" % (code, reason))
        if code >= 400 and self.files() != before:
            raise Broken("a refusal writes nothing", path)
        return answer

    def cut(self) -> bool:
        """Whether the manuscript ends above the lines that the pins are made on."""
        return len(self.main.read_text(encoding="utf-8").splitlines()) < 5

    def add(self, told: Told, step: Step) -> None:
        """A new pin on lines 4-5, half the time with a key: a new number, higher than any before."""
        body: dict[str, object] = {"file": str(self.main), "lo": 4, "hi": 5, "page": 1, "note": "n"}
        if step.draw < 0.5:
            body["idem"] = "walk-key-%016d" % len(told.lines)
        if step.who == "viewer":
            self.expect(told, step, "/api/pin", body, 403, "viewer_only")
            return
        if self.cut():
            told.met.add("a pin is made on lines that are gone")
            self.expect(told, step, "/api/pin", body, 400, "range_outside_file")
            return
        number = self.expect(told, step, "/api/pin", body, 200)["id"]
        if number <= told.highest:
            raise Broken("a number is given once", number)
        if any(earlier not in told.pins for earlier in range(1, number)):
            told.met.add("a number was deleted for good before a new pin")
        told.highest = number
        told.pins[number] = Known()
        if "idem" in body:
            told.keys[str(body["idem"])] = (number, body)

    def again(self, told: Told, step: Step) -> None:
        """A key sent again, whatever became of its pin and its lines: the same pin, and nothing written."""
        held = [(number, body) for number, body in told.keys.values() if number in told.pins]
        if not held or step.who == "viewer":
            return
        number, body = held[int(step.pin * len(held))]
        if self.cut():
            told.met.add("a key is sent again after its lines are gone")
        if told.pins[number].state == "trash":
            told.met.add("a key is sent again after its pin went to the Trash")
        before = self.files()
        if self.expect(told, step, "/api/pin", body, 200) != {"id": number, "replay": True}:
            raise Broken("a repeated key is answered with its pin", number)
        if self.files() != before:
            raise Broken("a repeated key writes nothing", number)

    def write(self, told: Told, step: Step) -> None:
        """The author saves another version of the manuscript."""
        which = int(step.draw * len(MANUSCRIPTS))
        self.main.write_text(MANUSCRIPTS[which], encoding="utf-8")
        told.lines.append("the manuscript is now %s" % ("whole", "two lines longer", "cut to three lines")[which])

    def move(self, told: Told, step: Step) -> None:
        """Every other step: a request on a pin that is there, in the Trash or was never made."""
        numbers = sorted(told.pins)
        number = numbers[int(step.pin * len(numbers))] if numbers and step.pin < 0.95 else told.highest + 5
        known = told.pins.get(number)
        path = "/api/pins/%d/" % number
        if step.who == "viewer":
            self.expect(told, step, path + "reply", {"text": "t"}, 403, "viewer_only")
        elif step.operation == "purge":
            self.purge(told, step, number, known)
        elif step.operation == "confirm" and step.who in AGENTS:
            self.expect(told, step, path + "confirm", {}, 403, "confirm_by_human")
        elif step.operation == "restore":
            if known is None or known.state != "trash":
                self.expect(told, step, path + "restore", None, 404, "not_in_trash")
            else:
                self.expect(told, step, path + "restore", None, 200)
                known.state = known.before
                if known.state != "open":
                    told.met.add("a closed pin comes back from the Trash")
        elif known is None or known.state == "trash":
            self.expect(told, step, path + "edit", {"note": "x", "base_rev": 1}, 404, "pin_not_found")
        elif step.operation == "malformed":
            operation, body = MALFORMED[int(step.draw * len(MALFORMED))]
            before = self.files()
            code, answer = self.ask(told, step.who, "POST", path + operation, body)
            if code != 400 or self.files() != before:
                raise Broken("a malformed request is a 400 and writes nothing", answer)
        else:
            self.act(told, step, number, known)

    def purge(self, told: Told, step: Step, number: int, known: Known | None) -> None:
        """Only the owner deletes for good, and only from the Trash."""
        path = "/api/pins/%d/purge" % number
        if step.who != "owner":
            self.expect(told, step, path, None, 403, "owner_only")
        elif known is None or known.state != "trash":
            self.expect(told, step, path, None, 404, "not_in_trash")
        else:
            self.expect(told, step, path, None, 200)
            del told.pins[number]

    def act(self, told: Told, step: Step, number: int, known: Known) -> None:
        """A well-formed request on a live pin, and what it makes of the pin."""
        path, agent, was_open = "/api/pins/%d/" % number, step.who in AGENTS, known.state == "open"
        holder = "agent:token" if step.who == "token" else step.who
        answer: dict = {}
        match step.operation:
            case "stale":
                self.expect(told, step, path + "edit", {"note": "x", "base_rev": 10**6}, 409, "conflict")
            case "edit":
                self.edit(told, step, number)
            case "append":
                answer = self.expect(told, step, path + "edit", {"note_append": "more"}, 200)
            case "reply":
                answer = self.expect(told, step, path + "reply", {"text": "words"}, 200)
                known.entries += 1
                if not was_open:
                    told.met.add(
                        "an agent's reply leaves a closed pin closed"
                        if agent
                        else "a person's reply reopens a closed pin"
                    )
                known.state = "open" if not agent else known.state
            case "close":
                answer = self.expect(told, step, path + "close", {"reply": "done"}, 200)
                if was_open:
                    told.met.add("%s closes an open pin" % ("an agent" if agent else "a person"))
                    known.state, known.claimed = ("review" if agent else "done"), None
                    known.entries += 1
            case "confirm" if was_open:
                self.expect(told, step, path + "confirm", {}, 409, "open")
            case "confirm":
                self.expect(told, step, path + "confirm", {}, 200)
                if known.state == "review":
                    told.met.add("a pin awaiting review is confirmed")
                    known.entries += 1
                known.state = "done"
            case "reopen":
                answer = self.expect(told, step, path + "reopen", {}, 200)
                known.entries += not was_open
                known.state = "open"
            case "claim" if not was_open:
                self.expect(told, step, path + "claim", {}, 409, "done")
            case "claim" if known.claimed not in (None, holder):
                told.met.add("a pin is claimed that another holds")
                self.expect(told, step, path + "claim", {}, 409, "claimed")
            case "claim":
                answer = self.expect(told, step, path + "claim", {"eta_min": 10}, 200)
                known.claimed = holder
            case "unclaim":
                answer = self.expect(told, step, path + "unclaim", None, 200)
                known.claimed = None
            case "drop":
                self.expect(told, step, path + "drop", None, 200)
                known.before, known.state, known.claimed = known.state, "trash", None
        if "pin" in answer:
            self.same_pin(told, number, answer["pin"])

    def edit(self, told: Told, step: Step, number: int) -> None:
        """An edit at the revision just read is taken."""
        path, note = "/api/pins/%d/edit" % number, "note %d" % len(told.lines)
        read = self.ask(told, "owner", "GET", "/api/pins/%d" % number)[1]["pin"]
        answer = self.expect(told, step, path, {"note": note, "base_rev": read["rev"]}, 200)
        if answer["pin"]["note"] != note:
            raise Broken("an edit at the current revision is taken", answer)
        self.same_pin(told, number, answer["pin"])

    def same_pin(self, told: Told, number: int, answered: dict) -> None:
        """The pin that a write answers is the pin that a read shows after it, but for the computed fields."""
        shown = self.ask(told, "owner", "GET", "/api/pins/%d" % number)[1]["pin"]
        names = (answered.keys() | shown.keys()) - COMPUTED
        other = {n: (answered.get(n), shown.get(n)) for n in names if answered.get(n) != shown.get(n)}
        if other:
            raise Broken("a read shows what the write answered", other)

    def compare(self, told: Told) -> None:
        """The list, the Trash and the agent's table tell the states that the model holds."""
        states = {number: known.state for number, known in told.pins.items()}
        rows = self.ask(told, "owner", "GET", "/api/pins?all=1")[1]
        listed = {row["id"]: row["state"] for row in rows}
        listed |= {row["id"]: "trash" for row in self.ask(told, "owner", "GET", "/api/pins/dropped")[1]["dropped"]}
        if listed != states:
            raise Broken("the lists tell the state of every pin", "listed %s, expected %s" % (listed, states))
        entries = {row["id"]: len(row.get("thread", [])) for row in rows}
        if entries != {n: known.entries for n, known in told.pins.items() if known.state != "trash"}:
            raise Broken("the thread keeps every reply and change of state", entries)
        head, _, review = self.call("GET", "/pins.md", token=self.token)[1].partition("\n## 검토 대기")
        for part, state in ((head, "open"), (review, "review")):
            told_rows = {int(n) for n in re.findall(r"^\| (\d+)(?: ·[^|]*)? \|", part, re.M)}
            if told_rows != {number for number, now in states.items() if now == state}:
                raise Broken("pins.md lists the pins that are %s" % state, sorted(told_rows))

    def walk(self, steps: list[Step]) -> tuple[Told, Broken | None]:
        """Walk these steps on a fresh server until a promise is broken; what was told, and the broken promise.

        The upkeep passes before each step, as it does on a server within seconds: a request before it would also store
        where the lines moved to, refused or not (domain.md)."""
        self.start_again()
        told = Told()
        try:
            for step in steps:
                ps.APP.assembly.pins.startup.maintain()
                {"add": self.add, "again": self.again, "write": self.write}.get(step.operation, self.move)(told, step)
                self.compare(told)
        except Broken as broken:
            return told, broken
        return told, None

    def shortest(self, steps: list[Step], told: Told, broken: Broken) -> str:
        """Take out steps, first many at once and then one by one, as long as the same promise is still broken, and
        say what is left."""
        size = len(steps) // 2
        while size:
            at = 0
            while at < len(steps):
                fewer = steps[:at] + steps[at + size :]
                again, still = self.walk(fewer)
                if still is not None and still.rule == broken.rule:
                    steps, told, broken = fewer, again, still
                else:
                    at += size
            size //= 2
        return "%s\nafter:\n  %s" % (broken, "\n  ".join(told.lines))

    def test_pins_live_as_the_document_says_whatever_the_order_of_the_requests(self):
        """Every answer has the status and reason of api.md, a refusal and a repeated key write nothing, a read shows
        what the write answered, no number comes twice, and the lists and pins.md tell the same states."""
        met: set[str] = set()
        for seed in SEEDS:
            steps = steps_of(seed)
            told, broken = self.walk(steps)
            met |= told.met
            if broken is not None:
                self.fail("walk %d: %s" % (seed, self.shortest(steps, told, broken)))
        self.assertEqual(SITUATIONS - met, set(), "the walks no longer come across all that they are there for")


if __name__ == "__main__":
    unittest.main()
