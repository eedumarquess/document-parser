"""Page of the document where the points of the template can be found."""

from dataclasses import dataclass

from PIL import Image

from ...templates.template import Position
from .alignment import Placement

_PAPER = 255
_TOLERANCE = 2  # pixels; a position at the very edge of the page may round to the outside


@dataclass(frozen=True, slots=True)
class Sheet:
    image: Image.Image
    """In shades of gray."""
    placement: Placement | None = None
    """None when the template has no labels to align by: the positions are used as they are."""

    def crop(self, position: Position) -> Image.Image | None:
        """Straight piece of the page. None when part of it was left out of the scan."""
        width, height = self.image.size
        left, top, right, bottom = position.box
        if self.placement is None:
            x, y = round(left * width), round(top * height)
            return self.image.crop(
                (x, y, max(x + 1, round(right * width)), max(y + 1, round(bottom * height)))
            )
        corners = [self.placement.locate(x, y) for x, y in ((left, top), (right, top), (left, bottom))]
        corners.append(self.placement.locate(right, bottom))
        if not all(
            -_TOLERANCE <= x <= width + _TOLERANCE and -_TOLERANCE <= y <= height + _TOLERANCE
            for x, y in corners
        ):
            return None
        turn = self.placement.turn
        scale = abs(turn)
        size = (
            max(1, round((right - left) * width * scale)),
            max(1, round((bottom - top) * height * scale)),
        )
        cos, sin = turn.real / scale, turn.imag / scale
        return self.image.transform(
            size,
            Image.Transform.AFFINE,
            (cos, -sin, corners[0][0], sin, cos, corners[0][1]),
            Image.Resampling.BICUBIC,
            fillcolor=_PAPER,
        )
