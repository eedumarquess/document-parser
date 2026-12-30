"""Contract of every engine: the images of one point and its parameters in, a reading out."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from PIL import Image

from ...templates.engines import EngineReading, InkParams


@dataclass(frozen=True, slots=True)
class PointImage:
    """Piece of the page, in shades of gray. A question has one per option, named by its value."""

    name: str
    image: Image.Image
    margin: int = 0
    """Pixels on each side of the image that are outside the point."""


class ReadingEngine(Protocol):
    async def read(self, images: Sequence[PointImage], params: InkParams) -> EngineReading: ...
