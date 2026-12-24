"""The fields that are open at a place in a HWP document (limn.platform.hwpx_text, limn.paragraph_edit.hwp_edit_parse).

A field - a link, a form field, a cross-reference - begins and ends between characters, and can run over many
paragraphs. Two of them can overlap, so an end is matched with its beginning by a name both carry.
"""

from dataclasses import dataclass, field
from typing import Generic, TypeVar

Name = TypeVar("Name")


@dataclass
class OpenFields(Generic[Name]):
    """The fields that have begun and not ended, in the order they began."""

    _open: list[tuple[Name, bool]] = field(default_factory=list)

    def begin(self, name: Name, computed: bool) -> None:
        """Note the beginning of a field. computed says that its text is not the author's to change."""
        self._open.append((name, computed))

    def end(self, name: Name) -> None:
        """Note the end of the last field of this name, or of the last one when none has it."""
        for index in range(len(self._open) - 1, -1, -1):
            if self._open[index][0] == name:
                del self._open[index]
                return
        if self._open:
            self._open.pop()

    @property
    def computed(self) -> bool:
        """Whether text here is not the author's to change."""
        return any(computed for _, computed in self._open)
