"""One page with every question of the template outlined and named."""

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from PIL import Image, ImageDraw, ImageFont

from ..templates.template import QuestionDefinition
from ..worker.reading.sheet import Point, Sheet

type Box = tuple[float, float, float, float]

_COLORS = ("#c62828", "#1565c0", "#2e7d32", "#6a1b9a", "#d84315", "#00695c", "#ad1457", "#4527a0")
_NOTICE_COLOR = "#b71c1c"
_FONT_SHARE = 0.009  # of the height of the page
_MIN_FONT_SIZE = 12
_MAX_NAME_LENGTH = 40
_DASHES = str.maketrans("–—−", "---")


@dataclass(frozen=True, slots=True)
class _Tag:
    text: str
    color: str
    target: Box


def draw_questions(
    sheet: Sheet, questions: Sequence[QuestionDefinition], page_number: int, notice: str | None = None
) -> Image.Image:
    """The inside of each option stays as it is: that is what has to be checked.

    An option that is not on the scanned page is left out. The notice goes at the top of the page.
    """
    image = sheet.image.convert("RGB")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(max(_MIN_FONT_SIZE, round(image.height * _FONT_SHARE)))
    line = max(2, image.width // 600)
    questions_drawn: list[_Tag] = []
    options_drawn: list[_Tag] = []
    for index, question in enumerate(questions):
        color = _COLORS[index % len(_COLORS)]
        boxes = []
        for option in question.options:
            if option.position.page != page_number or (corners := sheet.corners(option.position)) is None:
                continue
            draw.polygon(corners, outline=color, width=line)
            boxes.append(_around(corners))
            options_drawn.append(_Tag(option.value, color, boxes[-1]))
        if boxes:
            frame = _around([corner for box in boxes for corner in (box[:2], box[2:])], margin=3 * line)
            draw.rectangle(frame, outline=color)
            questions_drawn.append(_Tag(question.key, color, frame))

    taken = [tag.target for tag in options_drawn]
    if notice is not None:
        taken.append(
            _write(draw, _Tag(notice, _NOTICE_COLOR, (0, 0, 0, 0)), font, image.size, [], filled=True)
        )
    for tag in questions_drawn:
        taken.append(_write(draw, tag, font, image.size, taken, filled=True))
    for tag in options_drawn:
        taken.append(_write(draw, tag, font, image.size, taken, filled=False))
    return image


def _around(points: Sequence[Point], margin: int = 0) -> Box:
    across, down = [x for x, _ in points], [y for _, y in points]
    return min(across) - margin, min(down) - margin, max(across) + margin, max(down) + margin


def _write(
    draw: ImageDraw.ImageDraw,
    tag: _Tag,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    size: tuple[int, int],
    taken: Sequence[Box],
    *,
    filled: bool,
) -> Box:
    """Goes beside the target, on the first side where it covers no option and no other name."""
    text = _printable(tag.text)
    text_box = draw.textbbox((0, 0), text, font=font)
    width, height = text_box[2] + 4, text_box[3] + 4
    left, top, right, bottom = tag.target
    places = [
        (min(max(x, 0), max(size[0] - width, 0)), min(max(y, 0), max(size[1] - height, 0)))
        for x, y in (
            (left, top - height),
            (left, bottom),
            (right - width, top - height),
            (right - width, bottom),
            (left - width, top),
            (right, top),
        )
    ]
    boxes: list[Box] = [(x, y, x + width, y + height) for x, y in places]
    box = next((box for box in boxes if not any(_overlap(box, other) for other in taken)), boxes[0])
    draw.rectangle(box, fill=tag.color if filled else "white", outline=tag.color)
    draw.text((box[0] + 2, box[1] + 1), text, font=font, fill="white" if filled else tag.color)
    return box


def _overlap(one: Box, other: Box) -> bool:
    return one[0] < other[2] and other[0] < one[2] and one[1] < other[3] and other[1] < one[3]


def _printable(text: str) -> str:
    """The font that comes with Pillow, the only one sure to be there, has no accents."""
    if len(text) > _MAX_NAME_LENGTH:
        text = f"{text[: _MAX_NAME_LENGTH - 3]}..."
    letters = unicodedata.normalize("NFKD", text.translate(_DASHES))
    plain = "".join(letter for letter in letters if not unicodedata.combining(letter))
    return plain.encode("ascii", "replace").decode("ascii")
