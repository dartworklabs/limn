r"""tex_conditions: where the test of an \if ends, and so where its first branch begins.

Each case is read by TeX's own grammar (The TeXbook, chapters 20 and 24): what TeX takes for the test is printed by no
branch, and what stands behind it is.

Run: uv run pytest -q src/limn/platform/tests/test_tex_conditions.py
"""

import re
import time

import pytest

from limn.platform.tex_conditions import test_end as end_of_test

from helpers_cpu import cpu_budget


def named(code: str) -> str:
    """The name of the condition that begins the code."""
    found = re.match(r"\\(if[a-z]*)", code)
    assert found is not None
    return found[1]


@pytest.mark.parametrize(
    ("code", "left"),
    [
        ("\\ifnum 0=1 heat", " heat"),
        ("\\ifnum\\value{flag}=0heat", "heat"),
        ("\\ifnum\\count12<-\\count 3 heat", " heat"),
        ("\\ifnum`a>'17 heat", " heat"),
        ('\\ifnum"FF=\\x heat', " heat"),
        ("\\ifnum\\pdfstrcmp{a b}{c {d} e}=0 heat", " heat"),
        ("\\ifnum\\numexpr 2*\\x+1\\relax<3 heat", " heat"),
        ("\\ifdim 2pt>1pt\nheat", "\nheat"),
        ("\\ifdim\\wd0>.5\\textwidth heat", " heat"),
        ("\\ifdim 1,5 true cm<\\dimexpr 2pt+\\x\\relax heat", " heat"),
        ("\\ifodd\\value{page}heat", "heat"),
        ("\\ifcase 2 heat\\or loss", " heat\\or loss"),
        ("\\ifvoid0 heat", " heat"),
        ("\\ifx\\relax\\x heat", " heat"),
        ("\\ifx ab heat", " heat"),
        ("\\if\\x ya", "a"),
        ("\\ifdefined\\x heat", " heat"),
        ("\\ifcsname a:b\\endcsname heat", " heat"),
        ("\\ifmmode heat", " heat"),
        ("\\ifdraft heat", " heat"),
    ],
)
def test_the_first_branch_begins_behind_the_test(code: str, left: str) -> None:
    """The code behind the test, of a condition that TeX has and of one that \\newif makes."""
    name = named(code)
    end = end_of_test(name, code, len(name) + 1)
    assert end is not None and code[end:] == left


@pytest.mark.parametrize(
    "code", ["\\ifnum\\x", "\\ifnum{a}=1", "\\ifdim 2=3", "\\ifx{a}b", "\\ifcsname a", "\\ifodd heat"]
)
def test_a_test_that_is_not_told_is_said_so(code: str) -> None:
    """A test that a command of the manuscript's works out, or one that is cut, has no end that is made up."""
    name = named(code)
    assert end_of_test(name, code, len(name) + 1) is None


@pytest.mark.parametrize(
    "code",
    [
        "\\ifnum" + "{" * 20_000,
        "\\ifnum\\x" + "{a}" * 20_000,
        "\\ifnum\\numexpr" + "\\x{a}" * 10_000,
        "\\ifdim" + "+-" * 20_000,
        "\\ifcsname" + "a" * 40_000,
    ],
    ids=["groups that nothing closes", "many groups", "a long sum", "many signs", "a long name"],
)
def test_a_long_line_is_looked_at_once(code: str) -> None:
    """No code makes the search for the end go back over it again and again."""
    name = named(code)
    begun = time.process_time()
    end_of_test(name, code, len(name) + 1)
    assert time.process_time() - begun < cpu_budget(0.6)
