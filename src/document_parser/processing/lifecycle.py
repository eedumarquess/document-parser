"""Every allowed transition of jobs and attempts. Functions return new records."""

from collections.abc import Collection
from datetime import datetime

from ..kernel.constants import (
    DEFAULT_OUTPUT_VERSION,
    DEFAULT_PRIORITY,
    AttemptStatus,
    ErrorCode,
    JobStatus,
)
from ..kernel.errors import ValidationError
from ..kernel.records import AuditActor, Metadata, ProcessingOutcome, TemplateChoice
from ..kernel.serialization import iso
from .models import AttemptRecord, DeadLetterRecord, IngestionTransition, JobRecord, ResultRecord


def _append(
    transitions: list[IngestionTransition], status: JobStatus, now: datetime
) -> list[IngestionTransition]:
    if transitions and transitions[-1].status == status:
        return transitions
    return [*transitions, IngestionTransition(status=status, at=now)]


def _ensure_job(job: JobRecord, allowed: Collection[JobStatus], action: str) -> None:
    if job.status not in allowed:
        raise ValidationError(
            f"Cannot {action} when job is {job.status}", {"jobId": job.job_id, "status": job.status}
        )


def _ensure_attempt(attempt: AttemptRecord, allowed: Collection[AttemptStatus], action: str) -> None:
    if attempt.status not in allowed:
        raise ValidationError(
            f"Cannot {action} when attempt is {attempt.status}",
            {"attemptId": attempt.attempt_id, "status": attempt.status},
        )


def _failed_status(error_code: ErrorCode) -> AttemptStatus:
    return AttemptStatus.TIMED_OUT if error_code == ErrorCode.TIMEOUT else AttemptStatus.FAILED


def create_submission_job(
    *,
    job_id: str,
    document_id: str,
    requested_mode: str,
    queue_name: str,
    pipeline_version: str,
    output_version: str,
    requested_by: AuditActor,
    force_reprocess: bool,
    template: TemplateChoice | None,
    now: datetime,
) -> JobRecord:
    return JobRecord(
        job_id=job_id,
        document_id=document_id,
        requested_mode=requested_mode,
        priority=DEFAULT_PRIORITY,
        queue_name=queue_name,
        status=JobStatus.RECEIVED,
        force_reprocess=force_reprocess,
        reused_result=False,
        pipeline_version=pipeline_version,
        output_version=output_version,
        template=template,
        accepted_at=now,
        requested_by=requested_by,
        warnings=[],
        ingestion_transitions=_append([], JobStatus.RECEIVED, now),
        created_at=now,
        updated_at=now,
    )


def create_reprocessing_job(
    *,
    job_id: str,
    original: JobRecord,
    queue_name: str,
    requested_by: AuditActor,
    template: TemplateChoice | None,
    now: datetime,
) -> JobRecord:
    """New job for a document that was already submitted (reprocess or dead letter replay)."""
    received = create_submission_job(
        job_id=job_id,
        document_id=original.document_id,
        requested_mode=original.requested_mode,
        queue_name=queue_name,
        pipeline_version=original.pipeline_version,
        output_version=DEFAULT_OUTPUT_VERSION,  # the original may be older than the current contract
        requested_by=requested_by,
        force_reprocess=True,
        template=template,
        now=now,
    )
    return received.evolve(
        status=JobStatus.REPROCESSED,
        reprocess_of_job_id=original.job_id,
        ingestion_transitions=_append(received.ingestion_transitions, JobStatus.REPROCESSED, now),
    )


def _advance(job: JobRecord, status: JobStatus, now: datetime) -> JobRecord:
    return job.evolve(
        status=status,
        ingestion_transitions=_append(job.ingestion_transitions, status, now),
        updated_at=now,
    )


def mark_job_validated(job: JobRecord, now: datetime) -> JobRecord:
    _ensure_job(job, [JobStatus.RECEIVED, JobStatus.REPROCESSED], "mark job as validated")
    return _advance(job, JobStatus.VALIDATED, now)


