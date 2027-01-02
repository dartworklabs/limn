"""What a pin service needs from the instance (PinContext), and the typed actor of a request.

The pin assembly (PinCommands.pin_context()) makes a PinContext per call. Every collaborator is a value or a callable
looked up at that moment - the pin store with the process's lock, the clock, the notice and audit sinks, the @-tag
lookups, where a pin's file is under the manuscript root, and the settings values - so the services never read the
run settings and a frozen clock or a patched setting in a test reaches them.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal, NamedTuple, Protocol, TypeAlias

from limn.pins.location.copies_store import SyncedCopies
from limn.pins.location.lookup import PinLocation
from limn.pins.mentions import NoteTags
from limn.pins.model import Actor, Agent, EventType, Person, Pin, PinNotFound, Record, ThreadEntry
from limn.pins.needs import BuildAnswers, VerdictKeys
from limn.pins.store import PinStore, pin_index
from limn.security.access import AuthorityScope, Role, is_agent_actor
from limn.security.audit import AuditAction

Json: TypeAlias = dict[str, object]  # what audit.jsonl records, and a person known for an @-tag
Identity: TypeAlias = Mapping[str, str]  # who a request is, as limn.security.access gives it: {login, name, pic?}
Row: TypeAlias = dict[str, object]  # one stored pin record as JSON gives it (limn.pins.store.Row)
Event: TypeAlias = dict[str, object]  # one events.jsonl record before emit fills in seq/at/ts
LocalPublication: TypeAlias = Literal["current", "pending", "unknown"]


class MakeEvent(Protocol):
    """One notice about a pin by actor for the logins in to, or None when nobody is left to tell. msg is the entry of the
    pin's thread it is about, when there is one; text replaces what the notice quotes of it."""

    def __call__(
        self,
        typ: EventType,
        pin: Pin,
        actor: Identity,
        to: Iterable[str | None],
        msg: ThreadEntry | None = None,
        text: str | None = None,
    ) -> Event | None:
        """Build the notice; recording it is emit_events' job."""
        ...


class NoteTagger(Protocol):
    """The saved note's @-tags and whom this save notifies from people and recent notices."""

    def __call__(
        self,
        note: str,
        old_note: str,
        pins: Sequence[Pin],
        hints: Sequence[str] | None,
        actor: Identity,
        pid: int,
    ) -> NoteTags:
        """Resolve note against the people on pins; old_note is the note before this save ('' for a new pin)."""
        ...


