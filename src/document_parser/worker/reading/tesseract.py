"""Engine that reads the text written in a field, with Tesseract."""

import asyncio
import io
from collections.abc import Sequence
from typing import Protocol

from ...infrastructure.native_tools import RecognizedWord
from ...kernel.constants import PointReason
from ...templates.engines import EngineReading, TesseractParams
from .engine import PointImage
from .writing import Writing, find_writing

_SURE = 0.9
"""Every word has to be at least this certain. Measured: small print with a wrong letter gets up to 0.9."""


class PointOcr(Protocol):
    async def recognize(self, image: bytes, params: TesseractParams) -> tuple[RecognizedWord, ...]: ...


class TesseractEngine:
    def __init__(self, ocr: PointOcr) -> None:
        self._ocr = ocr

    async def read(self, images: Sequence[PointImage], params: TesseractParams) -> EngineReading:
        [field] = images
        writing, png = await asyncio.to_thread(_prepare, field)
        if writing is None:
            return EngineReading([], 1)
        words = () if png is None else await self._ocr.recognize(png, params)
        text = " ".join(word.text for word in words)
        if not any(character.isalnum() for character in text):  # a lone dash may be a line of the form
            return EngineReading([], 0, [PointReason.ILLEGIBLE])
        confidence = min(word.confidence for word in words)
        sure = confidence >= _SURE and writing.complete
        return EngineReading([text], confidence, [] if sure else [PointReason.LOW_CONFIDENCE])


def _prepare(field: PointImage) -> tuple[Writing | None, bytes | None]:
    writing = find_writing(field)
    if writing is None or writing.image is None:
        return writing, None
    output = io.BytesIO()
    writing.image.save(output, "PNG")
    return writing, output.getvalue()
