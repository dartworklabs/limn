"""The colour that stands for a paragraph's number in the marked copy of a Word document (limn.platform.docx_marking).

Colours the author chose stay on what has no run of its own, such as a list's numbers or a chart. So a colour carries
a check besides the number, and the usual colours - greys, web colours, the palettes of Word - fail it.
"""

NO_PARAGRAPH = 0xFFFFFE  # the colour of page headers and footers, which is no paragraph's


def colour_of(number: int) -> int:
    """The colour of the text of paragraph `number`, up to PARAGRAPH_LIMIT: the number, and six bits that check it."""
    return number << 6 | (number * 13 + (number >> 6) * 16 + 7) & 63


def number_of(colour: int) -> int | None:
    """The number of the paragraph that has this colour, or None for a colour that is no paragraph's."""
    number = colour >> 6
    return number if number and colour_of(number) == colour else None
