"""`limn skill`: the agent skill of the installed version, printed or written to a folder, without a network.

The repository's `skill/` folder is the only source. A wheel carries a copy of it inside this package (pyproject.toml);
a source checkout reads the folder itself, and so does an editable install, which runs from the checkout.
"""

import argparse
import contextlib
import os
import secrets
import stat
import sys
from collections.abc import Sequence
from pathlib import Path

from limn.administration.instance_config_store import CliError

HERE = Path(__file__).resolve().parent
FILES = {"en": "SKILL.md", "ko": "SKILL.ko.md"}
INSTALLED_NAME = "SKILL.md"  # the name agents look for, whichever language it holds


class SkillOptions(argparse.Namespace):
    """The options of `limn skill` as argparse fills them in."""

    lang: str = "en"
    install: str | None = None
    force: bool = False


def parse_skill(argv: Sequence[str]) -> SkillOptions:
    """The options of `limn skill`; wrong usage and --help exit through argparse."""
    parser = argparse.ArgumentParser(
        prog="limn skill",
        description="Print the agent skill of this version of limn: how an agent reads, works on and closes pins. With "
        "--install, write it to <dir>/SKILL.md instead, for example ~/.claude/skills/limn for Claude Code. No other "
        "file is changed and no network is used.",
    )
    parser.add_argument("--lang", choices=tuple(FILES), default="en", help="the skill's language (default en)")
    parser.add_argument("--install", metavar="<dir>", help="write SKILL.md into this folder, created if needed")
    parser.add_argument("--force", action="store_true", help="with --install: replace a SKILL.md that differs")
    options = parser.parse_args(argv, SkillOptions())
    if options.force and options.install is None:
        parser.error("--force only goes with --install")
    if options.install == "":
        parser.error("--install needs a folder, not an empty name")
    return options


def read_skill(lang: str) -> bytes:
    """The skill in one language, from the copy in the wheel or else from the checkout this package runs from."""
    name = FILES[lang]
    source = HERE.parent.parent
    checkout = (source.parent / "skill",) if source.name == "src" else ()  # never a folder beside site-packages
    for folder in (HERE / "skill", *checkout):
        if (folder / name).is_file():
            return (folder / name).read_bytes()
    raise CliError("this installation has no %s; reinstall limn" % name)


def write_out(text: bytes) -> None:
    """Write bytes to stdout as they are, whatever its encoding. A reader that stops early, such as `head`, is not an error."""
    try:
        sys.stdout.buffer.write(text)
        sys.stdout.buffer.flush()
    except BrokenPipeError:
        # Python flushes stdout once more at exit; let that go nowhere instead of failing again.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


def publish(place: int, text: bytes, replace: bool) -> None:
    """Give the open folder `place` a SKILL.md that is whole from its first moment. Without `replace`, anything that has
    the name by then is kept and FileExistsError is raised. Only this call's own temporary file is ever removed."""
    temporary = ".SKILL-%s" % secrets.token_hex(8)
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o666, dir_fd=place)
    try:
        with os.fdopen(descriptor, "wb") as file:
            file.write(text)
        if replace:
            os.replace(temporary, INSTALLED_NAME, src_dir_fd=place, dst_dir_fd=place)
        else:
            os.link(temporary, INSTALLED_NAME, src_dir_fd=place, dst_dir_fd=place)
    finally:
        with contextlib.suppress(FileNotFoundError):  # after a replace the name is gone
            os.unlink(temporary, dir_fd=place)


def installed_skill(place: int, target: Path) -> bytes | None:
    """What SKILL.md in the open folder `place` holds, or None when there is none. CliError for a symbolic link and
    for anything else that is not a regular file. `target` names it in messages."""
    try:
        mode = os.stat(INSTALLED_NAME, dir_fd=place, follow_symlinks=False).st_mode
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(mode):
        link = os.readlink(INSTALLED_NAME, dir_fd=place)
        raise CliError("%s is a symbolic link to %s; nothing was written" % (target, link))
    if not stat.S_ISREG(mode):
        raise CliError("%s is not a regular file; nothing was written" % target)
    with os.fdopen(os.open(INSTALLED_NAME, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=place), "rb") as file:
        return file.read()


def install_skill(text: bytes, folder: Path, force: bool) -> str:
    """Write <folder>/SKILL.md and say what happened. CliError, with nothing written, for a symbolic link at the
    folder or the file (it belongs to whoever manages the link), for anything else that is not a regular file, and for
    a different SKILL.md without `force`. The folder is opened once and everything happens in that folder, so one
    swapped for a link meanwhile is not followed."""
    target = folder / INSTALLED_NAME
    if folder.is_symlink():
        raise CliError("%s is a symbolic link to %s; nothing was written" % (folder, os.readlink(folder)))
    folder.mkdir(parents=True, exist_ok=True)
    place = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        present = installed_skill(place, target)
        if present == text:
            return "%s is already this version's skill" % target
        if present is not None and not force:
            raise CliError("%s exists and differs; replace it with --force" % target)
        try:
            publish(place, text, replace=present is not None)
        except FileExistsError:
            raise CliError("%s was written by another program just now; it was kept" % target) from None
        return "wrote %s" % target
    finally:
        os.close(place)


def cmd_skill(argv: Sequence[str]) -> int:
    """`limn skill` -> exit status 0. CliError or OSError when the skill cannot be read or written."""
    options = parse_skill(argv)
    text = read_skill(options.lang)
    if options.install is None:
        write_out(text)
    else:
        try:
            folder = Path(options.install).expanduser()
        except RuntimeError:
            raise CliError("%s: no such user's home folder" % options.install) from None
        try:
            done = install_skill(text, folder, options.force)
        except OSError as error:  # its own text names the file within the folder only
            raise CliError("%s: %s" % (folder, error.strerror)) from None
        write_out(os.fsencode("limn: %s\n" % done))
    return 0
