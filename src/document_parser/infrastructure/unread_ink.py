"""Finds lines of ink on a page where the OCR returned no word.

Tesseract may skip a faded, noisy or handwritten line without lowering the confidence of the rest.
This only looks for things shaped like letters side by side: rules, empty boxes and stamps are left out.
"""

import re
from collections.abc import Sequence
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

type Box = tuple[int, int, int, int]
"""left, top, width, height"""

# Every measure below is in pixels of the analysed image: an A4 page at 150 dpi.
_LONG_SIDE = 1754
_BACKGROUND_RADIUS = 15
_MIN_CONTRAST = 20
_WORD_MARGIN = 6
_GLYPH_HEIGHT = range(8, 61)
_GLYPH_WIDTH = range(3, 301)  # letters of a blurred or cursive word come out joined
_MIN_GLYPH_PIXELS = 20
_MIN_GLYPH_DENSITY = 0.2
_MIN_LINE_GLYPHS = 3
_MIN_LINE_WIDTH = 60
_MAX_LINE_HEIGHT = 80
_MAX_GLYPHS = 5000  # pure noise would otherwise take very long to group
_INK_RUN = re.compile(rb"\xff+")


def count_unread_lines(image_path: Path, read_words: Sequence[Box]) -> int:
    with Image.open(image_path) as original:
        gray = _to_gray(original)
    scale = _LONG_SIDE / max(gray.size)
    gray = gray.resize(
        (max(1, round(gray.width * scale)), max(1, round(gray.height * scale))), Image.Resampling.BILINEAR
    )
    # Ink is what is darker than its surroundings, so shadows and coloured paper do not count.
    background = gray.filter(ImageFilter.BoxBlur(_BACKGROUND_RADIUS))
    ink = ImageChops.subtract(background, gray).point(
        [0] * (_MIN_CONTRAST + 1) + [255] * (255 - _MIN_CONTRAST)
    )
    draw = ImageDraw.Draw(ink)
    for left, top, width, height in read_words:
        draw.rectangle(
            (
                left * scale - _WORD_MARGIN,
                top * scale - _WORD_MARGIN,
                (left + width) * scale + _WORD_MARGIN,
                (top + height) * scale + _WORD_MARGIN,
            ),
            fill=0,
        )
    return _count_lines(_glyphs(ink))


def _to_gray(image: Image.Image) -> Image.Image:
    if image.mode.startswith("I"):  # 16-bit: a plain conversion would turn it all white
        return image.point(lambda value: value * (1 / 256)).convert("L")
    if image.has_transparency_data:
        paper = Image.new("RGBA", image.size, "white")
        return Image.alpha_composite(paper, image.convert("RGBA")).convert("L")
    return image.convert("L")


def _glyphs(ink: Image.Image) -> list[Box]:
    """Connected blots of ink with the size and density of a letter or a word."""
    found: list[Box] = []
    for left, top, right, bottom, pixels in _components(ink):
        width, height = right - left, bottom - top
        if (
            width in _GLYPH_WIDTH
            and height in _GLYPH_HEIGHT
            and pixels >= _MIN_GLYPH_PIXELS
            and pixels / (width * height) >= _MIN_GLYPH_DENSITY
        ):
            found.append((left, top, width, height))
    return sorted(found)[:_MAX_GLYPHS]


def _components(ink: Image.Image) -> list[list[int]]:
    """[left, top, right, bottom, pixels] of each 8-connected component, joining horizontal runs."""
    width, height = ink.size
    data = ink.tobytes()
    parents: list[int] = []
    boxes: list[list[int]] = []

    def root(label: int) -> int:
        while parents[label] != label:
            parents[label] = parents[parents[label]]
            label = parents[label]
        return label

    def join(label: int, other: list[int]) -> None:
        box = boxes[label]
        boxes[label] = [
            min(box[0], other[0]),
            min(box[1], other[1]),
            max(box[2], other[2]),
            max(box[3], other[3]),
            box[4] + other[4],
        ]

    previous: list[tuple[int, int, int]] = []
    for row in range(height):
        current: list[tuple[int, int, int]] = []
        first = 0
        offset = row * width
        for run in _INK_RUN.finditer(data, offset, offset + width):
            start, end = run.start() - offset, run.end() - offset
            label = -1
            while first < len(previous) and previous[first][1] < start:
                first += 1
            index = first
            while index < len(previous) and previous[index][0] <= end:
                above = root(previous[index][2])
                if label == -1:
                    label = above
                elif above != label:
                    parents[above] = label
                    join(label, boxes[above])
                index += 1
            if label == -1:
                label = len(parents)
                parents.append(label)
                boxes.append([start, row, end, row + 1, end - start])
            else:
                join(label, [start, row, end, row + 1, end - start])
            current.append((start, end, label))
        previous = current
    return [box for label, box in enumerate(boxes) if parents[label] == label]


def _count_lines(glyphs: Sequence[Box]) -> int:
    """Groups glyphs, sorted from the left, that sit side by side."""
    lines: list[list[int]] = []  # [left, top, right, bottom, glyphs]
    for left, top, width, height in glyphs:
        right, bottom = left + width, top + height
        for line in lines:
            overlap = min(bottom, line[3]) - max(top, line[1])
            gap = left - line[2]
            if overlap >= 0.5 * min(height, line[3] - line[1]) and gap <= 1.5 * max(height, 14):
                line[:] = [line[0], min(line[1], top), max(line[2], right), max(line[3], bottom), line[4] + 1]
                break
        else:
            lines.append([left, top, right, bottom, 1])
    return sum(
        count >= _MIN_LINE_GLYPHS and right - left >= _MIN_LINE_WIDTH and bottom - top <= _MAX_LINE_HEIGHT
        for left, top, right, bottom, count in lines
    )
