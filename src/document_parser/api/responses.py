"""Public contract of the API. Built from the records, whose extra fields are left out."""

from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import Field

from ..kernel.records import (
    AuditActor,
    Metadata,
    OutboxDispatchKind,
    OutboxFlowType,
    TemplateChoice,
    TemplateMatchSnapshot,
)
from ..kernel.serialization import Record


class Response(Record):
    @classmethod
    def of(cls, record: Record) -> Self:
        return cls.model_validate(record.to_document())


class ErrorResponse(Response):
    error_code: str
    message: str
    metadata: Metadata | None = None


class HealthResponse(Response):
    status: Literal["ok"] = "ok"
    service: str
    runtime_mode: Literal["memory", "real"]
    timestamp: datetime


type ChosenTemplate = Annotated[
    TemplateChoice | None, Field(description="Present only when the submission chose a template.")
]


class JobResponse(Response):
    job_id: str
    document_id: str
    status: str
    requested_mode: str
    pipeline_version: str
    output_version: str
    reused_result: bool
    template: ChosenTemplate = None
    created_at: datetime


class ResultBase(Response):
    job_id: str
    document_id: str
    status: str
    requested_mode: str
    pipeline_version: str
    output_version: str
    confidence: float
    warnings: list[str]
    payload: str


class ResultResponse(ResultBase):
    template_match: Annotated[
        TemplateMatchSnapshot | None,
        Field(
            description="Present when the submission chose a template (SELECTED) or the worker "
            "classified the text (TEMPLATE_CLASSIFICATION_MODE != disabled)."
        ),
    ] = None


class SubmitAndWaitResponse(Response):
    job: JobResponse
    result: ResultResponse


class JobSummary(Response):
    job_id: str
    document_id: str
    status: str
    requested_mode: str
    priority: str
    queue_name: str
    pipeline_version: str
    output_version: str
    reused_result: bool
    force_reprocess: bool
    template: ChosenTemplate = None
    warnings: list[str]
    error_code: str | None = None
    error_message: str | None = None
    accepted_at: datetime
    queued_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class AttemptSummary(Response):
    attempt_id: str
    attempt_number: int
    status: str
    pipeline_version: str
    fallback_used: bool
    fallback_reason: str | None = None
    prompt_version: str | None = None
    model_version: str | None = None
    normalization_version: str | None = None
    latency_ms: int | None = None
    error_code: str | None = None
    error_details: Metadata | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime


class ResultDetails(ResultBase):
    engine_used: str
    total_latency_ms: int
    prompt_version: str | None = None
    model_version: str | None = None
    normalization_version: str | None = None
    created_at: datetime
    updated_at: datetime


class QueuePublication(Response):
    outbox_id: str
    status: str
    owner_service: str
    flow_type: OutboxFlowType
    dispatch_kind: OutboxDispatchKind
    queue_name: str
    attempt_id: str
    retry_attempt: int | None = None
    publish_attempts: int
    available_at: datetime
    last_error: str | None = None
    published_at: datetime | None = None
    updated_at: datetime
    created_at: datetime


class AuditEvent(Response):
    event_id: str
    event_type: str
    aggregate_type: str | None = None
    aggregate_id: str | None = None
    trace_id: str
    actor: AuditActor
    metadata: Metadata | None = None
    redacted_payload: Metadata | None = None
    created_at: datetime


class DeadLetter(Response):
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


class Artifact(Response):
    artifact_id: str
    artifact_type: str
    page_number: int | None = None
    mime_type: str
    storage_bucket: str
    storage_object_key: str
    metadata: Metadata | None = None
    preview_text: str | None = None
    created_at: datetime
    retention_until: datetime


class Telemetry(Response):
    """Fields after `occurred_at` depend on the kind: log, metric or span."""

    telemetry_event_id: str
    kind: Literal["log", "metric", "span"]
    service_name: str
    trace_id: str | None = None
    job_id: str | None = None
    document_id: str | None = None
    attempt_id: str | None = None
    operation: str | None = None
    occurred_at: datetime
    level: str | None = None
    message: str | None = None
    context: str | None = None
    data: Metadata | None = None
    metric_kind: str | None = None
    name: str | None = None
    value: float | None = None
    tags: dict[str, str] | None = None
    span_name: str | None = None
    attributes: Metadata | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    status: str | None = None
    error_message: str | None = None


class TimelineItem(Response):
    source: Literal["job", "attempt", "result", "outbox", "audit", "dead_letter", "telemetry"]
    occurred_at: datetime
    title: str
    detail: str
    trace_id: str | None = None
    attempt_id: str | None = None
    service_name: str | None = None


class OperationalContext(Response):
    summary: JobSummary
    attempts: list[AttemptSummary]
    result: ResultDetails | None = None
    queue_publication: QueuePublication | None = None
    audit_events: list[AuditEvent]
    dead_letters: list[DeadLetter]
    artifacts: list[Artifact]
    telemetry_events: list[Telemetry]
    trace_ids: list[str]
    timeline: list[TimelineItem]