def mark_job_stored(job: JobRecord, now: datetime) -> JobRecord:
    _ensure_job(job, [JobStatus.VALIDATED], "mark job as stored")
    return _advance(job, JobStatus.STORED, now)


def mark_job_publish_pending(job: JobRecord, now: datetime) -> JobRecord:
    _ensure_job(job, [JobStatus.STORED], "mark job as publish pending")
    return _advance(job, JobStatus.PUBLISH_PENDING, now).evolve(error_code=None, error_message=None)


def mark_job_queued(job: JobRecord, now: datetime) -> JobRecord:
    _ensure_job(job, [JobStatus.PUBLISH_PENDING], "mark job as queued")
    return _advance(job, JobStatus.QUEUED, now).evolve(queued_at=now, error_code=None, error_message=None)


def finalize_job_publication(job: JobRecord, queued_at: datetime, now: datetime) -> JobRecord:
    """Registers the publication; the worker may already have moved the job past QUEUED."""
    if job.status == JobStatus.PUBLISH_PENDING:
        return mark_job_queued(job, queued_at)
    queued = job.status == JobStatus.QUEUED
    return job.evolve(
        queued_at=job.queued_at or queued_at,
        error_code=None if queued else job.error_code,
        error_message=None if queued else job.error_message,
        ingestion_transitions=_append(job.ingestion_transitions, JobStatus.QUEUED, queued_at),
        updated_at=now,
    )


def reschedule_job_for_retry(job: JobRecord, now: datetime) -> JobRecord:
    _ensure_job(job, [JobStatus.PROCESSING], "reschedule job for retry")
    return _advance(job, JobStatus.PUBLISH_PENDING, now).evolve(
        queued_at=None, error_code=None, error_message=None
    )


def create_deduplicated_job(
    *,
    job_id: str,
    document_id: str,
    requested_mode: str,
    queue_name: str,
    pipeline_version: str,
    output_version: str,
    requested_by: AuditActor,
    template: TemplateChoice | None,
    compatible_result: ResultRecord,
    now: datetime,
) -> JobRecord:
    """Job that is born finished because a compatible result already exists."""
    received = create_submission_job(
        job_id=job_id,
        document_id=document_id,
        requested_mode=requested_mode,
        queue_name=queue_name,
        pipeline_version=pipeline_version,
        output_version=output_version,
        requested_by=requested_by,
        force_reprocess=False,
        template=template,
        now=now,
    )
    stored = mark_job_stored(mark_job_validated(received, now), now)
    return stored.evolve(
        status=compatible_result.status,
        reused_result=True,
        source_job_id=compatible_result.source_job_id or compatible_result.job_id,
        source_result_id=compatible_result.result_id,
        warnings=compatible_result.warnings,
        finished_at=now,
        ingestion_transitions=_append(stored.ingestion_transitions, JobStatus.DEDUPLICATED, now),
        updated_at=now,
    )


def record_job_error(
    job: JobRecord,
    *,
    error_code: ErrorCode,
    error_message: str,
    now: datetime,
    status: JobStatus | None = None,
) -> JobRecord:
    next_status = status or job.status
    failed = next_status == JobStatus.FAILED
    transitions = job.ingestion_transitions
    return job.evolve(
        status=next_status,
        error_code=error_code,
        error_message=error_message,
        finished_at=now if failed else job.finished_at,
        ingestion_transitions=_append(transitions, JobStatus.FAILED, now) if failed else transitions,
        updated_at=now,
    )


def create_pending_attempt(
    *, attempt_id: str, job_id: str, attempt_number: int, pipeline_version: str, now: datetime
) -> AttemptRecord:
    return AttemptRecord(
        attempt_id=attempt_id,
        job_id=job_id,
        attempt_number=attempt_number,
        pipeline_version=pipeline_version,
        status=AttemptStatus.PENDING,
        fallback_used=False,
        created_at=now,
    )


def mark_attempt_queued(attempt: AttemptRecord) -> AttemptRecord:
    _ensure_attempt(attempt, [AttemptStatus.PENDING], "mark attempt as queued")
    return attempt.evolve(status=AttemptStatus.QUEUED)


