"""Page rendering and OCR. PDFs and images go through Tesseract; the rest is read as marked-up text."""

import re

from ...infrastructure.images import to_upright_png
from ...infrastructure.native_tools import PopplerPdfTools, TesseractOcrTools
from ...kernel.constants import DEFAULT_PAGE_DPI
from .model import OcrText, RenderedPage

PDF_MIME_TYPE = "application/pdf"
IMAGE_MIME_TYPES = ("image/jpeg", "image/png")


class DocumentPageRenderer:
    def __init__(self, pdf_tools: PopplerPdfTools | None = None) -> None:
        self._pdf_tools = pdf_tools or PopplerPdfTools()

    async def render(
        self, mime_type: str, original: bytes, page_count: int, dpi: int = DEFAULT_PAGE_DPI
    ) -> list[RenderedPage]:
        if mime_type == PDF_MIME_TYPE:
            images = await self._pdf_tools.render_pages(original, dpi)
            return [
                RenderedPage(number, image=image, rendered_from="native-pdf-page-renderer")
                for number, image in enumerate(images, start=1)
            ]
        if mime_type in IMAGE_MIME_TYPES:
            return [
                RenderedPage(1, image=await to_upright_png(original), rendered_from="image-page-renderer")
            ]
        return split_text_pages(original, page_count)


def split_text_pages(original: bytes, page_count: int) -> list[RenderedPage]:
    """Splits at [[PAGE_BREAK]] or form feed, with at least page_count pages."""
    chunks = re.split(r"\[\[PAGE_BREAK\]\]|\f", original.decode("utf-8", errors="replace"))
    chunks += [""] * (page_count - len(chunks))
    return [RenderedPage(number, source_text=chunk.strip()) for number, chunk in enumerate(chunks, start=1)]


class DocumentOcrEngine:
    def __init__(self, ocr_tools: TesseractOcrTools | None = None) -> None:
        self._ocr_tools = ocr_tools or TesseractOcrTools()

    async def extract(self, page: RenderedPage) -> OcrText:
        if page.image is None:
            return read_marked_text(page.source_text)
        recognized = await self._ocr_tools.recognize(page.image)
        return OcrText(
            recognized.text,
            recognized.confidence_score,
            recognized.raw_payload,
            recognized.words,
            recognized.unread_lines,
        )


def read_marked_text(source_text: str) -> OcrText:
    """Deterministic OCR for text sources, with markers that simulate each reading problem."""
    text = "" if "[[OCR_EMPTY]]" in source_text else source_text.strip()
    if not text:
        confidence = 0.12
    elif "[[LOW_CONFIDENCE]]" in text:
        confidence = 0.34
    elif re.search(r"\[\[(HANDWRITING|AMBIGUOUS_CHECKBOX|CRITICAL_MISSING):", text):
        confidence = 0.58
    else:
        confidence = 0.94
    if "[[ILLEGIBLE]]" in source_text:
        confidence = min(confidence, 0.62)
    return OcrText(
        text,
        confidence,
        {
            "provider": "deterministic-ocr",
            "markerCount": source_text.count("[["),
            "rawTextLength": len(text),
        },
    )
