"""links.json of a home, read each time it is asked."""

import json
from collections.abc import Callable
from pathlib import Path

from limn.home.links_parse import LinksMalformed, links_document, links_in
from limn.home.values import Links
from limn.platform.files import atomic_write, store_lock

FILE = "links.json"
_loads: Callable[[str], object] = json.loads


class LinksUnusable(ValueError):
    """links.json is there and cannot be used."""


def read_links(data: Path) -> Links:
    """The links of the home in the folder data; none before the first. LinksUnusable for a file that holds anything
    else."""
    path = data / FILE
    try:
        read = links_in(_loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return Links()
    except (OSError, ValueError, RecursionError) as error:
        raise LinksUnusable("cannot read %s: %s" % (path, error)) from error
    match read:
        case LinksMalformed(why=why):
            raise LinksUnusable("cannot use %s: %s" % (path, why))
        case Links():
            return read


def change_links(data: Path, step: Callable[[Links], Links]) -> Links:
    """Write step's answer in place of the links. LinksUnusable or OSError leave the file as it was."""
    with store_lock(data, "links"):
        changed = step(read_links(data))
        text = json.dumps(links_document(changed), ensure_ascii=False, indent=1) + "\n"
        atomic_write(data / FILE, text, 0o600)
    return changed
