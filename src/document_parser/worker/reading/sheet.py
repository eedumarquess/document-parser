"""Page of the document where the points of the template can be found."""

import math
from dataclasses import dataclass

from PIL import Image

from ...templates.template import Position
from .alignment import Placement

type Point = tuple[float, float]

_PAPER = 255
_A4_LENGTH = 297 / 25.4  # inches
_TOLERANCE = 2  # pixels; a position at the very edge of the page may round to the outside


@dataclass(frozen=True, slots=True)
class Sheet:
    image: Image.Image
    """In shades of gray."""
    placement: Placement | None = None
    """None when the template has no labels to align by: the positions are used as they are."""

    @property
    def resolution(self) -> float:
        """Pixels per inch, as if the page were an A4 sheet: a photo does not say its real one."""
        return max(self.image.size) / _A4_LENGTH

    def corners(self, position: Position) -> list[Point] | None:
        """In pixels, clockwise from the top left. None when part of it was left out of the scan."""
        width, height = self.image.size
        left, top, right, bottom = position.box
        fractions = ((left, top), (right, top), (right, bottom), (left, bottom))
        if self.placement is None:
            return [(x * width, y * height) for x, y in fractions]
        corners = [self.placement.locate(x, y) for x, y in fractions]
        inside = all(
            -_TOLERANCE <= x <= width + _TOLERANCE and -_TOLERANCE <= y <= height + _TOLERANCE
            for x, y in corners
        )
        return corners if inside else None

    def crop(self, position: Position, around: float = 0) -> tuple[Image.Image, int] | None:
        """Straight piece of the page, and how many pixels of it are outside the position on each side.

        around is the share of the height of the position to take on each side. None when part of the
        position was left out of the scan.
        """
        corners = self.corners(position)
        if corners is None:
            return None
        (left, top), (across_x, across_y), _, (down_x, down_y) = corners
        width, height = math.hypot(across_x - left, across_y - top), math.hypot(down_x - left, down_y - top)
        cos, sin = (across_x - left) / width, (across_y - top) / width
        margin = round(around * height)
        crop = self.image.transform(
            (max(1, round(width)) + 2 * margin, max(1, round(height)) + 2 * margin),
            Image.Transform.AFFINE,
            (cos, -sin, left - margin * (cos - sin), sin, cos, top - margin * (sin + cos)),
            Image.Resampling.BICUBIC,
            fillcolor=_PAPER,
        )
        return crop, margin
