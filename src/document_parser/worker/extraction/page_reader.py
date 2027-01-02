"""First step of every reading: render the pages and run the OCR."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace

from ...kernel.constants import DEFAULT_PAGE_DPI
from ...kernel.records import ArtifactReference
from ..context import ProcessingContext
from .artifacts import ocr_artifact, render_artifact
from .model import OcrEngine, PageExtraction, PageRenderer, RenderedPage
from .text import normalize_ocr_text

type PageCleaner = Callable[[bytes], Awaitable[bytes]]
"""Receives and returns the PNG of a page."""


@dataclass(frozen=True, slots=True)
class PageReader:
    renderer: PageRenderer
    ocr: OcrEngine

    async def read(
        self,
        context: ProcessingContext,
        original: bytes,
        *,
        dpi: int = DEFAULT_PAGE_DPI,
        clean: PageCleaner | None = None,
    ) -> list[PageExtraction]:
        document = context.document
        pages: list[PageExtraction] = []
        for page in await self.renderer.render(document.mime_type, original, document.page_count, dpi):
            pages.append(await extract_page(page, self.ocr, clean))
        return pages


async def extract_page(
    page: RenderedPage, engine: OcrEngine, clean: PageCleaner | None = None
) -> PageExtraction:
    cleaned = None if clean is None or page.image is None else await clean(page.image)
    ocr = await engine.extract(page if cleaned is None else replace(page, image=cleaned))
    text = normalize_ocr_text(ocr.text)
    return PageExtraction(page, ocr, text, cleaned)


def page_artifacts(job_id: str, pages: Sequence[PageExtraction]) -> list[ArtifactReference]:
    return [
        *(render_artifact(job_id, page) for page in pages),
        *(ocr_artifact(job_id, page) for page in pages),
    ]
