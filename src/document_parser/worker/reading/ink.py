"""Engine that finds the marked options of a question by the ink in each one.

Each option is compared with the emptiest option of the same question, so paper, scanner and printed
border do not matter. That only works if the emptiest option is really empty: when all of them were
marked there is nothing to compare with, and the reading is a doubt.
"""

import asyncio
from collections.abc import Sequence

from PIL import Image

from ...kernel.constants import PointReason
from ...templates.engines import EngineReading, InkParams
from .engine import PointImage

_MIN_CONTRAST = 40
_DARKEST_PAPER = 100
# The printed border is at the edges, so the middle of an empty option is clean paper. A mark has to
# show in both measures: ink only at the edges may be the border of a page out of place.
_MAX_CENTER_INK = 0.05


class InkEngine:
    async def read(self, images: Sequence[PointImage], params: InkParams) -> EngineReading:
        return await asyncio.to_thread(_find_marks, images, params.threshold)


def _find_marks(images: Sequence[PointImage], threshold: float) -> EngineReading:
    paper = max(_median(item.image) for item in images)
    ink = [_ink_share(item.image, paper) for item in images]
    center = [_ink_share(_center(item.image), paper) for item in images]
    emptiest = min(range(len(images)), key=ink.__getitem__)
    excess = [share - ink[emptiest] for share in ink]
    marked = [item.name for item, extra in zip(images, excess, strict=True) if extra > threshold]

    warnings: list[PointReason] = []
    if paper < _DARKEST_PAPER or center[emptiest] > _MAX_CENTER_INK:
        warnings.append(PointReason.NO_EMPTY_OPTION)
    elif any(
        (extra > threshold) != (middle > _MAX_CENTER_INK)
        for extra, middle in zip(excess, center, strict=True)
    ):
        warnings.append(PointReason.UNCLEAR_MARK)
    # How far the closest option was from the threshold.
    confidence = min(min(abs(extra - threshold) for extra in excess) / threshold, 1.0)
    return EngineReading(marked, round(confidence, 2), warnings)


def _median(image: Image.Image) -> int:
    histogram = image.histogram()
    half, seen = sum(histogram) / 2, 0
    for value, count in enumerate(histogram):
        seen += count
        if seen >= half:
            return value
    return 0


def _ink_share(image: Image.Image, paper: int) -> float:
    histogram = image.histogram()
    return sum(histogram[: max(0, paper - _MIN_CONTRAST)]) / sum(histogram)


def _center(image: Image.Image) -> Image.Image:
    width, height = image.size
    return image.crop((width // 4, height // 4, width - width // 4, height - height // 4))
