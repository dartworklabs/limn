"""`limn skill`: the agent skill of the installed version, printed or written to a folder, without a network.

The repository's `skills/limn/` folder is the only source: SKILL.md and the reference files it links to. A wheel carries
a copy of it inside this package (pyproject.toml); a source checkout reads the folder itself, and so does an editable
install, which runs from the checkout. What `limn connect` installs for an agent is no copy of it but `skill_stub.md`:
one file that sends the agent to this command, whose text therefore is never an old one.
"""

import argparse
import contextlib
import errno
import hashlib
import os
import re
import secrets
import stat
import sys
from collections.abc import Callable, Container, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import TypeAlias

from limn.administration.instance_config_store import CliError

HERE = Path(__file__).resolve().parent
ENTRY = "SKILL.md"  # the file agents look for; the others are read from its links
REFERENCES = "references"  # the one folder beside it
EDITIONS = "skill_editions.txt"  # the SHA-256 of every text a file of the skill has had, one a line
STUB = "skill_stub.md"  # the SKILL.md that only names this command
STUB_EDITIONS = "skill_stub_editions.txt"  # the same list for every text that file has had
_NAME = re.compile(r"SKILL\.md|references/[a-z0-9][a-z0-9-]{0,60}\.md")  # what a file of any version's skill is called

# The text of a file of the skill in a newer version that is in use, or None when this version's is the one to read.
NewerText: TypeAlias = Callable[[str], bytes | None]


def no_newer(_file: str) -> None:
    """Nothing newer is in use."""


class ChangedMeanwhile(CliError):
    """Another program made or changed a file between this command's look at it and its write; that file was kept."""


class SkillOptions(argparse.Namespace):
    """The options of `limn skill` as argparse fills them in."""

    file: str = ENTRY
    install: str | None = None
    force: bool = False
    lang: str | None = None


def parse_skill(argv: Sequence[str]) -> SkillOptions:
    """The options of `limn skill`; wrong usage and --help exit through argparse."""
    parser = argparse.ArgumentParser(
        prog="limn skill",
        description="Print the agent skill of this version of limn: how an agent reads, works on and closes pins. It is "
        "SKILL.md and the reference files that one links to; name a reference file to print it instead. With --install, "
        "write them all into a folder, for example ~/.claude/skills/limn for Claude Code. An earlier version's files "
        "there are replaced, other files are kept. When a home this computer is connected to (limn connect) runs a newer "
        "version, that version's text is printed, from its release on GitHub; nothing here is changed for it.",
    )
    parser.add_argument(
        "file", nargs="?", default=ENTRY, help="the file to print, as SKILL.md links to it: references/<name>.md"
    )
    parser.add_argument("--install", metavar="<dir>", help="write the skill into this folder, created if needed")
    parser.add_argument("--force", action="store_true", help="with --install: replace files that were edited, too")
    # 0.4.98 and 0.4.99 chose the language with this. The skill is English now, and their commands keep working.
    parser.add_argument("--lang", choices=("en", "ko"), help=argparse.SUPPRESS)
    options = parser.parse_args(argv, SkillOptions())
    if options.force and options.install is None:
        parser.error("--force only goes with --install")
    if options.install == "":
        parser.error("--install needs a folder, not an empty name")
    if options.install is not None and options.file != ENTRY:
        parser.error("--install writes the whole skill; leave out %s" % options.file)
    return options


def read_skill() -> dict[str, bytes]:
    """The skill's files by their path within it, SKILL.md first, from the copy in the wheel or else from the checkout
    this package runs from. CliError when neither is there."""
    source = HERE.parent.parent
    checkout = (source.parent / "skills" / "limn",) if source.name == "src" else ()  # never beside site-packages
    for folder in (HERE / "skill", *checkout):
        if (folder / ENTRY).is_file():
            paths = (folder / ENTRY, *sorted((folder / REFERENCES).glob("*.md")))
            return {path.relative_to(folder).as_posix(): path.read_bytes() for path in paths}
    raise CliError("this installation has no %s; reinstall limn" % ENTRY)


