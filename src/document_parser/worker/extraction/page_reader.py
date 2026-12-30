"""First step of every reading: render the pages and run the OCR. Each stage has a span and a metric."""

import time
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass

from ...kernel.observability import Observability, elapsed_ms
from ...kernel.records import ArtifactReference
from ..context import ProcessingContext
from .artifacts import ocr_artifact, render_artifact
from .heuristics import detect_findings
from .model import OcrEngine, PageExtraction, PageRenderer
from .text import normalize_ocr_text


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

    async def read(self, context: ProcessingContext, original: bytes) -> list[PageExtraction]:
        document = context.document
        pages: list[PageExtraction] = []
        async with observed_stage(self.observability, context, "page_extraction"):
            for page in await self.renderer.render(document.mime_type, original, document.page_count):
                ocr = await self.ocr.extract(page)
                text = normalize_ocr_text(ocr.text)
                pages.append(PageExtraction(page, ocr, text, detect_findings(page.page_number, text)))
        return pages


def page_artifacts(job_id: str, pages: Sequence[PageExtraction]) -> list[ArtifactReference]:
    return [
        *(render_artifact(job_id, page) for page in pages),
        *(ocr_artifact(job_id, page) for page in pages),
    ]


def estimated_latency_ms(pages: int, fallbacks: int, artifacts: int) -> int:
    """Estimate, not a measurement: the real durations are in the metrics."""
    return pages * 320 + fallbacks * 880 + artifacts * 20
