"""What to do with a failed message: schedule a retry or register it in the dead letters."""

from dataclasses import dataclass
from datetime import datetime

from ..kernel.audit import AuditRecorder
from ..kernel.constants import DEFAULT_PROCESSING_QUEUE_NAME, AttemptStatus, ErrorCode
from ..kernel.errors import error_message
from ..kernel.records import JobMessageBase, Metadata
from ..kernel.redaction import redact
from ..kernel.retention import dead_letter_retention_until
from ..processing.lifecycle import (
    create_pending_attempt,
    fail_attempt,
    move_to_dead_letter,
    reschedule_job_for_retry,
)
from ..processing.models import AttemptRecord, DeadLetterRecord, JobRecord
from ..processing.outbox import PublicationFinalization, build_outbox_record
from ..processing.ports import (
    AttemptRepository,
    DeadLetterRepository,
    IdGenerator,
    JobRepository,
    OutboxRepository,
    UnitOfWork,
)
from ..processing.retry_policy import Retry, classify_attempt_failure, decide_after_failure
from .attempt import DuplicateMessageError
from .context import ContextIntegrityError, ProcessingContext

WORKER_OWNER_SERVICE = "document-processing-worker"


@dataclass(frozen=True, slots=True)
class FailureRecovery:
    ids: IdGenerator
    jobs: JobRepository
    attempts: AttemptRepository
    dead_letters: DeadLetterRepository
    outbox: OutboxRepository
    unit_of_work: UnitOfWork
    audit: AuditRecorder

    async def recover(self, error: Exception, context: ProcessingContext | None, now: datetime) -> None:
        """Returns when a retry was scheduled; otherwise raises the error again, already registered.

        Raises DuplicateMessageError, and changes nothing, if another worker took the attempt over.
        """
        if isinstance(error, ContextIntegrityError):
            await self._reject_message(error, now)
            raise error
        if context is None:
            raise error

        classification = classify_attempt_failure(error)
        message = error_message(error)
        attempt = fail_attempt(
            context.attempt, error_code=classification, error_details={"message": message}, now=now
        )
        decision = decide_after_failure(attempt.attempt_number, classification)
        if isinstance(decision, Retry):
            await self._schedule_retry(context, attempt, decision, now)
            return

        await self._move_to_dead_letter(
            context.job,
            attempt,
            trace_id=context.trace_id,
            reason_code=decision.reason_code,
            reason_message=message,
            payload_snapshot={
                "jobId": context.job.job_id,
                "attemptId": attempt.attempt_id,
                "documentId": context.job.document_id,
            },
            now=now,
            context=context,
        )
        raise error

    async def _leave_processing(self, context: ProcessingContext, attempt: AttemptRecord) -> None:
        if not await self.attempts.update_if_status(attempt, (AttemptStatus.PROCESSING,)):
            raise DuplicateMessageError(context)

    async def _schedule_retry(
        self, context: ProcessingContext, failed: AttemptRecord, decision: Retry, now: datetime
    ) -> None:
        job = context.job
        next_attempt = create_pending_attempt(
            attempt_id=self.ids.next("attempt"),
            job_id=job.job_id,
            attempt_number=decision.next_attempt_number,
            pipeline_version=job.pipeline_version,
            now=now,
        )
        message = JobMessageBase(
            document_id=job.document_id,
            job_id=job.job_id,
            attempt_id=next_attempt.attempt_id,
            trace_id=context.trace_id,
            requested_mode=context.message.requested_mode,
            pipeline_version=context.message.pipeline_version,
        )
        finalization = PublicationFinalization(
            audit_event_type="PROCESSING_RETRY_SCHEDULED",
            audit_aggregate_type="JOB_ATTEMPT",
            audit_aggregate_id=next_attempt.attempt_id,
            audit_metadata={
                "jobId": job.job_id,
                "failedAttemptId": failed.attempt_id,
                "nextAttemptId": next_attempt.attempt_id,
                "retryDelayMs": decision.delay_ms,
            },
        )

        async def save() -> None:
            await self._leave_processing(context, failed)
            await self.attempts.save(next_attempt)
            await self.jobs.save(reschedule_job_for_retry(job, now))
            await self.outbox.save(
                build_outbox_record(
                    outbox_id=self.ids.next("outbox"),
                    owner_service=WORKER_OWNER_SERVICE,
                    flow_type="retry",
                    dispatch_kind="publish_retry",
                    retry_attempt=failed.attempt_number,
                    queue_name=job.queue_name,
                    message=message,
                    finalization=finalization,
                    now=now,
                )
            )

        await self.unit_of_work.run_in_transaction(save)

    async def _reject_message(self, error: ContextIntegrityError, now: datetime) -> None:
        received = error.message_received
        snapshot = {**error.identifiers, **error.details}
        job = error.job
        attempt = error.attempt
        if attempt is not None and attempt.job_id != received.job_id:
            attempt = None

        only_document_is_missing = (
            error.issue == "missing_resource"
            and job is not None
            and attempt is not None
            and job.document_id == received.document_id
        )
        if only_document_is_missing and job is not None and attempt is not None:
            details = {**(attempt.error_details or {}), "message": str(error), **error.details}
            await self._move_to_dead_letter(
                job,
                attempt.evolve(error_details=details),
                trace_id=received.trace_id,
                reason_code=ErrorCode.FATAL_FAILURE,
                reason_message=str(error),
                payload_snapshot=snapshot,
                audit_metadata=error.details,
                now=now,
            )
            return

        # Job and attempt cannot be trusted: register the message without touching them.
        dead_letter = DeadLetterRecord(
            dlq_event_id=self.ids.next("dlq"),
            job_id=received.job_id,
            attempt_id=received.attempt_id,
            trace_id=received.trace_id,
            queue_name=DEFAULT_PROCESSING_QUEUE_NAME if job is None else job.queue_name,
            reason_code=ErrorCode.FATAL_FAILURE,
            reason_message=str(error),
            retry_count=0 if attempt is None else attempt.attempt_number,
            payload_snapshot=redact(snapshot),
            first_seen_at=now,
            last_seen_at=now,
            retention_until=dead_letter_retention_until(now),
        )

        async def save() -> None:
            await self.dead_letters.save(dead_letter)
            await self.audit.record(
                "PROCESSING_FAILED",
                trace_id=received.trace_id,
                metadata={
                    **error.identifiers,
                    "errorCode": ErrorCode.FATAL_FAILURE.value,
                    "errorMessage": str(error),
                    **error.details,
                },
                created_at=now,
            )

        await self.unit_of_work.run_in_transaction(save)

    async def _move_to_dead_letter(
        self,
        job: JobRecord,
        attempt: AttemptRecord,
        *,
        trace_id: str,
        reason_code: ErrorCode,
        reason_message: str,
        payload_snapshot: Metadata,
        now: datetime,
        audit_metadata: Metadata | None = None,
        context: ProcessingContext | None = None,
    ) -> None:
        failed_job, moved_attempt, dead_letter = move_to_dead_letter(
            job,
            attempt,
            dlq_event_id=self.ids.next("dlq"),
            trace_id=trace_id,
            queue_name=job.queue_name,
            reason_code=reason_code,
            reason_message=reason_message,
            payload_snapshot=redact(payload_snapshot),
            retention_until=dead_letter_retention_until(now),
            now=now,
        )

        async def save() -> None:
            if context is None:
                await self.attempts.save(moved_attempt)
            else:
                await self._leave_processing(context, moved_attempt)
            await self.jobs.save(failed_job)
            await self.dead_letters.save(dead_letter)
            await self.audit.record(
                "PROCESSING_FAILED",
                aggregate_type="JOB_ATTEMPT",
                aggregate_id=moved_attempt.attempt_id,
                trace_id=trace_id,
                metadata={
                    "jobId": job.job_id,
                    "attemptId": moved_attempt.attempt_id,
                    "errorCode": reason_code.value,
                    "errorMessage": reason_message,
                    **(audit_metadata or {}),
                },
                created_at=now,
            )

        await self.unit_of_work.run_in_transaction(save)
