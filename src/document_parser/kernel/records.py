"""Records shared by the processing, template and operational contexts."""

from datetime import datetime
from typing import Any, Literal

from .constants import JobStatus, OutboxStatus, PointReason, Role
from .serialization import Record

type Metadata = dict[str, Any]


class AuditActor(Record):
    actor_id: str
    role: Role


class AuditEventRecord(Record):
    event_id: str
    event_type: str
    aggregate_type: str | None = None
    aggregate_id: str | None = None
    trace_id: str
    actor: AuditActor
    metadata: Metadata | None = None
    redacted_payload: Metadata | None = None
    created_at: datetime
    retention_until: datetime


class JobMessageBase(Record):
    document_id: str
    job_id: str
    attempt_id: str
    trace_id: str
    requested_mode: str
    pipeline_version: str


class JobRequestedMessage(JobMessageBase):
    published_at: str


type OutboxFlowType = Literal["submission", "reprocess", "replay", "retry"]
type OutboxDispatchKind = Literal["publish_requested", "publish_retry"]


class OutboxRecord(Record):
    """Message waiting to be published to the queue (transactional outbox)."""

    outbox_id: str
    owner_service: str
    flow_type: OutboxFlowType
    dispatch_kind: OutboxDispatchKind
    retry_attempt: int | None = None
    job_id: str
    document_id: str
    attempt_id: str
    queue_name: str
    message_base: JobMessageBase
    finalization_metadata: Metadata | None = None
    status: OutboxStatus
    publish_attempts: int
    available_at: datetime
    lease_owner: str | None = None
    lease_expires_at: datetime | None = None
    last_error: str | None = None
    published_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    retention_until: datetime | None = None


class ArtifactReference(Record):
    artifact_id: str
    artifact_type: str
    storage_bucket: str
    storage_object_key: str
    mime_type: str
    page_number: int | None = None
    metadata: Metadata | None = None


class TemplateFieldValue(Record):
    key: str
    label: str
    type: Literal["TEXT", "DATE", "NUMBER"]
    required: bool
    status: Literal["FOUND", "MISSING", "ILLEGIBLE", "INVALID"]
    value: str | int | float | None = None
    raw_value: str | None = None
    handwritten: bool


class PointReading(Record):
    """What was read in one point of interest: a field or a question of the chosen template."""

    key: str
    label: str
    kind: Literal["FIELD", "QUESTION"]
    required: bool
    status: Literal["CERTAIN", "DOUBTFUL", "UNREAD"]
    blank: bool = False
    """Empty on the paper. It is a certain reading, unlike UNREAD."""
    value: str | int | float | list[str] | None = None
    """Questions with several answers have a list."""
    raw_value: str | None = None
    candidates: list[str] | None = None
    """Options that look marked in a doubtful question: the system does not choose one."""
    confidence: float | None = None
    engine: str | None = None
    warnings: list[str]
    reason: PointReason | None = None
    crop_artifact_id: str | None = None
    """Image to check a point that is not certain. The API turns it into a link."""


class PointSummary(Record):
    total: int
    certain: int
    doubtful: int
    unread: int


class TemplateChoice(Record):
    """Template chosen in the submission, with the version published at that moment (ADR 0004)."""

    template_id: str
    template_version: int


class TemplateMatchSnapshot(Record):
    """Immutable snapshot of what a template read, stored with the processing result.

    SELECTED: the template was chosen in the submission and has points and summary. The other
    statuses come from the classification of the text and have fields.
    """

    status: Literal["SELECTED", "MATCHED", "UNKNOWN", "AMBIGUOUS"]
    reason: Literal["NO_PUBLISHED_TEMPLATES", "NO_TEMPLATE_MATCHED", "TIED_TEMPLATES"] | None = None
    template_id: str | None = None
    template_name: str | None = None
    template_version: int | None = None
    score: float | None = None
    matched_anchors: list[str] | None = None
    fields: list[TemplateFieldValue] | None = None
    points: list[PointReading] | None = None
    summary: PointSummary | None = None
    missing_required: list[str]
    classified_at: str


class ProcessingOutcome(Record):
    """What the extraction pipeline produced for one attempt."""

    status: Literal[JobStatus.COMPLETED, JobStatus.PARTIAL]
    engine_used: str
    confidence: float
    warnings: list[str]
    payload: str
    artifacts: list[ArtifactReference]
    fallback_used: bool
    fallback_reason: str | None = None
    prompt_version: str | None = None
    model_version: str | None = None
    normalization_version: str | None = None
    total_latency_ms: int
    template_match: TemplateMatchSnapshot | None = None
