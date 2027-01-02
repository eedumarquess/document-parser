"""Reading without a chosen template: pages, then the outcome."""

from dataclasses import dataclass
from typing import Protocol

from ...kernel.constants import DEFAULT_NORMALIZATION_VERSION
from ...kernel.errors import FatalFailureError, TransientFailureError
from ...kernel.observability import Observability
from ...kernel.records import ProcessingOutcome
from ..context import ProcessingContext
from .heuristics import assess_quality, decide_outcome_status
from .model import PageExtraction
from .page_reader import PageReader, estimated_latency_ms, observed_stage, page_artifacts
from .pages import PDF_MIME_TYPE
from .text import consolidate, has_usable_text


class ExtractionPipeline(Protocol):
    async def extract(self, context: ProcessingContext, original: bytes) -> ProcessingOutcome: ...


@dataclass(frozen=True, slots=True)
class OcrPipeline:
    pages: PageReader
    observability: Observability

    async def extract(self, context: ProcessingContext, original: bytes) -> ProcessingOutcome:
        if context.document.mime_type != PDF_MIME_TYPE:
            _raise_simulated_failures(original)

        pages = await self.pages.read(context, original)
        async with observed_stage(self.observability, context, "outcome_assembly"):
            return self._assemble(context, pages)

    def _assemble(self, context: ProcessingContext, pages: list[PageExtraction]) -> ProcessingOutcome:
        payload = consolidate([page.text for page in pages])
        if not has_usable_text(payload):
            raise FatalFailureError(
                "No usable payload after OCR",
                {"jobId": context.job.job_id, "attemptId": context.attempt.attempt_id},
            )

        confidence, warnings = assess_quality(pages, payload)
        artifacts = page_artifacts(context.job.job_id, pages)
        return ProcessingOutcome(
            status=decide_outcome_status(payload, warnings),
            engine_used="OCR",
            confidence=confidence,
            warnings=warnings,
            payload=payload,
            artifacts=artifacts,
            normalization_version=DEFAULT_NORMALIZATION_VERSION,
            total_latency_ms=estimated_latency_ms(len(pages), len(artifacts)),
        )


def _raise_simulated_failures(original: bytes) -> None:
    """Markers in text documents that exercise the retry and dead letter flows."""
    if b"[[TRANSIENT_FAILURE]]" in original:
        raise TransientFailureError("Deterministic extraction pipeline transient failure")
    if b"[[FATAL_FAILURE]]" in original:
        raise FatalFailureError("Simulated fatal failure")
