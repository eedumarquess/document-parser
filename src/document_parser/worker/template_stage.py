"""Optional classification of the extracted text against the published templates (ADR 0001)."""

from dataclasses import dataclass
from typing import Literal, Protocol

from ..kernel.constants import ExtractionWarning, JobStatus
from ..kernel.errors import FatalFailureError
from ..kernel.observability import MetricsPort
from ..kernel.records import ProcessingOutcome, TemplateMatchSnapshot
from ..kernel.serialization import without_none
from .context import ProcessingContext
from .extraction.heuristics import decide_outcome_status

type TemplateClassificationMode = Literal["disabled", "optional", "required"]


class TextClassifier(Protocol):
    async def classify(self, text: str) -> TemplateMatchSnapshot: ...


@dataclass(frozen=True, slots=True)
class TemplateClassificationStage:
    """Only for jobs without a template chosen in the submission.

    - disabled: returns the outcome untouched.
    - optional: attaches the snapshot; UNKNOWN and AMBIGUOUS are regular results.
    - required: UNKNOWN and AMBIGUOUS fail the job (dead letter, replay reprocesses it).

    A missing required field adds a warning, which makes the result PARTIAL.
    """

    classifier: TextClassifier
    mode: TemplateClassificationMode
    metrics: MetricsPort

    async def apply(self, outcome: ProcessingOutcome, context: ProcessingContext) -> ProcessingOutcome:
        if self.mode == "disabled":
            return outcome

        match = await self.classifier.classify(outcome.payload)
        await self.metrics.increment(
            "worker.template_classification.completed",
            trace_id=context.trace_id,
            tags={"status": match.status},
        )
        if self.mode == "required" and match.status != "MATCHED":
            raise FatalFailureError(
                "Document did not match any published template",
                without_none(
                    {
                        "templateStatus": match.status,
                        "templateReason": match.reason,
                        "jobId": context.job.job_id,
                        "attemptId": context.attempt.attempt_id,
                        "documentId": context.document.document_id,
                    }
                ),
            )

        warnings = outcome.warnings
        missing = ExtractionWarning.TEMPLATE_REQUIRED_FIELD_MISSING.value
        if match.missing_required and missing not in warnings:
            warnings = [*warnings, missing]
        status = outcome.status
        if status != JobStatus.PARTIAL:
            status = decide_outcome_status(outcome.payload, warnings)
        return outcome.evolve(warnings=warnings, status=status, template_match=match)
