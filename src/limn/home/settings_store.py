"""settings.json of a home, read each time it is asked: a command may have changed it."""

import json
from collections.abc import Callable
from pathlib import Path

from limn.home.settings_parse import HomeSettings, SettingsMalformed, settings_document, settings_in
from limn.platform.files import atomic_write, store_lock

FILE = "settings.json"
_loads: Callable[[str], object] = json.loads


class SettingsUnusable(ValueError):
    """settings.json is there and cannot be used."""


def read_settings(data: Path) -> HomeSettings:
    """The home's settings, the usual ones before the first change. SettingsUnusable for a file that holds anything
    else."""
    path = data / FILE
    try:
        read = settings_in(_loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return HomeSettings()
    except (OSError, ValueError, RecursionError) as error:
        raise SettingsUnusable("cannot read %s: %s" % (path, error)) from error
    match read:
        case SettingsMalformed(why=why):
            raise SettingsUnusable("cannot use %s: %s" % (path, why))
        case HomeSettings():
            return read


def change_settings(data: Path, step: Callable[[HomeSettings], HomeSettings]) -> HomeSettings:
    """Write step's answer in place of the settings."""
    with store_lock(data, "settings"):
        changed = step(read_settings(data))
        text = json.dumps(settings_document(changed), ensure_ascii=False, indent=1) + "\n"
        atomic_write(data / FILE, text, 0o600)
    return changed