def digest(text: bytes) -> str:
    """The name of a text in the list of published editions: its SHA-256."""
    return hashlib.sha256(text).hexdigest()


def published_editions() -> frozenset[str]:
    """The digests of every text limn has published in a file of the skill, this version's and the stubs included. A
    file that holds one of them was never edited."""
    return frozenset((HERE / EDITIONS).read_text(encoding="ascii").split()) | stub_editions()


def read_stub() -> dict[str, bytes]:
    """The skill as `limn connect` installs it: the one file that sends an agent to `limn skill`."""
    return {ENTRY: (HERE / STUB).read_bytes()}


def stub_editions() -> frozenset[str]:
    """The digests of every text that file has had, this version's included."""
    return frozenset((HERE / STUB_EDITIONS).read_text(encoding="ascii").split())


def write_out(text: bytes) -> None:
    """Write bytes to stdout as they are, whatever its encoding. A reader that stops early, such as `head`, is not an error."""
    try:
        sys.stdout.buffer.write(text)
        sys.stdout.buffer.flush()
    except BrokenPipeError:
        # Python flushes stdout once more at exit; let that go nowhere instead of failing again.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


def publish(place: int, name: str, text: bytes, replace: bool) -> None:
    """Give the open folder `place` a file `name` that is whole from its first moment. Without `replace`, anything that
    has the name by then is kept and FileExistsError is raised. Only this call's own temporary file is ever removed."""
    temporary = ".SKILL-%s" % secrets.token_hex(8)
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o666, dir_fd=place)
    try:
        with os.fdopen(descriptor, "wb") as file:
            file.write(text)
        if replace:
            os.replace(temporary, name, src_dir_fd=place, dst_dir_fd=place)
        else:
            try:
                os.link(temporary, name, src_dir_fd=place, dst_dir_fd=place)
            except FileExistsError:
                raise
            except OSError:  # a file system without hard links
                if present_mode(place, name, Path(name)) is not None:
                    raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), name) from None
                os.replace(temporary, name, src_dir_fd=place, dst_dir_fd=place)
    finally:
        with contextlib.suppress(FileNotFoundError):  # after a replace the name is gone
            os.unlink(temporary, dir_fd=place)


def present_mode(place: int, name: str, target: Path) -> int | None:
    """The mode of `name` in the open folder `place`, or None when there is none. CliError for a symbolic link: it
    belongs to whoever manages the link. `target` names it in messages."""
    try:
        mode = os.stat(name, dir_fd=place, follow_symlinks=False).st_mode
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(mode):
        raise CliError("%s is a symbolic link to %s; nothing was written" % (target, os.readlink(name, dir_fd=place)))
    return mode


def installed_file(place: int, name: str, target: Path) -> bytes | None:
    """What the file `name` in the open folder `place` holds, or None when there is none. CliError for a symbolic link
    and for anything else that is not a regular file. `target` names it in messages."""
    mode = present_mode(place, name, target)
    if mode is None:
        return None
    if not stat.S_ISREG(mode):
        raise CliError("%s is not a regular file; nothing was written" % target)
    with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=place), "rb") as file:
        return file.read()


def open_folder(name: str | Path, within: int | None = None) -> int:
    """A descriptor of a folder that is not itself a symbolic link; OSError otherwise. The caller closes it."""
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=within)


