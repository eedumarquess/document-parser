"""Cleaning of a page, when the template asks for it: takes away the specks of the scanner (ADR 0004).

It helps some documents and harms others, because the thinnest lines go away too.
"""

import asyncio
import io
from collections.abc import Sequence

from PIL import Image, ImageFilter

from ...infrastructure.images import to_gray
from ...kernel.constants import PointReason
from ...kernel.records import PointReading
from ...templates.engines import CleanParams
from ...templates.template import FieldDefinition, PointDefinition
from ..extraction.page_reader import PageCleaner


def page_cleaner(steps: Sequence[CleanParams]) -> PageCleaner | None:
    """Cleans the PNG of a page. None when there is nothing to do."""
    if not steps:
        return None

    async def clean(png: bytes) -> bytes:
        return await asyncio.to_thread(_clean_png, png, steps)

    return clean


async def clean_image(image: Image.Image, steps: Sequence[CleanParams]) -> Image.Image:
    return await asyncio.to_thread(_clean, image, steps) if steps else image


def doubt_changed_answer(point: PointDefinition, answer: PointReading, scanned: PointReading) -> PointReading:
    """The cleaning may solve a doubt, but never changes an answer nor turns a weak mark into a blank.

    It cannot tell a thin pencil, or a comma, from a speck, so the answer that only it gives is a doubt.

    scanned is the same point, read on the page as it came.
    """
    if answer.status != "CERTAIN":
        return answer
    if isinstance(point, FieldDefinition):
        return _doubt_changed_text(answer, scanned)
    marked, marked_before = _marks(answer), _marks(scanned)
    if scanned.status == "CERTAIN":
        confirmed = marked == marked_before
    else:
        confirmed = bool(marked) and marked_before <= marked
    if confirmed:
        return answer
    return answer.evolve(
        status="DOUBTFUL",
        blank=False,
        value=None,
        candidates=[option.value for option in point.options if option.value in marked | marked_before]
        or None,
        warnings=[PointReason.UNCLEAR_MARK],
        reason=PointReason.UNCLEAR_MARK,
    )


def _doubt_changed_text(answer: PointReading, scanned: PointReading) -> PointReading:
    """Both pages have to give the same value, even when the scanned one alone would be a doubt."""
    if (answer.value, answer.blank) == (scanned.value, scanned.blank):
        return answer
    shown = scanned if answer.blank else answer  # what the cleaning erased is worth more than a blank
    if shown.status != "CERTAIN":
        return shown
    return shown.evolve(
        status="DOUBTFUL", warnings=[PointReason.LOW_CONFIDENCE], reason=PointReason.LOW_CONFIDENCE
    )


def _marks(answer: PointReading) -> set[str]:
    if answer.value is None:
        return set(answer.candidates or ())
    return set(answer.value) if isinstance(answer.value, list) else {str(answer.value)}


def _clean(image: Image.Image, steps: Sequence[CleanParams]) -> Image.Image:
    for step in steps:
        image = image.filter(ImageFilter.MedianFilter(step.size))
    return image


def _clean_png(png: bytes, steps: Sequence[CleanParams]) -> bytes:
    with Image.open(io.BytesIO(png)) as page:
        dpi = page.info.get("dpi")
        gray = to_gray(page)
    output = io.BytesIO()
    # Tesseract uses the resolution to know the size of the letters.
    _clean(gray, steps).save(output, "PNG", compress_level=1, **({"dpi": dpi} if dpi else {}))
    return output.getvalue()
