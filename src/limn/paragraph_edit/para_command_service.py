"""The `limn para` command line: what to show or change, and what to print about it."""

import argparse
import os
import re
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TypeAlias

from limn.paragraph_edit.edit_service import Changed, ChangedMeanwhile, OpenElsewhere, OtherNames, change_file
from limn.paragraph_edit.edit_values import (
    CannotChange,
    DeleteParagraph,
    Edit,
    InsertParagraph,
    NoSuchParagraph,
    ParagraphNumber,
    ReadsOtherwise,
    SetWording,
)
from limn.paragraph_edit.wording_parse import NotOneParagraph, wording
from limn.platform.lock_files import is_lock_file, not_the_document
from limn.platform.paragraph_parts import PARAGRAPH_SUFFIXES, Unreadable, holds_paragraphs
from limn.platform.paragraphs import paragraph_lines
from limn.platform.text import one_reason

SetUp: TypeAlias = Callable[[], str | None]  # makes the image of the drawing tools: None, or why it could not
RANGE = re.compile(r"(\d{1,9})(?:-(\d{1,9}))?")

DESCRIPTION = """\
Show and change the paragraphs of a HWP or Word document (.hwp, .hwpx, .docx). The numbers are those of a Limn pin:
L41 on such a document is paragraph 41.

A change touches that one paragraph; the rest of the file stays as it is, and so does the look of the words that stay.
It is refused when the paragraph does not read as --was says, when the file is open in a word processor, and when it
would touch a table, a picture, a note or a field. The file as it was is kept, and its path printed.

A text that begins with a hyphen is written with an equals sign: --text='-3%'."""

EXITS = """\
exit status:
  0    done
  1    refused, or the file cannot be read; nothing was changed
  2    wrong usage"""


class ParaOptions(argparse.Namespace):
    """The options of `limn para` as argparse fills them in."""

    command: str = ""
    file: Path = Path()
    paragraphs: str | None = None
    number: int = 0
    after: int = 0
    was: str = ""
    text: str = ""


def parse_para(argv: Sequence[str]) -> ParaOptions:
    """The options of `limn para`; wrong usage and --help exit through argparse."""
    parser = argparse.ArgumentParser(
        prog="limn para",
        description=DESCRIPTION,
        epilog=EXITS,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="show|set|insert|delete|setup")
    show = commands.add_parser("show", help="print paragraphs with their numbers", allow_abbrev=False)
    show.add_argument("file", type=Path)
    show.add_argument("paragraphs", nargs="?", metavar="N[-M]", help="one paragraph or a range (default: all)")
    change = commands.add_parser("set", help="change the text of a paragraph", allow_abbrev=False)
    change.add_argument("file", type=Path)
    change.add_argument("number", type=int, metavar="N")
    change.add_argument("--was", required=True, help="the paragraph's text now, as `show` prints it")
    change.add_argument("--text", required=True, help="the new text")
    insert = commands.add_parser("insert", help="add a paragraph behind another one", allow_abbrev=False)
    insert.add_argument("file", type=Path)
    insert.add_argument("--after", required=True, type=int, metavar="N", help="its look is taken over")
    insert.add_argument("--text", required=True)
    delete = commands.add_parser("delete", help="take a paragraph out", allow_abbrev=False)
    delete.add_argument("file", type=Path)
    delete.add_argument("number", type=int, metavar="N")
    delete.add_argument("--was", required=True, help="the paragraph's text now, as `show` prints it")
    commands.add_parser("setup", help="make the Docker image that draws these documents", allow_abbrev=False)
    return parser.parse_args(argv, namespace=ParaOptions())


def cmd_para(argv: Sequence[str], set_up: SetUp) -> int:
    """Run `limn para` -> its exit status. set_up makes the image of the drawing tools."""
    options = parse_para(argv)
    if options.command == "setup":
        why = set_up()
        return 0 if why is None else _say(why)
    if is_lock_file(options.file.name):
        return _say(not_the_document(options.file))
    if not holds_paragraphs(options.file):
        return _say("%s is not a document this command reads (%s)" % (options.file, ", ".join(PARAGRAPH_SUFFIXES)))
    try:
        if options.command == "show":
            return _show(options.file, options.paragraphs)
        return _change(options.file, _edit(options))
    except NotOneParagraph as error:
        return _say(str(error), 2)
    except (Unreadable, OSError) as error:
        return _say(one_reason(error))


def _say(why: str, status: int = 1) -> int:
    """Print why nothing was done and return the exit status."""
    print("limn para: %s" % why, file=sys.stderr)
    return status


def _show(file: Path, wanted: str | None) -> int:
    """Print the paragraphs of the range, one a line: the number, a tab, the text."""
    lines = paragraph_lines(file, file.read_bytes())
    low, high = 1, len(lines)
    if wanted is not None:
        found = RANGE.fullmatch(wanted)
        low, high = (int(found[1]), int(found[2] or found[1])) if found else (0, 0)
        if not 1 <= low <= high:
            return _say("give a paragraph as 41 or 41-43", 2)
        if high > len(lines):
            return _say("the document has %d paragraphs" % len(lines))
    try:
        for number in range(low, high + 1):
            print("%d\t%s" % (number, lines[number - 1]))
        sys.stdout.flush()
    except BrokenPipeError:
        # `limn para show … | head` has read enough; Python would complain once more when it flushes at the end
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return 0


def _edit(options: ParaOptions) -> Edit:
    """The change the options ask for. Raises NotOneParagraph."""
    if options.command == "insert":
        return InsertParagraph(ParagraphNumber(options.after), wording(options.text))
    if options.command == "delete":
        return DeleteParagraph(ParagraphNumber(options.number), wording(options.was))
    return SetWording(ParagraphNumber(options.number), wording(options.was), wording(options.text))


def _change(file: Path, edit: Edit) -> int:
    """Make the change and say what came of it."""
    match change_file(file, edit):
        case Changed(number=number, copy=copy, others=others):
            print(_done(edit, number))
            print("the file as it was: %s" % copy)
            if names := _left_behind(others):
                print("limn para: the old text stays under %s (hard link)" % names, file=sys.stderr)
            return 0
        case ReadsOtherwise(now=now):
            return _say("the paragraph reads otherwise now:\n%s" % now)
        case NoSuchParagraph(count=count):
            return _say("the document has %d paragraphs" % count)
        case CannotChange(why=why):
            return _say(why)
        case OpenElsewhere(mark=mark):
            return _say("a word processor has the file open (%s): close it there first" % mark.name)
        case ChangedMeanwhile():
            return _say("the file changed meanwhile: look at it again")


def _left_behind(others: OtherNames) -> str:
    """The names that still lead to the old text, on one line; empty when there are none."""
    names = [str(name) for name in others.beside]
    if others.elsewhere:
        many = "" if others.elsewhere == 1 else "s"
        names.append("%d other name%s of the file in other folders" % (others.elsewhere, many))
    return " and ".join(names)


def _done(edit: Edit, number: ParagraphNumber) -> str:
    """One line that says what was done, and which numbers moved."""
    match edit:
        case SetWording():
            return "paragraph %d changed" % number
        case InsertParagraph():
            return "paragraph %d added; the ones behind it count one more now" % number
        case DeleteParagraph():
            return "paragraph %d deleted; the ones behind it count one less now" % number
