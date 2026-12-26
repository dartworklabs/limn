"""What `limn doctor` puts into a command for a new server beside the document: a name, the folder that keeps the pins
with the key it keeps them under, and whom that folder lets in. It only reads."""

import itertools
import os
import re
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path

from limn.administration.doctor_answer_parse import pins_kept
from limn.administration.doctor_rules import MAIN_KEY, kept_for, pins_of, whose
from limn.administration.doctor_scan_service import kind_of, mains_beside, sources_of
from limn.administration.doctor_values import (
    AccessUnusable,
    BrowserText,
    Candidate,
    DocKey,
    InstanceName,
    KeptAccess,
    KeptUnderKey,
    Kind,
    Login,
    PinsInDoubt,
    PinsOfDocument,
    PinsOfOthers,
    Reason,
    StateFolder,
)
from limn.administration.document_claims_service import repository_root
from limn.administration.earlier_state_service import EarlierState, earlier_states
from limn.administration.instance_config_store import config_dir, xdg
from limn.runtime.documents import DOC_KEY_RE, LATEX_SOURCE_SUFFIXES, name_suffix
from limn.runtime.paths import ACCESS_FILE, PEOPLE_FILE, PinFiles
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


Pins = dict[DocKey, list[Path]]  # the files with pins, by the key of the document they were left on


def _pins_in(folder: Path) -> Pins:
    """The pins a state folder keeps, those under MAIN_KEY first; none for a folder that is not there."""
    try:
        text = PinFiles(folder).pins_jsonl.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    kept: Pins = {}
    for key, file in pins_kept(text):
        if DOC_KEY_RE.fullmatch(key):
            kept.setdefault(key, []).append(file)
    return dict(sorted(kept.items(), key=lambda one: one[0] != MAIN_KEY))


def _moved_pins(earlier: EarlierState, manuscript: Path) -> Pins:
    """The pins of a manuscript that was at another path, each on its file where the manuscript is now."""
    kept: Pins = {}
    for pin in earlier.pins:
        if DOC_KEY_RE.fullmatch(pin.key):
            kept.setdefault(pin.key, []).append(manuscript / pin.below)
    return dict(sorted(kept.items(), key=lambda one: one[0] != MAIN_KEY))


def _served_alone(file: Path) -> Kind | None:
    """What a file with a pin is when it is a document by itself, None for the packages and references of LaTeX."""
    kind = kind_of(file)
    return None if kind == BrowserText() and name_suffix(file.name) in LATEX_SOURCE_SUFFIXES else kind


def _of_document(document: Candidate, manuscript: Path, kept: Mapping[Path, Pins]) -> list[KeptUnderKey]:
    """The pins that are or may be the document's, in the order of the folders and their keys."""
    reads = sources_of(document).files
    rivals = {
        other.file: sources_of(other).files for other in mains_beside(document, manuscript) if other.file not in reads
    }
    found: list[KeptUnderKey] = []
    for folder, pins in kept.items():
        for key, files in pins.items():
            match pins_of(key, [whose(document, reads, rivals, file, _served_alone(file)) for file in files]):
                case (PinsOfDocument() | PinsInDoubt()) as ours:
                    found.append(KeptUnderKey(folder, key, ours))
                case PinsOfOthers():
                    pass
    return found


def state_for(document: Candidate, manuscript: Path, in_use: Collection[Path]) -> tuple[DocKey, StateFolder]:
    """Where a new server of this document keeps its pins, and the key it serves the document under: the folder and the
    key with the document's own pins, else the first folder without any under MAIN_KEY, in both cases a folder that no
    server or instance has (`in_use`).

    `limn serve` names the folder after the manuscript folder, so two documents of one folder, served one at a time,
    would show each other's pins as their own; and a server shows a document no pins but those under its key. It names
    it after the folder's path, so a manuscript that was renamed or moved has its pins under the old one: that folder
    is looked into last (earlier_states)."""
    default = state_dir(None, manuscript, xdg("XDG_DATA_HOME", ".local/share"))
    free: list[Path] = []
    for number in itertools.count(1):
        folder = default if number == 1 else default.with_name("%s-%d" % (default.name, number))
        if folder.resolve() in in_use:
            continue
        free.append(folder)
        if number > 1 and not folder.exists():
            break
    kept = {folder: pins for folder in free if (pins := _pins_in(folder))}
    empty = next(folder for folder in free if folder not in kept)
    for earlier in earlier_states(manuscript, xdg("XDG_DATA_HOME", ".local/share")):
        if earlier.folder not in kept and earlier.folder.resolve() not in in_use:
            kept[earlier.folder] = _moved_pins(earlier, manuscript)
    ours = kept_for(_of_document(document, manuscript, kept)) if kept else None
    if ours is None:
        return MAIN_KEY, StateFolder(empty, default, holds_pins=False)
    match ours.pins:
        case PinsOfDocument(others):
            doubted = None
        case PinsInDoubt(others):
            doubted = empty if others else None
    closed = tuple(key for key in kept[ours.folder] if key != ours.key)
    return ours.key, StateFolder(ours.folder, default, holds_pins=True, others=others, empty=doubted, closed=closed)


def access_kept(folder: Path) -> KeptAccess | AccessUnusable:
    """Whom the people.json and access.json in a state folder let in. A login without `@` is an account of this
    machine, which no other device signs in with. A people.json that cannot be used lets nobody in from another
    device. A folder that is not there is one the server still makes, not one whose drive is away."""
    if not (folder.exists() or folder.is_symlink()):
        return KeptAccess((), listed_only=False)
    access = read_access(folder / ACCESS_FILE)
    if access.managed == "unusable":
        return AccessUnusable(folder / ACCESS_FILE)
    match load_people(folder / PEOPLE_FILE):
        case PeopleUnreadable():
            members: list[str] = []
        case list() as rows:
            members = [row_login(row) for row in rows]
    return KeptAccess(tuple(Login(login) for login in members if "@" in login), listed_only=access.managed == "managed")
