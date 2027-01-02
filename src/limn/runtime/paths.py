"""Fixed state-file locations shared by run configuration and persistence owners."""

from dataclasses import dataclass
from pathlib import Path

PEOPLE_FILE = "people.json"
ACCESS_FILE = "access.json"
EVENTS_FILE = "events.jsonl"
AUDIT_FILE = "audit.jsonl"
READERS_FILE = "readers.json"  # who may see which paper of a home (limn.security.readers_parse)
# The state folder's lock: the one `limn serve` that writes the folder holds it while it runs (empty, 0600).
SERVE_LOCK_FILE = ".serve.lock"
# The translation pairs' link switches (limn-pairs/1), written only by the pin store under the pin lock.
PAIRS_FILE = "pairs.json"


@dataclass(frozen=True)
class PinFiles:
    """Where the pin store keeps its files: fixed names under one state directory."""

    state: Path

    @property
    def pins_jsonl(self) -> Path:
        """The live pins."""
        return self.state / "pins.jsonl"

    @property
    def pins_md(self) -> Path:
        """The agents' work list, rendered from the live pins."""
        return self.state / "pins.md"

    @property
    def dropped(self) -> Path:
        """The Trash."""
        return self.state / "pins.dropped.jsonl"

    @property
    def dropped_due(self) -> Path:
        """When upkeep first found Trash entries past their days (epoch seconds as text); there while it holds some."""
        return self.state / "pins.dropped.due"

    @property
    def seq(self) -> Path:
        """The last pin id handed out."""
        return self.state / "pins.seq"

    @property
    def pairs_json(self) -> Path:
        """The translation pairs' link switches, written before pins.md under the same lock."""
        return self.state / PAIRS_FILE
