"""Reading without a chosen template: pages, then the outcome."""

from dataclasses import dataclass
from typing import Protocol

from ...kernel.constants import DEFAULT_NORMALIZATION_VERSION
from ...kernel.errors import FatalFailureError
from ...kernel.records import ProcessingOutcome
from ..context import ProcessingContext
from .heuristics import assess_quality, decide_outcome_status
from .model import PageExtraction
from .page_reader import PageReader, page_artifacts
from .text import consolidate, has_usable_text


class ExtractionPipeline(Protocol):
    async def extract(self, context: ProcessingContext, original: bytes) -> ProcessingOutcome: ...


@dataclass(frozen=True, slots=True)
class OcrPipeline:
    pages: PageReader

    async def extract(self, context: ProcessingContext, original: bytes) -> ProcessingOutcome:
        pages = await self.pages.read(context, original)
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
        )
