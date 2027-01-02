"""Poppler's page geometry report for the exact PDF that is rendered or queried."""

import re
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from typing import Literal, TypeAlias

from limn.platform.tool_route import run_tool

Box: TypeAlias = tuple[float, float, float, float]  # left, bottom, right, top in PDF points
Turn: TypeAlias = Literal[0, 90, 180, 270]

# Page information follows arbitrary PDF metadata. Later, real page records override earlier namesakes.
_ROTATION = re.compile(rb"^Page +([0-9]{1,10}) rot:[ \t]+(-?\d+)[ \t]*\r?$", re.MULTILINE)
_MEDIA_BOX = re.compile(rb"^Page +([0-9]{1,10}) MediaBox:[ \t]+([^\r\n]+)", re.MULTILINE)
_CROP_BOX = re.compile(rb"^Page +([0-9]{1,10}) CropBox:[ \t]+([^\r\n]+)", re.MULTILINE)
_TURNS: Mapping[bytes | None, Turn] = {b"90": 90, b"180": 180, b"270": 270}


@dataclass(frozen=True)
class PageBoxes:
    """The whole paper of a page (its MediaBox), the part of it a viewer shows, and how far the page is turned
    clockwise to be shown. Neither box is turned."""

    paper: Box
    shown: Box
    turn: Turn

    @property
    def cropped(self) -> bool:
        """Whether a part of the paper is not shown."""
        return self.shown != self.paper


def page_report(pdf: Path, timeout: float) -> subprocess.CompletedProcess[bytes]:
    """Request all numbered page boxes and rotations; pdfinfo clamps the last page to the actual count."""
    return run_tool(["pdfinfo", "-f", "1", "-l", "2147483647", "-box", str(pdf)], timeout)


def _box(printed: bytes) -> Box | None:
    """The box pdfinfo printed as four numbers, or None when it is no box with a width and a height."""
    try:
        left, bottom, right, top = map(float, printed.split())
    except ValueError:
        return None
    width, height = right - left, top - bottom
    return (left, bottom, right, top) if isfinite(width) and isfinite(height) and width > 0 and height > 0 else None


def paper_areas(report: bytes) -> dict[int, float]:
    """The area of each page's whole paper in square points, by number: how large its image will be at the most. A page
    whose paper pdfinfo printed as no box is not in it."""
    boxes = {int(row[1]): _box(row[2]) for row in _MEDIA_BOX.finditer(report)}
    return {page: (box[2] - box[0]) * (box[3] - box[1]) for page, box in boxes.items() if box is not None}


def special_pages(report: bytes) -> dict[int, PageBoxes]:
    """The pages of a page_report that are shown turned or cropped, by number; most PDFs have none.

    A page shows its CropBox, which pdfinfo prints cut to the paper. One with no area there - it lies beside the paper,
    touches its edge or has no width - shows the whole paper, as pdf.js does."""
    turns = {int(row[1]): row[2] for row in _ROTATION.finditer(report)}
    crops = {int(row[1]): row[2] for row in _CROP_BOX.finditer(report)}
    found: dict[int, PageBoxes] = {}
    for row in _MEDIA_BOX.finditer(report):
        page = int(row[1])
        turn = _TURNS.get(turns.get(page), 0)
        crop = crops.get(page, row[2])
        if turn == 0 and crop == row[2]:
            continue
        paper = _box(row[2])
        if paper is None:
            continue
        boxes = PageBoxes(paper, _box(crop) or paper, turn)
        if boxes.turn or boxes.cropped:
            found[page] = boxes
    return found
