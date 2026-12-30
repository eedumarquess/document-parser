import pytest

from document_parser.kernel.constants import (
    DEFAULT_OUTPUT_VERSION,
    DEFAULT_PIPELINE_VERSION,
    DEFAULT_PROCESSING_QUEUE_NAME,
    AttemptStatus,
    ErrorCode,
    ExtractionWarning,
    FallbackReason,
    JobStatus,
)
from document_parser.kernel.errors import ValidationError
from document_parser.processing.lifecycle import (
    complete_attempt,
    create_deduplicated_job,
    create_pending_attempt,
    create_reprocessing_job,
    fail_attempt,
    fail_attempt_publication,
    finalize_job_publication,
    mark_attempt_queued,
    mark_job_queued,
    move_to_dead_letter,
    record_job_error,
    reschedule_job_for_retry,
    start_attempt,
)
from document_parser.processing.models import AttemptRecord, JobRecord

from ..support import NOW, OWNER, build_outcome, build_result, publish_pending_job, queued_job, received_job


def statuses(job: JobRecord) -> list[JobStatus]:
    return [transition.status for transition in job.ingestion_transitions]


def pending_attempt(number: int = 1) -> AttemptRecord:
    return create_pending_attempt(
        attempt_id="attempt-1",
        job_id="job-1",
        attempt_number=number,
        pipeline_version=DEFAULT_PIPELINE_VERSION,
        now=NOW,
    )


def test_job_goes_from_received_to_queued_through_publish_pending() -> None:
    job = queued_job()
    assert job.status == JobStatus.QUEUED
    assert statuses(job) == ["RECEIVED", "VALIDATED", "STORED", "PUBLISH_PENDING", "QUEUED"]


def test_deduplicated_job_is_born_finished() -> None:
    job = create_deduplicated_job(
        job_id="job-2",
        document_id="doc-1",
        requested_mode="STANDARD",
        queue_name=DEFAULT_PROCESSING_QUEUE_NAME,
        pipeline_version=DEFAULT_PIPELINE_VERSION,
        output_version=DEFAULT_OUTPUT_VERSION,
        requested_by=OWNER,
        template=None,
        compatible_result=build_result(
            job_id="job-source", status=JobStatus.PARTIAL, warnings=["ILLEGIBLE_CONTENT"]
        ),
        now=NOW,
    )
    assert job.status == JobStatus.PARTIAL
    assert job.reused_result
    assert job.source_job_id == "job-source"
    assert job.finished_at == NOW
    assert JobStatus.DEDUPLICATED in statuses(job)
    assert JobStatus.QUEUED not in statuses(job)


def test_reprocessing_job_registers_its_origin() -> None:
    job = create_reprocessing_job(
        job_id="job-2",
        original=received_job().evolve(output_version="1.0.0"),
        queue_name=DEFAULT_PROCESSING_QUEUE_NAME,
        requested_by=OWNER,
        template=None,
        now=NOW,
    )
    assert job.status == JobStatus.REPROCESSED
    assert job.force_reprocess
    assert job.reprocess_of_job_id == "job-1"
    assert job.output_version == DEFAULT_OUTPUT_VERSION
    assert statuses(job) == ["RECEIVED", "REPROCESSED"]


def test_invalid_jump_is_rejected() -> None:
    with pytest.raises(ValidationError, match="Cannot mark job as queued"):
        mark_job_queued(received_job(), NOW)


def test_publication_does_not_move_back_a_job_the_worker_already_started() -> None:
    started, _ = start_attempt(publish_pending_job(), pending_attempt(), NOW)
    finalized = finalize_job_publication(started, NOW, NOW)
    assert finalized.status == JobStatus.PROCESSING
    assert finalized.queued_at == NOW
    assert statuses(finalized)[-1] == JobStatus.QUEUED


def test_publication_error_fails_the_job_and_the_attempt() -> None:
    job = record_job_error(
        publish_pending_job(),
        error_code=ErrorCode.TRANSIENT_FAILURE,
        error_message="publisher offline",
        now=NOW,
        status=JobStatus.FAILED,
    )
    assert job.status == JobStatus.FAILED
    assert job.finished_at == NOW
    assert statuses(job)[-2:] == ["PUBLISH_PENDING", "FAILED"]

    attempt = fail_attempt_publication(
        pending_attempt(),
        error_code=ErrorCode.TRANSIENT_FAILURE,
        error_details={"message": "publisher offline"},
        now=NOW,
    )
    assert attempt.status == AttemptStatus.FAILED
    assert attempt.error_details == {"message": "publisher offline"}
    assert attempt.finished_at == NOW


def test_retry_puts_the_job_back_in_publish_pending() -> None:
    started, _ = start_attempt(queued_job(), pending_attempt(), NOW)
    job = reschedule_job_for_retry(started, NOW)
    assert job.status == JobStatus.PUBLISH_PENDING
    assert job.queued_at is None


def test_attempt_completes_as_partial_with_version_stamps() -> None:
    job, attempt = start_attempt(publish_pending_job(), pending_attempt(), NOW)
    outcome = build_outcome(
        status=JobStatus.PARTIAL,
        warnings=[ExtractionWarning.ILLEGIBLE_CONTENT],
        fallback_used=True,
        fallback_reason=FallbackReason.CHECKBOX_AMBIGUOUS,
        prompt_version="git:prompt",
        model_version="git:model",
    )
    job, attempt = complete_attempt(job, attempt, outcome, NOW)
    assert job.status == JobStatus.PARTIAL
    assert attempt.status == AttemptStatus.PARTIAL
    assert (attempt.prompt_version, attempt.model_version) == ("git:prompt", "git:model")
    assert attempt.normalization_version == "git:norm"
    assert attempt.fallback_reason == FallbackReason.CHECKBOX_AMBIGUOUS


def test_timeout_marks_the_attempt_as_timed_out() -> None:
    _, attempt = start_attempt(queued_job(), pending_attempt(), NOW)
    failed = fail_attempt(attempt, error_code=ErrorCode.TIMEOUT, error_details={}, now=NOW)
    assert failed.status == AttemptStatus.TIMED_OUT


def test_exhausted_attempt_moves_to_the_dead_letter_queue() -> None:
    job, attempt = start_attempt(queued_job(), mark_attempt_queued(pending_attempt(3)), NOW)
    failed = fail_attempt(
        attempt,
        error_code=ErrorCode.TRANSIENT_FAILURE,
        error_details={"message": "temporary failure"},
        now=NOW,
    )
    job, moved, dead_letter = move_to_dead_letter(
        job,
        failed,
        dlq_event_id="dlq-1",
        trace_id="trace-1",
        queue_name=DEFAULT_PROCESSING_QUEUE_NAME,
        reason_code=ErrorCode.DLQ_ERROR,
        reason_message="retries exhausted",
        payload_snapshot={"jobId": job.job_id},
        retention_until=NOW,
        now=NOW,
    )
    assert job.status == JobStatus.FAILED
    assert moved.status == AttemptStatus.MOVED_TO_DLQ
    assert moved.error_details == {
        "message": "temporary failure",
        "movedToDlqAt": "2026-03-25T12:00:00.000Z",
        "reasonMessage": "retries exhausted",
    }
    assert dead_letter.reason_code == ErrorCode.DLQ_ERROR
    assert dead_letter.retry_count == 3
