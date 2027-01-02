"""New jobs for documents already submitted: reprocessing and dead letter replay."""

from dataclasses import dataclass
from datetime import datetime

from ..kernel.audit import AuditRecorder, IdGenerator
from ..kernel.constants import DEFAULT_PROCESSING_QUEUE_NAME
from ..kernel.errors import ConflictError, NotFoundError, ValidationError
from ..kernel.records import Metadata, OutboxFlowType
from ..processing.lifecycle import (
    create_pending_attempt,
    create_reprocessing_job,
    mark_job_publish_pending,
    mark_job_stored,
    mark_job_validated,
)
from ..processing.models import JobRecord
from ..processing.ports import (
    Clock,
    DeadLetterRepository,
    DocumentRepository,
    JobRepository,
    UnitOfWork,
)
from ..templates.use_cases import ChosenTemplates
from .authorization import ensure_can_reprocess
from .operations import Operation, OperationRecorder, RequestContext
from .publication import PublicationQueue, template_metadata
from .queries import load_job
from .responses import JobResponse

_REPROCESS = Operation(
    name="reprocess_document",
    metric="orchestrator.reprocess_document",
    component="ReprocessDocument",
    failure_message="Reprocessing job failed",
)
_REPLAY = Operation(
    name="replay_dead_letter",
    metric="orchestrator.dead_letter_replay",
    component="ReplayDeadLetter",
    failure_message="Dead letter replay failed",
)


@dataclass(frozen=True, slots=True)
class DerivedJobs:
    """The original job is never changed: its history and result stay as they were.

    A template chosen in the submission is kept, in the version published now (ADR 0004).
    """

    ids: IdGenerator
    documents: DocumentRepository
    templates: ChosenTemplates
    queue: PublicationQueue
    unit_of_work: UnitOfWork
    audit: AuditRecorder

    async def create(
        self,
        original: JobRecord,
        context: RequestContext,
        now: datetime,
        *,
        queue_name: str,
        audit_event_type: str,
        audit_metadata: Metadata,
        replay_dead_letter_id: str | None = None,
    ) -> JobRecord:
        document = await self.documents.find_by_id(original.document_id)
        if document is None or document.original_deleted_at is not None:
            raise ConflictError(
                "Original document is no longer available",
                {"jobId": original.job_id, "documentId": original.document_id},
            )
        chosen = original.template
        derived = create_reprocessing_job(
            job_id=self.ids.next("job"),
            original=original,
            queue_name=queue_name,
            requested_by=context.actor,
            template=None if chosen is None else await self.templates.choose(chosen.template_id),
            now=now,
        )
        job = mark_job_publish_pending(mark_job_stored(mark_job_validated(derived, now), now), now)
        attempt = create_pending_attempt(
            attempt_id=self.ids.next("attempt"),
            job_id=job.job_id,
            attempt_number=1,
            pipeline_version=job.pipeline_version,
            now=now,
        )
        flow_type: OutboxFlowType = "reprocess" if replay_dead_letter_id is None else "replay"

        async def save() -> None:
            # Tells the cleanup that the document has a new job. The deadline stays the same.
            kept = document.evolve(revision=document.revision + 1, updated_at=now)
            if not await self.documents.replace_if_revision(kept, document.revision):
                raise ConflictError("Document changed during the request, try again")
            await self.queue.enqueue(
                flow_type,
                job,
                attempt,
                context,
                audit_metadata={"reprocessOfJobId": original.job_id},
                replay_dead_letter_id=replay_dead_letter_id,
            )
            await self.audit.record(
                audit_event_type,
                aggregate_type="PROCESSING_JOB",
                aggregate_id=job.job_id,
                trace_id=context.trace_id,
                actor=context.actor,
                metadata={"jobId": job.job_id, **template_metadata(job), **audit_metadata},
                created_at=now,
            )

        await self.unit_of_work.run_in_transaction(save)
        await self.queue.count_enqueued(flow_type, context)
        return job


@dataclass(frozen=True, slots=True)
class ReprocessDocument:
    clock: Clock
    jobs: JobRepository
    derived_jobs: DerivedJobs
    operations: OperationRecorder

    async def execute(self, job_id: str, reason: str, context: RequestContext) -> JobResponse:
        async with self.operations.track(_REPROCESS, context, {"jobId": job_id}, job_id=job_id):
            ensure_can_reprocess(context.actor)
            if not reason.strip():
                raise ValidationError("Reprocess reason is required")
            original = await load_job(self.jobs, job_id)

            job = await self.derived_jobs.create(
                original,
                context,
                self.clock.now(),
                queue_name=DEFAULT_PROCESSING_QUEUE_NAME,
                audit_event_type="JOB_REPROCESSING_REQUESTED",
                audit_metadata={"reprocessOfJobId": original.job_id, "reason": reason},
            )
            await self.operations.succeeded(
                _REPROCESS,
                context,
                outcome="accepted",
                message="Reprocessing job accepted for asynchronous queue publication",
                job_id=job.job_id,
                document_id=job.document_id,
                details={"reprocessOfJobId": original.job_id, "status": job.status},
            )
            return JobResponse.of(job)


@dataclass(frozen=True, slots=True)
class ReplayDeadLetter:
    """The dead letter is only marked as replayed after the new message is published."""

    clock: Clock
    jobs: JobRepository
    dead_letters: DeadLetterRepository
    derived_jobs: DerivedJobs
    operations: OperationRecorder

    async def execute(self, dlq_event_id: str, reason: str, context: RequestContext) -> JobResponse:
        identity = {"dlqEventId": dlq_event_id}
        async with self.operations.track(_REPLAY, context, identity):
            ensure_can_reprocess(context.actor)
            if not reason.strip():
                raise ValidationError("Replay reason is required")
            dead_letter = await self.dead_letters.find_by_id(dlq_event_id)
            if dead_letter is None:
                raise NotFoundError("Dead letter event not found", identity)
            if dead_letter.replayed_at is not None:
                raise ValidationError("Dead letter event has already been replayed", identity)
            original = await load_job(self.jobs, dead_letter.job_id)

            source = {**identity, "sourceJobId": original.job_id}
            job = await self.derived_jobs.create(
                original,
                context,
                self.clock.now(),
                queue_name=original.queue_name,
                audit_event_type="DEAD_LETTER_REPLAY_REQUESTED",
                audit_metadata={**source, "reason": reason},
                replay_dead_letter_id=dlq_event_id,
            )
            await self.operations.succeeded(
                _REPLAY,
                context,
                outcome="accepted",
                message="Dead letter replay accepted for asynchronous queue publication",
                job_id=job.job_id,
                document_id=job.document_id,
                attempt_id=dead_letter.attempt_id,
                details={**source, "status": job.status},
            )
            return JobResponse.of(job)