@dataclass(frozen=True)
class PinContext:
    """What a pin service needs from the instance, made per call by its owning assembly.

    store is the pin store with the process-wide re-entrant lock: every service writes the pin files only through
    store.transact() or while holding store.lock. The clock is three readings of the same wall clock: now (the local
    'YYYY-MM-DD HH:MM:SS' every *_at string records), epoch (seconds: claim deadlines, Trash expiry, the audit line)
    and hm ('HH:MM', stamped on an appended note). Notices are built by make_event and recorded by emit_events, only
    after the pin write committed; audit appends one audit.jsonl line (action, by, details) and flocks and fsyncs, so
    it is called outside the lock.
    builds is the build owner's query bundle of this run: required, because whoever assembles the context injects the
    one the composition root wired and no pin module makes its own. watches_files and refresh_files answer for a pin
    record's document: whether its files are watched, and the effect that pulls and imports them before a close
    awaiting review is written - called outside the lock. verdict_keys answers the verdict words a document declares
    now - called outside the lock, just before a new verdict pin's transaction, which checks the pin against them.
    has_pages answers whether a pin record's document has pages: every write of a pin passes it to
    limn.pins.pages.keep_pages, so a line pin of a document without pages loses the page fields it still carries.
    counted holds the file versions whose line numbers this run answered: a save that names the version its lines were
    counted in is followed from there (limn.pins.editing.service).
    """

    store: PinStore
    now: Callable[[], str]
    epoch: Callable[[], float]
    hm: Callable[[], str]
    make_event: MakeEvent
    emit_events: Callable[[list[Event | None]], None]
    who: Callable[[Identity], Json]  # an actor as notices and audit.jsonl record it
    audit: Callable[[AuditAction, Json, Json], object]
    known_people: Callable[[Sequence[Pin]], Mapping[str, Record]]  # @-tag candidates: people.json plus those on pins
    note_tags: NoteTagger
    role_of: Callable[[str], Role]  # a login's people.json role
    # A known person's display name, else the login: known from people.json and the people on the given pins. A
    # transaction passes its own pins, so a name it writes into a thread never comes from another reader's pins.
    person_name: Callable[[str, Sequence[Pin]], str]
    locate: Callable[[Record], PinLocation | None]  # where a record's file is under the manuscript root now
    stamp: Callable[[Row], PinLocation | None]  # records that location in a pin's record (file, file_rel)
    thread_max: int  # cap on one pin's replies
    trash_days: int  # how long a dropped pin stays restorable
    builds: BuildAnswers
    # Whether the document a pin record belongs to has its files watched (a figure document, a view-only PDF), and the
    # effect that brings those files up to date - one fast-forward pull and the import it lets in - before a close
    # awaiting review is written (lifecycle.rules.refreshes_before_close). Only a figure reports local publication.
    # By default nothing is watched.
    watches_files: Callable[[Record], bool] = lambda record: False
    refresh_files: Callable[[Record], LocalPublication | None] = lambda record: None
    # The verdict keys a document declares now (limn.pins.needs.VerdictKeys), read just before a new pin's transaction
    # takes the pin lock. By default no document declares any, so every verdict pin is refused.
    verdict_keys: VerdictKeys = lambda doc: ()
    # Whether the document a pin record belongs to has pages (not one the browser draws from its source, ADR-0025 D2).
    # By default every document has.
    has_pages: Callable[[Record], bool] = lambda record: True
    # The run's copies of the versions it answered line numbers from (RuntimeResources.counted_copies). By default an
    # empty one of this context's own: no earlier version is known.
    counted: SyncedCopies = field(default_factory=lambda: SyncedCopies(versions=SyncedCopies.COUNTED_VERSIONS))
    # The versions the run's pins were last matched on (RuntimeResources.pin_copies): a save that gives a pin its lines
    # keeps the version it counted them in, for the next re-sync to follow them from. By default one of its own.
    synced: SyncedCopies = field(default_factory=SyncedCopies)

    @property
    def authority_scope(self) -> AuthorityScope:
        """Bind mutations to this run's lock and current resolved state directory."""
        return AuthorityScope(self.store.lock, str(self.store.files.state.resolve()))


def is_agent(actor: Identity | None) -> bool:
    """An agent actor: a headerless loopback request (LOCAL_ACTOR, login "local") or an API-token principal (login
    "agent:<name>"). Picks defaults (a close goes to review, never recorded in people.json) and refuses confirm; the
    role check in the handler (check_role) additionally covers people whose people.json role is agent. The rule is
    limn.security.access.is_agent_actor, which the principal's own questions (Principal.is_human) use too."""
    return is_agent_actor(actor)


def who(actor: Identity) -> Json:
    """An actor as notices (events.jsonl `by`) and audit.jsonl record it: its login (default "local", the headerless
    loopback agent) and its name (default "") - never its picture or role. Always a new dict."""
    return {"login": actor.get("login", "local"), "name": actor.get("name", "")}


def typed_actor(actor: Identity) -> Actor:
    """The typed actor of a request's identity: an Agent when is_agent() says so, otherwise a Person (with its picture
    only when it has one)."""
    login, name = actor.get("login", "local"), actor.get("name", "")
    if is_agent(actor):
        return Agent(login, name)
    return Person(login, name, actor.get("pic") or None)


class LoadedPin(NamedTuple):
    """Pin pid as a transact() step loaded it: its position in the step's pins, where the step puts the pin's next
    state when it writes (the next state's record keeps the stored field order), and the pin the rules decide on."""

    pos: int
    pin: Pin


def load_pin(pins: Sequence[Pin], pid: int) -> LoadedPin | PinNotFound:
    """The first of the pins a transact() step was given whose id is pid, with its position, or PinNotFound when none
    has that id - the named miss every pin action answers (ok:false, or its own refusal) and writes nothing for."""
    i = pin_index(pins, pid)
    if i is None:
        return PinNotFound(pid)
    return LoadedPin(i, pins[i])
