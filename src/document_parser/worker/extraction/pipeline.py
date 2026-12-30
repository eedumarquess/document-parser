"""The pipeline itself: pages, then fallbacks, then the outcome. Each stage has a span and a metric."""

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Protocol

from ...kernel.constants import DEFAULT_NORMALIZATION_VERSION, DEFAULT_PROMPT_VERSION
from ...kernel.errors import FatalFailureError, TransientFailureError
from ...kernel.observability import Observability, elapsed_ms
from ...kernel.records import ProcessingOutcome
from ..context import ProcessingContext
from .artifacts import ocr_artifact, render_artifact
from .fallback import FallbackResult, resolve_fallbacks, without_fallback
from .heuristics import assess_quality, decide_outcome_status, detect_findings
from .model import LlmExtraction, OcrEngine, PageExtraction, PageRenderer
from .pages import PDF_MIME_TYPE
from .text import consolidate, has_usable_text, normalize_ocr_text


class ExtractionPipeline(Protocol):
    async def extract(self, context: ProcessingContext, original: bytes) -> ProcessingOutcome: ...


@dataclass(frozen=True, slots=True)
class OcrLlmPipeline:
    renderer: PageRenderer
    ocr: OcrEngine
    llm: LlmExtraction
    observability: Observability

    async def extract(self, context: ProcessingContext, original: bytes) -> ProcessingOutcome:
        if context.document.mime_type != PDF_MIME_TYPE:
            _raise_simulated_failures(original)

        async with self._stage(context, "page_extraction"):
            pages = await self._extract_pages(context, original)
        if context.job.template is None:
            async with self._stage(context, "fallback_resolution"):
                fallback = await resolve_fallbacks(context.job.job_id, pages, self.llm)
        else:  # the chosen template says how to read (ADR 0004)
            fallback = without_fallback(pages)
        async with self._stage(context, "outcome_assembly"):
            return self._assemble(context, pages, fallback)

    async def _extract_pages(self, context: ProcessingContext, original: bytes) -> list[PageExtraction]:
        document = context.document
        pages: list[PageExtraction] = []
        for page in await self.renderer.render(document.mime_type, original, document.page_count):
            ocr = await self.ocr.extract(page)
            text = normalize_ocr_text(ocr.text)
            pages.append(PageExtraction(page, ocr, text, detect_findings(page.page_number, text)))
        return pages

    def _assemble(
        self, context: ProcessingContext, pages: list[PageExtraction], fallback: FallbackResult
    ) -> ProcessingOutcome:
        payload = consolidate(fallback.page_texts)
        if not has_usable_text(payload):
            raise FatalFailureError(
                "No usable payload after OCR and allowed fallbacks",
                {"jobId": context.job.job_id, "attemptId": context.attempt.attempt_id},
            )

        confidence, warnings = assess_quality(pages, fallback.targets, payload)
        job_id = context.job.job_id
        artifacts = [
            *(render_artifact(job_id, page) for page in pages),
            *(ocr_artifact(job_id, page) for page in pages),
            *fallback.artifacts,
        ]
        used_llm = bool(fallback.targets)
        return ProcessingOutcome(
            status=decide_outcome_status(payload, warnings),
            engine_used="OCR+LLM" if used_llm else "OCR",
            confidence=confidence,
            warnings=warnings,
            payload=payload,
            artifacts=artifacts,
            fallback_used=used_llm,
            fallback_reason=fallback.targets[0].reason if used_llm else None,
            prompt_version=DEFAULT_PROMPT_VERSION if used_llm else None,
            model_version=self.llm.model_version if used_llm else None,
            normalization_version=DEFAULT_NORMALIZATION_VERSION,
            # Estimate, not a measurement: the real durations are in the metrics.
            total_latency_ms=len(pages) * 320 + len(fallback.targets) * 880 + len(artifacts) * 20,
        )

    @asynccontextmanager
    async def _stage(self, context: ProcessingContext, operation: str) -> AsyncIterator[None]:
        started = time.monotonic()
        tags = context.tags(operation)
        async with self.observability.tracing.span(context.trace_id, f"worker.{operation}", {**tags}):
            try:
                yield
            finally:
                await self.observability.metrics.record_histogram(
                    f"worker.{operation}.duration_ms",
                    elapsed_ms(started),
                    trace_id=context.trace_id,
                    tags=tags,
                )


def _raise_simulated_failures(original: bytes) -> None:
    """Markers in text documents that exercise the retry and dead letter flows."""
    if b"[[TRANSIENT_FAILURE]]" in original:
        raise TransientFailureError("Deterministic extraction pipeline transient failure")
    if b"[[FATAL_FAILURE]]" in original:
        raise FatalFailureError("Simulated fatal failure")
