"""The words a person or an agent gives for a paragraph -> the text of one paragraph."""

from limn.paragraph_edit.edit_values import Wording
from limn.platform.paragraph_parts import flat


class NotOneParagraph(ValueError):
    """The words given cannot be the text of one paragraph. The message says why."""


def wording(text: str) -> Wording:
    """The text of one paragraph. Raises NotOneParagraph for a line break, a tab or a character no document holds."""
    if flat(text) != text:
        raise NotOneParagraph("the text holds a line break or a tab: insert one paragraph for each line")
    if any(ord(sign) < 32 or 0xD800 <= ord(sign) < 0xE000 or ord(sign) in (0xFFFE, 0xFFFF) for sign in text):
        raise NotOneParagraph("the text holds a character that no document can hold")
    return Wording(text)
