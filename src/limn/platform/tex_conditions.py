r"""Where the test of a condition ends that TeX reads behind an \if, by TeX's own grammar: \ifnum takes a number, a sign
and a number, \ifx two tokens. What the test holds is printed by neither branch, and the first of the two begins right
behind it (docs/adr/0107-lines-by-reading-order.md, D2)."""

import re

from limn.platform.tex_macros import ARGUMENTS_MAX, GIVEN

_GIVEN = "[%s-%s]" % (chr(GIVEN + 1), chr(GIVEN + ARGUMENTS_MAX))  # an argument, in a definition's code
_NAME = r"\\[A-Za-z@]+"
_GROUP = r"\s*\{(?:[^{}]|\{[^{}]{0,200}\}){0,200}\}"
_SIGNS = r"(?:\s|[-+])*"
_REGISTER = r"\\(?:count|dimen|skip|catcode|lccode|uccode|sfcode|mathcode|ht|wd|dp|fontdimen)\s*(?:\d+|%s)" % _NAME
# What \numexpr and its like work out, up to the \relax that ends it or to what cannot be in it.
_SUM = (
    r"\\(?:num|dim|glue)expr(?:[^\\<=>{}]|\\(?!relax(?![A-Za-z@])|fi(?![A-Za-z@])|else(?![A-Za-z@]))[A-Za-z@]+(?:%s)?)*(?:\\relax(?![A-Za-z@]))?"
    % _GROUP
)
_NUMBER = rf"{_SIGNS}(?:\d+|'[0-7]+|\"[0-9A-F]+|`(?:\\.|[^\\])|{_SUM}|{_REGISTER}|\\value{_GROUP}|{_NAME}|{_GIVEN})"
_UNIT = r"(?:true\s*)?(?:pt|pc|in|bp|cm|mm|dd|cc|sp|em|ex|mu)"
_LENGTH = (
    rf"{_SIGNS}(?:(?:\d+(?:[.,]\d*)?|[.,]\d+)\s*(?:{_UNIT}|{_NAME})|{_SUM}|{_REGISTER}|{_NAME}|{_GIVEN}(?:\s*{_UNIT})?)"
)
# On the left of a sign that compares, a command may have what it takes in braces: \pdfstrcmp{a}{b}=0.
_CALLED = rf"{_SIGNS}{_NAME}(?:{_GROUP})+"
_TOKEN = rf"\s*(?:{_NAME}|\\.|{_GIVEN}|[^\s\\{{}}])"
_TESTS = {
    "ifnum": re.compile(rf"(?:{_CALLED}|{_NUMBER})\s*[<=>]\s*{_NUMBER}"),
    "ifdim": re.compile(rf"(?:{_CALLED}|{_LENGTH})\s*[<=>]\s*{_LENGTH}"),
    **dict.fromkeys(("ifodd", "ifcase", "ifvoid", "ifhbox", "ifvbox", "ifeof"), re.compile(_NUMBER)),
    **dict.fromkeys(("ifx", "if", "ifcat"), re.compile(rf"{_TOKEN}{_TOKEN}")),
    "ifdefined": re.compile(_TOKEN),
    "ifcsname": re.compile(r"[^{}]{0,200}?\\endcsname(?![A-Za-z@])"),
}


def test_end(name: str, code: str, at: int) -> int | None:
    r"""Where the test ends that stands in code from `at` on, right behind the name of an \if: there for one that has none,
    such as those that \newif makes. None when it is not told, as where a command of the manuscript's works it out."""
    test = _TESTS.get(name)
    if test is None:
        return at
    found = test.match(code, at)
    return None if found is None else found.end()
