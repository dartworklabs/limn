"""What `limn doctor` puts into a command for a new server beside the document: a name, and the folder that keeps the
pins, with whom that folder lets in. It only reads."""

import itertools
import os
import re
from collections.abc import Collection, Sequence
from pathlib import Path

from limn.administration.doctor_answer_parse import pins_kept
from limn.administration.doctor_rules import belongs
from limn.administration.doctor_scan_service import kind_of
from limn.administration.doctor_values import (
    BrowserText,
    Candidate,
    FigureMap,
    InstanceName,
    KeptAccess,
    Latex,
    Login,
    Reason,
    StateFolder,
    Typst,
    ViewOnlyPdf,
)
from limn.administration.document_claims_service import repository_root
from limn.administration.instance_config_store import config_dir, xdg
from limn.administration.main_file_service import has_document_class
from limn.runtime.documents import LATEX_SOURCE_SUFFIXES, name_suffix
from limn.runtime.paths import ACCESS_FILE, PEOPLE_FILE
from limn.runtime.startup import state_dir
from limn.security.access_store import read_access
from limn.security.people_store import PeopleUnreadable, load_people, row_login

NAME_MAX = 32  # characters of an instance name made from a folder's name
NOT_IN_A_CONFIG = frozenset("\"'\\$`\n\r")  # safe_value in instances.sh; DOCS separates documents with `;`


def unused_name(wanted: str) -> InstanceName:
    """An instance name made of `wanted` that this account never used: neither a config nor a state folder has it. A
    removed instance leaves its state folder, and its pins and members would come back under the old name."""
    base = re.sub(r"[^a-z0-9]+", "-", wanted.lower())[:NAME_MAX].strip("-") or "paper"
    base = "paper" if base == "serve" else base
    configs = (config_dir(), Path(os.environ.get("LIMN_SOURCE_DIR") or config_dir()))
    states = Path(os.environ.get("LIMN_DATA_ROOT") or xdg("XDG_DATA_HOME", ".local/share") / "limn")
    for number in itertools.count(1):
        name = base if number == 1 else "%s-%d" % (base, number)
        if not any((folder / (name + ".env")).exists() for folder in configs) and not (states / name).exists():
            return InstanceName(name)
    raise AssertionError("itertools.count ended")


def manuscript_name(folder: Path) -> str:
    """What a manuscript folder is called: its repository's name when it is in one."""
    return (repository_root(folder) or folder).name


def add_refuses(words: Sequence[str]) -> Reason | None:
    """Why `limn add` cannot store one of `words` in the instance's config, None when it can."""
    if any(NOT_IN_A_CONFIG.intersection(word) for word in words):
        return Reason("`limn add` takes no path that holds a quote, a backslash, a `$` or a backtick")
    if any(";" in word for word in words):
        return Reason("`limn add` takes no path that holds a `;`")
    return None


# ── the folder that keeps the pins ──


def _a_document(file: Path, beside: Candidate) -> bool:
    """Whether a file with a pin is a document of its own rather than a source of the manuscript or figure `beside`."""
    match kind_of(file):
        case Latex():
            return has_document_class(file)
        case ViewOnlyPdf() | FigureMap():
            return True
        case BrowserText():
            return beside.kind != FigureMap() and name_suffix(file.name) not in LATEX_SOURCE_SUFFIXES
        case Typst() | None:
            return False


def _pins_in(folder: Path, document: Candidate) -> bool | None:
    """Whether the pins in a state folder are this document's, None when it holds none."""
    try:
        kept = pins_kept((folder / "pins.jsonl").read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    return all(belongs(document, key, file, _a_document(file, document)) for key, file in kept) if kept else None


def state_for(document: Candidate, manuscript: Path, in_use: Collection[Path]) -> StateFolder:
    """Where a new server of this document keeps its pins: the folder with the document's own pins, else the first
    without any, in both cases one that no server or instance has (`in_use`).

    `limn serve` names the folder after the manuscript folder, so two documents of one folder, served one at a time,
    would show each other's pins as their own."""
    default = state_dir(None, manuscript, xdg("XDG_DATA_HOME", ".local/share"))
    empty: Path | None = None
    for number in itertools.count(1):
        folder = default if number == 1 else default.with_name("%s-%d" % (default.name, number))
        if folder.resolve() not in in_use:
            match _pins_in(folder, document):
                case True:
                    return StateFolder(folder, default, holds_pins=True)
                case None:
                    empty = empty or folder
                case False:
                    pass
        if number > 1 and not folder.exists():
            break
    return StateFolder(empty or default, default, holds_pins=False)


def access_kept(folder: Path) -> KeptAccess:
    """Whom the people.json and access.json beside kept pins let in. A login without `@` is an account of this
    machine, which no other device signs in with. A file that cannot be used lets nobody in from another device."""
    match load_people(folder / PEOPLE_FILE):
        case PeopleUnreadable():
            members: list[str] = []
        case list() as rows:
            members = [row_login(row) for row in rows]
    return KeptAccess(
        tuple(Login(login) for login in members if "@" in login),
        listed_only=read_access(folder / ACCESS_FILE).managed != "not-managed",
    )
