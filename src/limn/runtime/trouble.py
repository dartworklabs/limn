"""What is wrong with a state folder, as `limn doctor` and `limn status` tell a person."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Trouble:
    """One thing that is wrong: `what` it is and means, one sentence or two that are true whenever it is said, and what
    to `do` about it."""

    what: str
    do: str
