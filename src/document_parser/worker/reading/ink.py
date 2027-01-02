"""Engine that finds the marked options of a question by the ink inside and around each one.

An X, a tick, a line or a scribble leave ink inside the square. A circle may leave the inside clean,
but it leaves ink on the four sides, which the printed lines around the squares do not. The border
itself is ignored. Whatever is between clean and marked is a doubt.
"""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass

from PIL import Image

from ...kernel.constants import PointReason
from ...templates.engines import EngineReading, InkParams
from .engine import PointImage

# How much darker than the paper, from 0 to 255.
_INK = 60
_FAINT_INK = 40  # a weak pencil, but also shadows and folds: enough for a doubt, not for a mark
DARKEST_PAPER = 100
_PAPER_SHARE = 0.25  # a scribble may cover most of the image, but some paper is always left

_BORDER = 0.2  # share of the height, on each side, that the printed border may take
_MIDDLE = 0.3
_CLEAN = 0.75  # up to this share of the threshold, there is no mark
_CLEAN_MIDDLE = 0.05
_CIRCLE = 0.17  # share of each side with ink close to it
_CLEAN_CIRCLE = 0.1


class InkEngine:
    async def read(self, images: Sequence[PointImage], params: InkParams) -> EngineReading:
        return await asyncio.to_thread(find_marks, images, params)


@dataclass(frozen=True, slots=True)
class _Mark:
    strength: float
    """1 is just enough for a mark, up to _CLEAN is nothing."""
    circled: bool = False
    """The mark is around the square, and the middle of it is clean."""


def find_marks(images: Sequence[PointImage], params: InkParams) -> EngineReading:
    papers = [paper_shade(item.image) for item in images]
    marks = [_mark(item, paper, params) for item, paper in zip(images, papers, strict=True)]
    marked = [mark for mark in marks if mark.strength >= 1]

    warnings: list[PointReason] = []
    if min(papers) < DARKEST_PAPER or len(marked) == len(images):
        warnings.append(PointReason.NO_EMPTY_OPTION)
    elif (
        any(_CLEAN < mark.strength < 1 for mark in marks)
        # A circle often enters the square next to it, which then looks marked too.
        or len({mark.circled for mark in marked}) > 1
    ):
        warnings.append(PointReason.UNCLEAR_MARK)
    confidence = min(min(abs(mark.strength - 1) for mark in marks), 1.0)
    return EngineReading(
        [item.name for item, mark in zip(images, marks, strict=True) if mark.strength >= 1],
        round(confidence, 2),
        warnings,
    )


def _mark(item: PointImage, paper: int, params: InkParams) -> _Mark:
    inside = _share(_inner(item, _BORDER), paper - _INK) / params.threshold
    circle = _circle(item, paper - _INK, params.around)
    middle = _share(_inner(item, _MIDDLE), paper - _FAINT_INK)
    strength = max(inside, circle)
    if strength <= _CLEAN and middle > _CLEAN_MIDDLE:
        strength = (_CLEAN + 1) / 2
    return _Mark(strength, circled=circle >= 1 and middle <= 2 * _CLEAN_MIDDLE)


def _inner(item: PointImage, skipped: float) -> Image.Image:
    """The square without this share of its height on each side."""
    width, height = item.image.size
    skip = item.margin + max(1, round((height - 2 * item.margin) * skipped))
    return item.image.crop((skip, skip, max(skip + 1, width - skip), max(skip + 1, height - skip)))


def _circle(item: PointImage, darkest: int, around: float) -> float:
    """Strength of a circle, from the side with the least ink: it reaches all four."""
    width, height = item.image.size
    reach = min(item.margin, round((height - 2 * item.margin) * around))
    if reach < 2:
        return 0.0
    ink = _ink(item.image, darkest)
    start, right, bottom = item.margin, width - item.margin, height - item.margin
    # One pixel away from the square, because the border is never perfectly in place.
    covered = min(
        _covered(ink.crop((start, start - reach, right, start - 1)), axis=0),
        _covered(ink.crop((start, bottom + 1, right, bottom + reach)), axis=0),
        _covered(ink.crop((start - reach, start, start - 1, bottom)), axis=1),
        _covered(ink.crop((right + 1, start, right + reach, bottom)), axis=1),
    )
    return covered / _CIRCLE if covered >= _CIRCLE else min(covered / _CLEAN_CIRCLE * _CLEAN, 0.99)


def _covered(band: Image.Image, axis: int) -> float:
    """Share of the length of the band with ink somewhere across it."""
    projection = band.getprojection()[axis]
    return sum(projection) / len(projection)


def _share(image: Image.Image, darkest: int) -> float:
    histogram = image.histogram()
    return sum(histogram[: max(0, darkest)]) / sum(histogram)


def _ink(image: Image.Image, darkest: int) -> Image.Image:
    return image.point(lambda value: 255 if value < darkest else 0)


def paper_shade(image: Image.Image) -> int:
    """Shade of the paper: the lightest part of the image, without the noise at the very top."""
    histogram = image.histogram()
    left, seen = sum(histogram) * _PAPER_SHARE, 0
    for value in range(255, -1, -1):
        seen += histogram[value]
        if seen >= left:
            return value
    return 0
