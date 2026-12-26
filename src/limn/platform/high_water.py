"""The highest number a process has seen given out."""


class HighWater:
    """The highest number this process has seen given out, for a caller that must never give one out twice although the
    file that records it can be put back to an older one meanwhile. In memory only; callers hold a lock of their own."""

    def __init__(self) -> None:
        """No number yet."""
        self.top: int = 0

    def raise_to(self, number: int) -> None:
        """Remember number when it is higher than every one before."""
        self.top = max(self.top, number)
