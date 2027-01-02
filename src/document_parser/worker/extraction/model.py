"""Values that travel through the extraction pipeline, and the ports it needs."""

from dataclasses import dataclass
from typing import Protocol

from ...infrastructure.native_tools import RecognizedWord
from ...kernel.constants import DEFAULT_PAGE_DPI
from ...kernel.records import Metadata
from .text import ILLEGIBLE


@dataclass(frozen=True, slots=True)
class RenderedPage:
    page_number: int
    source_text: str = ""
    image: bytes | None = None
    """PNG of the page; text sources have none."""
    mime_type: str = "image/png"
    rendered_from: str = "default-page-renderer"


@dataclass(frozen=True, slots=True)
class OcrText:
    text: str
    confidence: float
    raw_payload: Metadata
    words: tuple[RecognizedWord, ...] | None = None
    """None for text sources, where nothing is measured."""
    unread_lines: int = 0


@dataclass(frozen=True, slots=True)
class PageExtraction:
    page: RenderedPage
    ocr: OcrText
    normalized_text: str
    cleaned: bytes | None = None
    """What the OCR read, when the template cleans the page before it. The page stays as it came."""

    @property
    def image_read(self) -> bytes | None:
        return self.cleaned or self.page.image

    @property
    def number(self) -> int:
        return self.page.page_number

    @property
    def is_blank(self) -> bool:
        return not self.ocr.text.strip()

    @property
    def text(self) -> str:
        """What the OCR could not read stays as [ilegivel]."""
        return ILLEGIBLE if self.is_blank else self.normalized_text


class PageRenderer(Protocol):
    async def render(
        self, mime_type: str, original: bytes, page_count: int, dpi: int = DEFAULT_PAGE_DPI
    ) -> list[RenderedPage]:
        """dpi is for the formats without a resolution of their own."""
        ...


class OcrEngine(Protocol):
    async def extract(self, page: RenderedPage) -> OcrText: ...
