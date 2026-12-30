"""Reading without a chosen template: pages, then fallbacks, then the outcome."""

from dataclasses import dataclass
from typing import Protocol

from ...kernel.constants import DEFAULT_NORMALIZATION_VERSION, DEFAULT_PROMPT_VERSION
from ...kernel.errors import FatalFailureError, TransientFailureError
from ...kernel.observability import Observability
from ...kernel.records import ProcessingOutcome
from ..context import ProcessingContext
from .fallback import FallbackResult, resolve_fallbacks
from .heuristics import assess_quality, decide_outcome_status
from .model import LlmExtraction, PageExtraction
from .page_reader import PageReader, estimated_latency_ms, observed_stage, page_artifacts
from .pages import PDF_MIME_TYPE
from .text import consolidate, has_usable_text


class ExtractionPipeline(Protocol):
    async def extract(self, context: ProcessingContext, original: bytes) -> ProcessingOutcome: ...


@dataclass(frozen=True, slots=True)
class OcrLlmPipeline:
    pages: PageReader
    llm: LlmExtraction
    observability: Observability

    async def extract(self, context: ProcessingContext, original: bytes) -> ProcessingOutcome:
        if context.document.mime_type != PDF_MIME_TYPE:
            _raise_simulated_failures(original)

        pages = await self.pages.read(context, original)
        async with observed_stage(self.observability, context, "fallback_resolution"):
            fallback = await resolve_fallbacks(context.job.job_id, pages, self.llm)
        async with observed_stage(self.observability, context, "outcome_assembly"):
            return self._assemble(context, pages, fallback)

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
        artifacts = [*page_artifacts(context.job.job_id, pages), *fallback.artifacts]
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
            total_latency_ms=estimated_latency_ms(len(pages), len(fallback.targets), len(artifacts)),
        )


def _raise_simulated_failures(original: bytes) -> None:
    """Markers in text documents that exercise the retry and dead letter flows."""
    if b"[[TRANSIENT_FAILURE]]" in original:
        raise TransientFailureError("Deterministic extraction pipeline transient failure")
    if b"[[FATAL_FAILURE]]" in original:
        raise FatalFailureError("Simulated fatal failure")
