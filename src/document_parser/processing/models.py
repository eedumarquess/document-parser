"""Records of the processing lifecycle: document, job, attempt, result, artifact and dead letter."""

from datetime import datetime
from typing import Literal

from ..kernel.constants import AttemptStatus, JobStatus
from ..kernel.records import (
    ArtifactReference,
    AuditActor,
    Metadata,
    TemplateChoice,
    TemplateMatchSnapshot,
)
from ..kernel.serialization import Record


class StorageReference(Record):
    bucket: str
    object_key: str
    version_id: str | None = None


class DocumentRecord(Record):
    document_id: str
    hash: str
    original_file_name: str | None = None
    """Removed with the original: it may carry the name of a person."""
    mime_type: str
    file_size_bytes: int
    page_count: int
    source_type: Literal["MULTIPART"] = "MULTIPART"
    storage_reference: StorageReference | None = None
    """None once the file is gone from the storage."""
    retention_until: datetime
    """Deadline of the original. The record itself stays."""
    original_deleted_at: datetime | None = None
    revision: int = 0
    """Changes on every write after the first, so that the cleanup never decides over a stale record."""
    created_at: datetime
    updated_at: datetime


class IngestionTransition(Record):
    status: JobStatus
    at: datetime


class JobRecord(Record):
    job_id: str
    document_id: str
    requested_mode: str
    priority: str
    queue_name: str
    status: JobStatus
    force_reprocess: bool
    reused_result: bool
    source_job_id: str | None = None
    source_result_id: str | None = None
    reprocess_of_job_id: str | None = None
    template: TemplateChoice | None = None
    """Fixed for the whole job, so its retries read with the same version."""
    pipeline_version: str
    output_version: str
    accepted_at: datetime
    queued_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    requested_by: AuditActor
    warnings: list[str]
    error_code: str | None = None
    error_message: str | None = None
    ingestion_transitions: list[IngestionTransition]
    created_at: datetime
    updated_at: datetime


class AttemptRecord(Record):
    attempt_id: str
    job_id: str
    attempt_number: int
    pipeline_version: str
    status: AttemptStatus
    fallback_used: bool
    fallback_reason: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    latency_ms: int | None = None
    normalization_version: str | None = None
    prompt_version: str | None = None
    model_version: str | None = None
    error_code: str | None = None
    error_details: Metadata | None = None
    created_at: datetime


class ResultRecord(Record):
    result_id: str
    job_id: str
    document_id: str
    compatibility_key: str
    status: Literal[JobStatus.COMPLETED, JobStatus.PARTIAL]
    requested_mode: str
    pipeline_version: str
    output_version: str
    confidence: float
    warnings: list[str]
    payload: str
    engine_used: str
    total_latency_ms: int
    prompt_version: str | None = None
    model_version: str | None = None
    normalization_version: str | None = None
    source_job_id: str | None = None
    template_match: TemplateMatchSnapshot | None = None
    created_at: datetime
    updated_at: datetime
    retention_until: datetime


class ArtifactRecord(ArtifactReference):
    document_id: str
    job_id: str
    created_at: datetime
    retention_until: datetime


class DeadLetterRecord(Record):
    dlq_event_id: str
    job_id: str
    attempt_id: str
    trace_id: str
    queue_name: str
    reason_code: str
    reason_message: str
    retry_count: int
    payload_snapshot: Metadata
    first_seen_at: datetime
    last_seen_at: datetime
    replayed_at: datetime | None = None
    retention_until: datetime