def install_skill(files: Mapping[str, bytes], folder: Path, force: bool, editions: Container[str] = ()) -> int:
    """Write the skill's files into `folder` and return how many were written: 0 when it held them all. Files there
    that the skill does not have are kept.

    CliError, with nothing written, for a symbolic link at the folder, at its references folder or at a file, for
    anything else in a file's or that folder's place, and without `force` for a file that differs from the skill's and
    from every published edition: somebody edited it. Every file is checked before the first is written, and once
    more just before it is replaced: ChangedMeanwhile when another program was there in between. SKILL.md goes last, so
    it never links to a reference that is not there yet; a write that fails halfway leaves whole files only, and the
    same command run again completes them. Each folder is opened once and everything happens in it, so one swapped for
    a link meanwhile is not followed."""
    if folder.is_symlink():
        raise CliError("%s is a symbolic link to %s; nothing was written" % (folder, os.readlink(folder)))
    folder.mkdir(parents=True, exist_ok=True)
    place = open_folder(folder)
    places = {".": place}
    try:
        mode = present_mode(place, REFERENCES, folder / REFERENCES)
        if mode is not None:
            if not stat.S_ISDIR(mode):
                raise CliError("%s is not a folder; nothing was written" % (folder / REFERENCES))
            places[REFERENCES] = open_folder(REFERENCES, place)
        found: dict[str, bytes | None] = {}  # each file to write -> what is there now
        edited: list[str] = []
        for path, text in files.items():
            within = places.get(str(PurePosixPath(path).parent))
            present = None if within is None else installed_file(within, PurePosixPath(path).name, folder / path)
            if present != text:
                found[path] = present
                if present is not None and digest(present) not in editions:
                    edited.append(str(folder / path))
        if edited and not force:
            raise CliError(
                "%s: edited since it was installed; `limn skill --install <dir> --force` replaces it"
                % ", ".join(edited)
            )
        for written, path in enumerate(sorted(found, key=lambda path: path == ENTRY)):
            parent = str(PurePosixPath(path).parent)
            taken = folder / path
            try:
                if parent not in places:
                    taken = folder / parent
                    os.mkdir(parent, dir_fd=place)
                    places[parent] = open_folder(parent, place)
                    taken = folder / path
                name, there = PurePosixPath(path).name, found[path]
                if there is not None and installed_file(places[parent], name, taken) != there:
                    raise FileExistsError
                publish(places[parent], name, files[path], replace=there is not None)
            except FileExistsError:
                raise ChangedMeanwhile(
                    "%s was written by another program just now and kept; %d of %d files were written"
                    % (taken, written, len(found))
                ) from None
        return len(found)
    finally:
        for descriptor in places.values():
            os.close(descriptor)


def _asked(newer: NewerText, file: str) -> bytes | None:
    """The newer version's text of file. When asking fails on this computer, one line on stderr and None: this version's
    text is there all the same."""
    try:
        return newer(file)
    except (CliError, OSError) as error:
        print("limn: the connected homes were not asked for their version: %s" % error, file=sys.stderr)
        return None


def cmd_skill(argv: Sequence[str], newer: NewerText = no_newer) -> int:
    """`limn skill` -> exit status 0. What is printed is the newer version's text when `newer` has one; what is
    installed is this version's. CliError or OSError when the skill cannot be read or written, and CliError for a file
    the skill does not have."""
    options = parse_skill(argv)
    if options.lang == "ko":
        print("limn: the agent skill is in English only now; --lang is ignored", file=sys.stderr)
    files = read_skill()
    if options.install is None:
        text = _asked(newer, options.file) if _NAME.fullmatch(options.file) else None
        if text is not None:
            write_out(text)
            return 0
        if options.file not in files:
            raise CliError("the skill has no file %s; it has %s" % (options.file, ", ".join(files)))
        write_out(files[options.file])
    else:
        try:
            folder = Path(options.install).expanduser()
        except RuntimeError:
            raise CliError("%s: no such user's home folder" % options.install) from None
        try:
            written = install_skill(files, folder, options.force, published_editions())
        except OSError as error:  # its own text names the file within the folder only
            raise CliError("%s: %s" % (folder, error.strerror)) from None
        done = "wrote %s (%d of %d files)" % (folder, written, len(files))
        write_out(os.fsencode("limn: %s\n" % (done if written else "%s already holds this version's skill" % folder)))
    return 0
