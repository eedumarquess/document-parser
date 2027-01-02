"""First step of every reading: render the pages and run the OCR. Each stage has a span and a metric."""

import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace

from ...kernel.constants import DEFAULT_PAGE_DPI
from ...kernel.observability import Observability, elapsed_ms
from ...kernel.records import ArtifactReference
from ..context import ProcessingContext
from .artifacts import ocr_artifact, render_artifact
from .heuristics import detect_findings
from .model import OcrEngine, PageExtraction, PageRenderer, RenderedPage
from .text import normalize_ocr_text

type PageCleaner = Callable[[bytes], Awaitable[bytes]]
"""Receives and returns the PNG of a page."""


@asynccontextmanager
async def observed_stage(
    observability: Observability, context: ProcessingContext, operation: str
) -> AsyncIterator[None]:
    started = time.monotonic()
    tags = context.tags(operation)
    async with observability.tracing.span(context.trace_id, f"worker.{operation}", {**tags}):
        try:
            yield
        finally:
            await observability.metrics.record_histogram(
                f"worker.{operation}.duration_ms",
                elapsed_ms(started),
                trace_id=context.trace_id,
                tags=tags,
            )


@dataclass(frozen=True, slots=True)
class PageReader:
    renderer: PageRenderer
    ocr: OcrEngine
    observability: Observability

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
        async with observed_stage(self.observability, context, "page_extraction"):
            for page in await self.renderer.render(document.mime_type, original, document.page_count, dpi):
                pages.append(await extract_page(page, self.ocr, clean))
        return pages


async def extract_page(
    page: RenderedPage, engine: OcrEngine, clean: PageCleaner | None = None
) -> PageExtraction:
    cleaned = None if clean is None or page.image is None else await clean(page.image)
    ocr = await engine.extract(page if cleaned is None else replace(page, image=cleaned))
    text = normalize_ocr_text(ocr.text)
    return PageExtraction(page, ocr, text, detect_findings(page.page_number, text), cleaned)


def page_artifacts(job_id: str, pages: Sequence[PageExtraction]) -> list[ArtifactReference]:
    return [
        *(render_artifact(job_id, page) for page in pages),
        *(ocr_artifact(job_id, page) for page in pages),
    ]


def estimated_latency_ms(pages: int, fallbacks: int, artifacts: int) -> int:
    """Estimate, not a measurement: the real durations are in the metrics."""
    return pages * 320 + fallbacks * 880 + artifacts * 20
