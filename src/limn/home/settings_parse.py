"""settings.json: what the administrator chose for a home besides its address and its people."""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from limn.platform.json_parse import is_list, is_object
from limn.platform.text import is_text
from limn.platform.values import is_int

CLOCK = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")


@dataclass(frozen=True)
class BackupPlan:
    """When the backup is made, this server's time, how many days it is kept, and where: None for the data folder."""

    at: str = "03:00"
    keep_days: int = 14
    folder: Path | None = None


@dataclass(frozen=True)
class HomeSettings:
    """roots are the folders whose manuscripts may be connected."""

    roots: tuple[Path, ...] = ()
    backup: BackupPlan = field(default_factory=BackupPlan)


@dataclass(frozen=True)
class SettingsMalformed:
    """What is wrong with the file."""

    why: str


def _folders(value: object) -> tuple[Path, ...] | None:
    """A list of absolute folders."""
    if not is_list(value):
        return None
    texts = [item for item in value if is_text(item) and item.startswith("/")]
    return tuple(Path(text) for text in texts) if len(texts) == len(value) else None


def _plan(value: Mapping[str, object]) -> BackupPlan | None:
    """The backup's settings."""
    at, keep, folder = value.get("at", "03:00"), value.get("keep_days", 14), value.get("folder")
    if not is_text(at) or CLOCK.fullmatch(at) is None or not is_int(keep) or not 1 <= keep <= 3650:
        return None
    if folder is not None and not (is_text(folder) and folder.startswith("/")):
        return None
    return BackupPlan(at, keep, None if folder is None else Path(folder))


def settings_in(document: object) -> HomeSettings | SettingsMalformed:
    """The settings of the file's document."""
    if not is_object(document) or document.get("version") != 1:
        return SettingsMalformed("it is not a settings file of this version")
    roots, held = _folders(document.get("roots", [])), document.get("backup", {})
    plan = _plan(held) if is_object(held) else None
    if roots is None:
        return SettingsMalformed("roots is not a list of absolute folders")
    if plan is None:
        return SettingsMalformed("backup takes at (HH:MM), keep_days (1-3650) and folder (an absolute path)")
    return HomeSettings(roots, plan)


def settings_document(settings: HomeSettings) -> dict[str, object]:
    """The file's document."""
    plan = settings.backup
    backup: dict[str, object] = {"at": plan.at, "keep_days": plan.keep_days}
    if plan.folder is not None:
        backup["folder"] = str(plan.folder)
    return {"version": 1, "roots": [str(root) for root in settings.roots], "backup": backup}
