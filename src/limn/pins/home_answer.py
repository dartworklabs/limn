"""What a home's list of papers shows of one paper's pins (docs/handbook/home.md, §논문 목록)."""

from collections import Counter
from collections.abc import Sequence

from limn.pins.model import Pin, is_object


def pin_tally(pins: Sequence[Pin]) -> dict[str, object]:
    """How many pins there are, how many are open, and for each login how many of the pins that person made wait for
    their word (`review`)."""
    waiting: Counter[str] = Counter()
    for pin in pins:
        author = pin.record.get("author")
        if pin.state == "review" and is_object(author) and author.get("login"):
            waiting[str(author["login"])] += 1
    return {"pins": len(pins), "open": sum(pin.state == "open" for pin in pins), "review": dict(waiting)}
