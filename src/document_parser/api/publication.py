"""How the API puts jobs in the outbox, and what happens when they cannot be published."""

from dataclasses import dataclass

from ..kernel.audit import AuditRecorder, IdGenerator
from ..kernel.constants import ErrorCode, JobStatus, OutboxStatus
from ..kernel.observability import MetricsPort
from ..kernel.records import JobMessageBase, Metadata, OutboxFlowType, OutboxRecord
from ..kernel.retention import outbox_retention_until
from ..processing.lifecycle import fail_attempt_publication, record_job_error
from ..processing.models import AttemptRecord, JobRecord
from ..processing.outbox import PublicationFinalization, build_outbox_record
from ..processing.ports import AttemptRepository, Clock, JobRepository, OutboxRepository, UnitOfWork
from .operations import RequestContext

ORCHESTRATOR_OWNER_SERVICE = "orchestrator-api"


def template_metadata(job: JobRecord) -> Metadata:
    """What the audit trail shows about the template chosen for the job, if any."""
    return {} if job.template is None else {"template": job.template.to_document()}


@dataclass(frozen=True, slots=True)
class PublicationQueue:
    ids: IdGenerator
    jobs: JobRepository
    attempts: AttemptRepository
    outbox: OutboxRepository
    metrics: MetricsPort

    async def enqueue(
        self,
        flow_type: OutboxFlowType,
        job: JobRecord,
        attempt: AttemptRecord,
        context: RequestContext,
        *,
        audit_metadata: Metadata,
        replay_dead_letter_id: str | None = None,
    ) -> None:
        """Saves the job with its message. Call it in a transaction; the dispatcher publishes later."""
        await self.jobs.save(job)
        await self.attempts.save(attempt)
        await self.outbox.save(
            build_outbox_record(
                outbox_id=self.ids.next("outbox"),
                owner_service=ORCHESTRATOR_OWNER_SERVICE,
                flow_type=flow_type,
                dispatch_kind="publish_requested",
                queue_name=job.queue_name,
                message=JobMessageBase(
                    document_id=job.document_id,
                    job_id=job.job_id,
                    attempt_id=attempt.attempt_id,
                    trace_id=context.trace_id,
                    requested_mode=job.requested_mode,
                    pipeline_version=job.pipeline_version,
                ),
                finalization=PublicationFinalization(
                    actor=context.actor,
                    audit_event_type="PROCESSING_JOB_QUEUED",
                    audit_aggregate_type="PROCESSING_JOB",
                    audit_aggregate_id=job.job_id,
                    audit_metadata={
                        "jobId": job.job_id,
                        "attemptId": attempt.attempt_id,
                        **audit_metadata,
                    },
                    replay_dead_letter_id=replay_dead_letter_id,
                ),
                now=job.created_at,
            )
        )

    async def count_enqueued(self, flow_type: OutboxFlowType, context: RequestContext) -> None:
        await self.metrics.increment(
            "orchestrator.queue_publication_outbox.enqueued",
            trace_id=context.trace_id,
            tags={
                "ownerService": ORCHESTRATOR_OWNER_SERVICE,
                "flowType": flow_type,
                "dispatchKind": "publish_requested",
            },
        )


@dataclass(frozen=True, slots=True)
class PublicationFailure:
    """Terminal: the job fails and whoever submitted it decides whether to send it again."""

    clock: Clock
    jobs: JobRepository
    attempts: AttemptRepository
    outbox: OutboxRepository
    unit_of_work: UnitOfWork
    audit: AuditRecorder

    async def handle(self, record: OutboxRecord, message: str) -> None:
        job = await self.jobs.find_by_id(record.job_id)
        attempt = await self.attempts.find_by_id(record.attempt_id)
        if job is None or attempt is None:
            raise RuntimeError(f"Missing job or attempt for outbox record {record.outbox_id}")
        now = self.clock.now()
        error_code = ErrorCode.TRANSIENT_FAILURE
        finalization = PublicationFinalization.model_validate(record.finalization_metadata)

        async def save() -> None:
            await self.jobs.save(
                record_job_error(
                    job, error_code=error_code, error_message=message, now=now, status=JobStatus.FAILED
                )
            )
            await self.attempts.save(
                fail_attempt_publication(
                    attempt, error_code=error_code, error_details={"message": message}, now=now
                )
            )
            await self.outbox.save(
                record.evolve(
                    status=OutboxStatus.FAILED,
                    lease_owner=None,
                    lease_expires_at=None,
                    last_error=message,
                    updated_at=now,
                    retention_until=outbox_retention_until(now),
                )
            )
            await self.audit.record(
                "PROCESSING_JOB_QUEUEING_FAILED",
                aggregate_type="PROCESSING_JOB",
                aggregate_id=job.job_id,
                trace_id=record.message_base.trace_id,
                actor=finalization.actor,
                metadata={
                    "jobId": job.job_id,
                    "attemptId": attempt.attempt_id,
                    "outboxId": record.outbox_id,
                    "documentId": job.document_id,
                    "flowType": record.flow_type,
                    "dispatchKind": record.dispatch_kind,
                    "errorCode": error_code,
                    "errorMessage": message,
                },
                created_at=now,
            )

        await self.unit_of_work.run_in_transaction(save)
