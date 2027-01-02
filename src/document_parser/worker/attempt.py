"""Happy path of one attempt: start it, extract the document and store the result."""

from dataclasses import dataclass
from datetime import datetime

from ..kernel.audit import AuditRecorder
from ..kernel.constants import AttemptStatus, JobStatus
from ..kernel.errors import NotFoundError
from ..kernel.records import Metadata, ProcessingOutcome
from ..kernel.retention import artifact_retention_until, result_retention_until
from ..processing.compatibility_key import build_compatibility_key
from ..processing.lifecycle import complete_attempt, start_attempt
from ..processing.models import ArtifactRecord, ResultRecord
from ..processing.ports import (
    ArtifactRepository,
    AttemptRepository,
    BinaryStorage,
    IdGenerator,
    JobRepository,
    ResultRepository,
    UnitOfWork,
)
from .context import ProcessingContext
from .extraction.pipeline import ExtractionPipeline
from .reading.template_reading import TemplateReading
from .template_stage import TemplateClassificationStage

_STARTABLE_JOB = (JobStatus.PUBLISH_PENDING, JobStatus.QUEUED)
_STARTABLE_ATTEMPT = (AttemptStatus.PENDING, AttemptStatus.QUEUED)


class DuplicateMessageError(Exception):
    """The queue delivers at least once: the job or the attempt had already advanced."""

    def __init__(self, context: ProcessingContext) -> None:
        super().__init__("Processing message was ignored because the target job/attempt already advanced")
        self.metadata: Metadata = {
            "jobId": context.job.job_id,
            "attemptId": context.attempt.attempt_id,
            "documentId": context.document.document_id,
            "jobStatus": context.job.status,
            "attemptStatus": context.attempt.status,
        }


@dataclass(frozen=True, slots=True)
class AttemptStarter:
    jobs: JobRepository
    attempts: AttemptRepository
    unit_of_work: UnitOfWork

    async def start(self, context: ProcessingContext, now: datetime) -> ProcessingContext:
        """Moves job and attempt to PROCESSING, unless another delivery got there first."""
        if context.job.status not in _STARTABLE_JOB or context.attempt.status not in _STARTABLE_ATTEMPT:
            raise DuplicateMessageError(context)
        job, attempt = start_attempt(context.job, context.attempt, now)

        async def save() -> None:
            if not await self.jobs.update_if_status(job, _STARTABLE_JOB):
                raise DuplicateMessageError(context)
            if not await self.attempts.update_if_status(attempt, _STARTABLE_ATTEMPT):
                # Undone by the rollback in MongoDB; the in-memory unit of work has none.
                await self.jobs.save(context.job)
                raise DuplicateMessageError(context)

        await self.unit_of_work.run_in_transaction(save)
        return context.with_state(job, attempt)


@dataclass(frozen=True, slots=True)
class AttemptExecutor:
    storage: BinaryStorage
    extraction: ExtractionPipeline
    classification: TemplateClassificationStage
    template_reading: TemplateReading

    async def execute(self, context: ProcessingContext) -> ProcessingOutcome:
        reference = context.document.storage_reference
        if reference is None:
            raise NotFoundError("Stored binary not found", {"documentId": context.document.document_id})
        original = await self.storage.read(reference)
        if context.job.template is not None:
            return await self.template_reading.read(context.job.template, context, original)
        outcome = await self.extraction.extract(context, original)
        return await self.classification.apply(outcome, context)


@dataclass(frozen=True, slots=True)
class SuccessPersister:
    ids: IdGenerator
    jobs: JobRepository
    attempts: AttemptRepository
    results: ResultRepository
    artifacts: ArtifactRepository
    unit_of_work: UnitOfWork
    audit: AuditRecorder

    async def persist(self, context: ProcessingContext, outcome: ProcessingOutcome, now: datetime) -> None:
        """Artifacts, result, final states and audit are saved together."""
        job, attempt = complete_attempt(context.job, context.attempt, outcome, now)

        async def save() -> None:
            if not await self.attempts.update_if_status(attempt, (AttemptStatus.PROCESSING,)):
                raise DuplicateMessageError(context)
            await self.artifacts.save_many(
                [
                    ArtifactRecord(
                        **dict(artifact),
                        document_id=context.document.document_id,
                        job_id=job.job_id,
                        created_at=now,
                        retention_until=artifact_retention_until(artifact.artifact_type, now),
                    )
                    for artifact in outcome.artifacts
                ]
            )
            await self.results.save(self._result(context, outcome, now))
            await self.jobs.save(job)
            await self.audit.record(
                "PROCESSING_COMPLETED",
                aggregate_type="JOB_ATTEMPT",
                aggregate_id=attempt.attempt_id,
                trace_id=context.trace_id,
                metadata={
                    "jobId": job.job_id,
                    "attemptId": attempt.attempt_id,
                    "status": outcome.status.value,
                },
                created_at=now,
            )

        await self.unit_of_work.run_in_transaction(save)

    def _result(self, context: ProcessingContext, outcome: ProcessingOutcome, now: datetime) -> ResultRecord:
        job = context.job
        return ResultRecord(
            result_id=self.ids.next("result"),
            job_id=job.job_id,
            document_id=job.document_id,
            compatibility_key=build_compatibility_key(
                hash=context.document.hash,
                requested_mode=job.requested_mode,
                pipeline_version=job.pipeline_version,
                output_version=job.output_version,
                template=job.template,
            ),
            status=outcome.status,
            requested_mode=job.requested_mode,
            pipeline_version=job.pipeline_version,
            output_version=job.output_version,
            confidence=outcome.confidence,
            warnings=outcome.warnings,
            payload=outcome.payload,
            engine_used=outcome.engine_used,
            total_latency_ms=outcome.total_latency_ms,
            prompt_version=outcome.prompt_version,
            model_version=outcome.model_version,
            normalization_version=outcome.normalization_version,
            template_match=outcome.template_match,
            created_at=now,
            updated_at=now,
            retention_until=result_retention_until(now),
        )
