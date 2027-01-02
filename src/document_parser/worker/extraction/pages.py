"""Page rendering and OCR of PDFs and images."""

from ...infrastructure.images import to_upright_png
from ...infrastructure.native_tools import PopplerPdfTools, TesseractOcrTools
from ...kernel.constants import DEFAULT_PAGE_DPI
from ...kernel.errors import FatalFailureError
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
        raise FatalFailureError("Unsupported MIME type", {"mimeType": mime_type})


class DocumentOcrEngine:
    def __init__(self, ocr_tools: TesseractOcrTools | None = None) -> None:
        self._ocr_tools = ocr_tools or TesseractOcrTools()

    async def extract(self, page: RenderedPage) -> OcrText:
        if page.image is None:
            raise FatalFailureError("Page without image", {"pageNumber": page.page_number})
        recognized = await self._ocr_tools.recognize(page.image)
        return OcrText(
            recognized.text,
            recognized.confidence_score,
            recognized.raw_payload,
            recognized.words,
            recognized.unread_lines,
        )
