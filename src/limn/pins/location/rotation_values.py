"""Coordinate frames for PDF page rotation, the page's crop box and the body box turned by pdflscape."""

from dataclasses import dataclass
from typing import Literal, TypeAlias

Angle: TypeAlias = Literal[0, 90, 180, 270]
Rect: TypeAlias = tuple[float, float, float, float]  # left, top, width, height


@dataclass(frozen=True)
class PageFrame:
    """An upright line coordinate system, translated and then turned clockwise onto the displayed page."""

    width: float
    height: float
    rotation: Angle = 0
    dx: float = 0
    dy: float = 0

    def display(self, rect: Rect) -> Rect:
        """Project a rectangle already translated into this frame onto the displayed page."""
        x, y, w, h = rect
        if self.rotation == 90:
            return self.height - y - h, x, h, w
        if self.rotation == 180:
            return self.width - x - w, self.height - y - h, w, h
        if self.rotation == 270:
            return y, self.width - x - w, h, w
        return rect

    def source_point(self, x: float, y: float) -> tuple[float, float]:
        """Undo the page turn and translation for one displayed sample."""
        if self.rotation == 90:
            x, y = y, self.height - x
        elif self.rotation == 180:
            x, y = self.width - x, self.height - y
        elif self.rotation == 270:
            x, y = self.width - y, x
        return x - self.dx, y - self.dy


@dataclass(frozen=True)
class TurnedPage:
    """The ordinary page frame, and the raw SyncTeX body of a pdflscape page if present. cut is how far the left and
    top edges of the displayed page lie inside those of its whole paper, as displayed: (0, 0) unless the page has a
    CropBox smaller than its MediaBox."""

    paper: PageFrame
    body: Rect | None = None
    cut: tuple[float, float] = (0, 0)

    @property
    def shown_size(self) -> tuple[float, float]:
        """The width and height of the page as displayed."""
        paper = self.paper
        return (paper.height, paper.width) if paper.rotation in (90, 270) else (paper.width, paper.height)

    def frame(self, x: float, y: float) -> PageFrame:
        """Choose the frame at a raw SyncTeX point, leaving the header/footer in the paper frame."""
        if self.body is not None:
            left, top, w, h = self.body
            if left <= x <= left + w and top <= y <= top + h:
                return self.body_frame()
        return self.paper

    def body_frame(self) -> PageFrame:
        """The two opposite quarter turns cancel around different origins, leaving a translation."""
        assert self.body is not None
        px, top, _, h = self.body
        py = top + h
        paper = self.paper
        return PageFrame(paper.height, paper.width, 0, paper.height - paper.dy - py - px, px - py + paper.dx)

    def source_rect(self, x0: float, y0: float, x1: float, y1: float) -> Rect:
        """Undo the turn of the selected block before sampling its lines. A glyph may overhang its box."""
        frame = self.paper
        if self.body is not None:
            body_frame = self.body_frame()
            sx, sy = body_frame.source_point((x0 + x1) / 2, (y0 + y1) / 2)
            left, top, w, h = self.body
            if left <= sx <= left + w and top <= sy <= top + h:
                frame = body_frame
        ax, ay = frame.source_point(x0, y0)
        bx, by = frame.source_point(x1, y1)
        return min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)
