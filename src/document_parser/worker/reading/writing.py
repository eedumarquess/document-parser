"""Separates what is written in a field from the paper, the printed lines and the dirt of the scan.

Tesseract invents characters in paper noise and in empty space, so it only gets the writing. And only
here it is known that a field is blank: not finding a word does not mean that nothing is written.
"""

from dataclasses import dataclass

from PIL import Image, ImageFilter, ImageOps

from ...infrastructure.unread_ink import find_components
from .engine import PointImage
from .ink import DARKEST_PAPER, paper_shade

# Every measure in pixels is for a page at this resolution, and grows with the page.
_RESOLUTION = 150
_OCR_RESOLUTION = 450  # small print needs to be enlarged for Tesseract

# How much darker than the paper, from 0 to 255.
_INK = 40
# A weak pencil, but also a fold: enough for the field not to be blank.
_FAINT_INK = 25
_SMOOTH_FAINT_INK = 20  # smoothing joins the pieces of a stroke that the noise broke
_LINE_INK = 8  # a line at the edge of the field is mostly outside of it, so it looks weak

_MIN_STROKE = 8  # pixels of ink. Less than that is dirt
_MIN_FAINT_STROKE = 16

_EDGE = 0.2  # share of the height, on each side, where a printed line may enter the field
_LINE_LENGTH = 0.75  # share of the width with ink. The gaps between letters do not let a text reach it
_LINE_SHAPE = 3  # a field less wide than this, in heights, may have a letter as wide as a line
_TALL_LINE_LENGTH = 0.9  # share of the height, with the margins: a letter does not leave the field

_AROUND = 8  # without room for it, a minus sign passes for dirt and the number changes
_PADDING = 10

type _Box = tuple[int, int, int, int]
"""left, top, right, bottom"""


@dataclass(frozen=True, slots=True)
class Writing:
    image: Image.Image | None
    """Ready for the OCR. None when there is something there, but too weak to be read."""
    complete: bool
    """False when part of the writing is outside the field, or too weak to be in the image."""


def find_writing(item: PointImage) -> Writing | None:
    """None when the paper is clean."""
    scale = item.resolution / _RESOLUTION
    width, height = item.image.size
    inside = (item.margin, item.margin, width - item.margin, height - item.margin)
    field = item.image.crop(inside)
    paper = paper_shade(field)
    if paper < DARKEST_PAPER:
        return Writing(None, complete=False)
    field = _without_lines(item.image, inside, paper)

    smooth = field.filter(ImageFilter.GaussianBlur(scale))
    faint = [
        *_strokes(smooth, paper - _SMOOTH_FAINT_INK, _MIN_FAINT_STROKE * scale**2),
        *_strokes(field, paper - _FAINT_INK, _MIN_FAINT_STROKE * scale**2),
    ]
    if not faint:
        return None
    strokes = _strokes(field, paper - _INK, _MIN_STROKE * scale**2)
    if not strokes:
        return Writing(None, complete=False)

    around = round(_AROUND * scale)
    lefts, tops, rights, bottoms = zip(*strokes, strict=True)
    written = (
        max(0, min(lefts) - around),
        max(0, min(tops) - around),
        min(field.width, max(rights) + around),
        min(field.height, max(bottoms) + around),
    )
    complete = all(_overlap(stroke, written) for stroke in faint) and not _is_cut(
        item.image, field, item.margin, paper - _INK
    )
    return Writing(_for_ocr(field.crop(written), paper, _OCR_RESOLUTION / item.resolution), complete)


def _without_lines(image: Image.Image, inside: _Box, paper: int) -> Image.Image:
    """The field, with paper in the place of the lines of the form that run along its edges."""
    left, top, right, _ = inside
    field = image.crop(inside)
    width, height = field.size
    edge = max(2, round(height * _EDGE))
    dark = _darker(image, paper - _LINE_INK)
    if width >= _LINE_SHAPE * height:
        for row in {*range(min(edge, height)), *range(max(0, height - edge), height)}:
            if _covered(dark.crop((left, top + row, right, top + row + 1))) >= _LINE_LENGTH:
                field.paste(paper, (0, row, width, row + 1))
    for column in {*range(min(edge, width)), *range(max(0, width - edge), width)}:
        if _covered(dark.crop((left + column, 0, left + column + 1, image.height))) >= _TALL_LINE_LENGTH:
            field.paste(paper, (column, 0, column + 1, height))
    return field


def _is_cut(image: Image.Image, field: Image.Image, margin: int, darkest: int) -> bool:
    """Something crosses the left or the right edge: the value does not fit in the field."""
    if margin == 0:
        return False
    outside, within = _darker(image, darkest), _darker(field, darkest)
    bottom = margin + field.height
    edges = (
        (outside.crop((margin - 1, margin, margin, bottom)), within.crop((0, 0, 1, field.height))),
        (
            outside.crop((margin + field.width, margin, margin + field.width + 1, bottom)),
            within.crop((field.width - 1, 0, field.width, field.height)),
        ),
    )
    return any(
        one and other for out, in_ in edges for one, other in zip(out.tobytes(), in_.tobytes(), strict=True)
    )


def _for_ocr(writing: Image.Image, paper: int, zoom: float) -> Image.Image:
    """Enlarged, dark on a white background."""
    size = (max(1, round(writing.width * zoom)), max(1, round(writing.height * zoom)))
    enlarged = writing.resize(size, Image.Resampling.LANCZOS)
    lightest = paper - _INK
    darkest = min(lightest - 1, next(value for value, count in enumerate(enlarged.histogram()) if count))
    stretched = enlarged.point(
        lambda value: 255 if value >= lightest else max(0, (value - darkest) * 255 // (lightest - darkest))
    )
    return ImageOps.expand(stretched, round(_PADDING * _OCR_RESOLUTION / _RESOLUTION), 255)


def _strokes(image: Image.Image, darkest: int, min_pixels: float) -> list[_Box]:
    return [
        (left, top, right, bottom)
        for left, top, right, bottom, pixels in find_components(_darker(image, darkest))
        if pixels >= min_pixels
    ]


def _darker(image: Image.Image, darkest: int) -> Image.Image:
    return image.point(lambda value: 255 if value < darkest else 0)


def _covered(line: Image.Image) -> float:
    return line.histogram()[255] / (line.width * line.height)


def _overlap(one: _Box, other: _Box) -> bool:
    return one[0] < other[2] and other[0] < one[2] and one[1] < other[3] and other[1] < one[3]
