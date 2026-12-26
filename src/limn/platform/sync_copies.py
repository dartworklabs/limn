"""The copies that a program which keeps a folder the same on several machines leaves beside a file both changed."""

from collections.abc import Collection

# What stands between a file's stem and its suffix in such a copy: Syncthing's `.sync-conflict-<date>…`, the ` (…)` of
# Dropbox and Google Drive in any language, the ` 2` of iCloud and the Finder, and the `-<machine>` of OneDrive.
MARKS = (".sync-conflict-", " ", "-")


def copied_file(name: str, files: Collection[str]) -> str | None:
    """Which of files the file called name is such a copy of, None for any other name. A backup that Limn makes ends in
    `.bak` and is none."""
    for file in files:
        stem, dot, suffix = file.rpartition(".")
        end = dot + suffix
        if name != file and name.startswith(stem) and name.endswith(end) and name[len(stem) :].startswith(MARKS):
            return file
    return None
