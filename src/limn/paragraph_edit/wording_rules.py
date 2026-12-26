"""How little of a paragraph has to change."""

from limn.paragraph_edit.edit_values import Offset, Splice, Wording


def differing_middle(was: Wording, text: Wording) -> Splice:
    """The one stretch of `was` to replace so that it reads `text`: what both share at the front and at the back stays,
    and with it the look of those characters."""
    shorter = min(len(was), len(text))
    front = 0
    while front < shorter and was[front] == text[front]:
        front += 1
    back = 0
    while back < shorter - front and was[-1 - back] == text[-1 - back]:
        back += 1
    return Splice(Offset(front), Offset(len(was) - back), Wording(text[front : len(text) - back]))