def finalize_attempt_publication(attempt: AttemptRecord) -> AttemptRecord:
    return mark_attempt_queued(attempt) if attempt.status == AttemptStatus.PENDING else attempt


def fail_attempt_publication(
    attempt: AttemptRecord, *, error_code: ErrorCode, error_details: Metadata, now: datetime
) -> AttemptRecord:
    _ensure_attempt(attempt, [AttemptStatus.PENDING, AttemptStatus.QUEUED], "fail attempt queue publication")
    return attempt.evolve(
        status=_failed_status(error_code), finished_at=now, error_code=error_code, error_details=error_details
    )


def start_attempt(job: JobRecord, attempt: AttemptRecord, now: datetime) -> tuple[JobRecord, AttemptRecord]:
    _ensure_job(job, [JobStatus.PUBLISH_PENDING, JobStatus.QUEUED], "start attempt")
    _ensure_attempt(attempt, [AttemptStatus.PENDING, AttemptStatus.QUEUED], "start attempt")
    return (
        job.evolve(
            status=JobStatus.PROCESSING, started_at=now, error_code=None, error_message=None, updated_at=now
        ),
        attempt.evolve(status=AttemptStatus.PROCESSING, started_at=now, error_code=None, error_details=None),
    )


def complete_attempt(
    job: JobRecord, attempt: AttemptRecord, outcome: ProcessingOutcome, now: datetime
) -> tuple[JobRecord, AttemptRecord]:
    _ensure_job(job, [JobStatus.PROCESSING], "complete attempt")
    _ensure_attempt(attempt, [AttemptStatus.PROCESSING], "complete attempt")
    partial = outcome.status == JobStatus.PARTIAL
    return (
        job.evolve(status=outcome.status, warnings=outcome.warnings, finished_at=now, updated_at=now),
        attempt.evolve(
            status=AttemptStatus.PARTIAL if partial else AttemptStatus.COMPLETED,
            fallback_used=outcome.fallback_used,
            fallback_reason=outcome.fallback_reason,
            normalization_version=outcome.normalization_version,
            prompt_version=outcome.prompt_version,
            model_version=outcome.model_version,
            latency_ms=outcome.total_latency_ms,
            finished_at=now,
        ),
    )


def fail_attempt(
    attempt: AttemptRecord, *, error_code: ErrorCode, error_details: Metadata, now: datetime
) -> AttemptRecord:
    _ensure_attempt(attempt, [AttemptStatus.PROCESSING], "fail attempt")
    return attempt.evolve(
        status=_failed_status(error_code), finished_at=now, error_code=error_code, error_details=error_details
    )


def move_to_dead_letter(
    job: JobRecord,
    attempt: AttemptRecord,
    *,
    dlq_event_id: str,
    trace_id: str,
    queue_name: str,
    reason_code: ErrorCode,
    reason_message: str,
    payload_snapshot: Metadata,
    retention_until: datetime,
    now: datetime,
) -> tuple[JobRecord, AttemptRecord, DeadLetterRecord]:
    _ensure_attempt(
        attempt,
        [AttemptStatus.FAILED, AttemptStatus.TIMED_OUT, AttemptStatus.PENDING, AttemptStatus.QUEUED],
        "move attempt to dead letter",
    )
    return (
        job.evolve(
            status=JobStatus.FAILED,
            error_code=reason_code,
            error_message=reason_message,
            finished_at=now,
            updated_at=now,
        ),
        attempt.evolve(
            status=AttemptStatus.MOVED_TO_DLQ,
            finished_at=now,
            error_code=reason_code,
            error_details={
                **(attempt.error_details or {}),
                "movedToDlqAt": iso(now),
                "reasonMessage": reason_message,
            },
        ),
        DeadLetterRecord(
            dlq_event_id=dlq_event_id,
            job_id=job.job_id,
            attempt_id=attempt.attempt_id,
            trace_id=trace_id,
            queue_name=queue_name,
            reason_code=reason_code,
            reason_message=reason_message,
            retry_count=attempt.attempt_number,
            payload_snapshot=payload_snapshot,
            first_seen_at=now,
            last_seen_at=now,
            retention_until=retention_until,
        ),
    )
