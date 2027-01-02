"""In-memory repositories: the default local mode and the test doubles."""

from collections.abc import Awaitable, Callable, Collection, Sequence
from datetime import datetime, timedelta

from ..kernel.constants import FINISHED_JOB_STATUSES, AttemptStatus, JobStatus, OutboxStatus
from ..kernel.observability import TelemetryEvent
from ..kernel.records import AuditEventRecord, OutboxRecord
from ..processing.models import (
    ArtifactRecord,
    AttemptRecord,
    DeadLetterRecord,
    DocumentRecord,
    JobRecord,
    ResultRecord,
)


class InMemoryDocumentRepository:
    def __init__(self) -> None:
        self._documents: dict[str, DocumentRecord] = {}

    async def find_by_hash(self, hash: str) -> DocumentRecord | None:
        return next((document for document in self._documents.values() if document.hash == hash), None)

    async def find_by_id(self, document_id: str) -> DocumentRecord | None:
        return self._documents.get(document_id)

    async def list_by_ids(self, document_ids: Collection[str]) -> list[DocumentRecord]:
        return [document for document in self._documents.values() if document.document_id in document_ids]

    async def save(self, document: DocumentRecord) -> None:
        self._documents[document.document_id] = document

    async def replace_if_revision(self, document: DocumentRecord, revision: int) -> bool:
        stored = self._documents.get(document.document_id)
        if stored is None or stored.revision != revision:
            return False
        self._documents[document.document_id] = document
        return True

    async def list_due_for_deletion(self, now: datetime) -> list[DocumentRecord]:
        return [
            document
            for document in self._documents.values()
            if (document.original_deleted_at is None and document.retention_until <= now)
            or (document.original_deleted_at is not None and document.storage_reference is not None)
        ]


class InMemoryJobRepository:
    def __init__(self) -> None:
        self._jobs: dict[str, JobRecord] = {}

    async def find_by_id(self, job_id: str) -> JobRecord | None:
        return self._jobs.get(job_id)

    async def save(self, job: JobRecord) -> None:
        self._jobs[job.job_id] = job

    async def update_if_status(self, job: JobRecord, current: Collection[JobStatus]) -> bool:
        stored = self._jobs.get(job.job_id)
        if stored is None or stored.status not in current:
            return False
        self._jobs[job.job_id] = job
        return True

    async def list_page(
        self, *, statuses: Collection[JobStatus], after: JobRecord | None, limit: int
    ) -> list[JobRecord]:
        def position(job: JobRecord) -> tuple[datetime, str]:
            return job.accepted_at, job.job_id

        matching = [
            job
            for job in self._jobs.values()
            if (not statuses or job.status in statuses) and (after is None or position(job) < position(after))
        ]
        return sorted(matching, key=position, reverse=True)[:limit]

    async def list_all(self) -> list[JobRecord]:
        return list(self._jobs.values())

    async def has_unfinished(self, document_id: str) -> bool:
        return any(
            job.document_id == document_id and job.status not in FINISHED_JOB_STATUSES
            for job in self._jobs.values()
        )


class InMemoryAttemptRepository:
    def __init__(self) -> None:
        self._attempts: dict[str, AttemptRecord] = {}

    async def find_by_id(self, attempt_id: str) -> AttemptRecord | None:
        return self._attempts.get(attempt_id)

    async def save(self, attempt: AttemptRecord) -> None:
        self._attempts[attempt.attempt_id] = attempt

    async def update_if_status(self, attempt: AttemptRecord, current: Collection[AttemptStatus]) -> bool:
        stored = self._attempts.get(attempt.attempt_id)
        if stored is None or stored.status not in current:
            return False
        self._attempts[attempt.attempt_id] = attempt
        return True

    async def list_by_job_id(self, job_id: str) -> list[AttemptRecord]:
        return [attempt for attempt in self._attempts.values() if attempt.job_id == job_id]


class InMemoryResultRepository:
    """Keeps at most one result per job, like the unique index in MongoDB."""

    def __init__(self) -> None:
        self._results: dict[str, ResultRecord] = {}

    async def find_by_job_id(self, job_id: str) -> ResultRecord | None:
        return self._results.get(job_id)

    async def find_by_compatibility_key(self, compatibility_key: str) -> ResultRecord | None:
        matching = (item for item in self._results.values() if item.compatibility_key == compatibility_key)
        return max(matching, key=lambda item: item.created_at, default=None)

    async def save(self, result: ResultRecord) -> None:
        moved = [
            job_id
            for job_id, stored in self._results.items()
            if stored.result_id == result.result_id and job_id != result.job_id
        ]
        for job_id in moved:
            del self._results[job_id]
        self._results[result.job_id] = result


class InMemoryArtifactRepository:
    def __init__(self) -> None:
        self._artifacts: dict[str, ArtifactRecord] = {}

    async def save_many(self, artifacts: Sequence[ArtifactRecord]) -> None:
        self._artifacts.update({artifact.artifact_id: artifact for artifact in artifacts})

    async def find_by_id(self, artifact_id: str) -> ArtifactRecord | None:
        return self._artifacts.get(artifact_id)

    async def list_by_job_id(self, job_id: str) -> list[ArtifactRecord]:
        return [artifact for artifact in self._artifacts.values() if artifact.job_id == job_id]


class InMemoryDeadLetterRepository:
    def __init__(self) -> None:
        self._records: dict[str, DeadLetterRecord] = {}

    async def save(self, record: DeadLetterRecord) -> None:
        self._records[record.dlq_event_id] = record

    async def find_by_id(self, dlq_event_id: str) -> DeadLetterRecord | None:
        return self._records.get(dlq_event_id)

    async def list_by_job_id(self, job_id: str) -> list[DeadLetterRecord]:
        return [record for record in self._records.values() if record.job_id == job_id]

    async def list_by_trace_id(self, trace_id: str) -> list[DeadLetterRecord]:
        return [record for record in self._records.values() if record.trace_id == trace_id]

    async def list_all(self) -> list[DeadLetterRecord]:
        return list(self._records.values())


class InMemoryAuditRepository:
    def __init__(self) -> None:
        self._events: dict[str, AuditEventRecord] = {}

    async def record(self, event: AuditEventRecord) -> None:
        self._events[event.event_id] = event

    async def list_by_job_id(self, job_id: str) -> list[AuditEventRecord]:
        return [
            event
            for event in self._events.values()
            if event.aggregate_id == job_id or (event.metadata or {}).get("jobId") == job_id
        ]

    async def list_by_trace_id(self, trace_id: str) -> list[AuditEventRecord]:
        return [event for event in self._events.values() if event.trace_id == trace_id]

    async def list_all(self) -> list[AuditEventRecord]:
        return list(self._events.values())


class InMemoryTelemetryRepository:
    def __init__(self) -> None:
        self._events: dict[str, TelemetryEvent] = {}

    async def save(self, event: TelemetryEvent) -> None:
        self._events[event.telemetry_event_id] = event

    async def list_by_job_id(self, job_id: str) -> list[TelemetryEvent]:
        return [event for event in self._events.values() if event.job_id == job_id]

    async def list_by_trace_id(self, trace_id: str) -> list[TelemetryEvent]:
        return [event for event in self._events.values() if event.trace_id == trace_id]

    async def list_by_attempt_id(self, attempt_id: str) -> list[TelemetryEvent]:
        return [event for event in self._events.values() if event.attempt_id == attempt_id]


class InMemoryOutboxRepository:
    def __init__(self) -> None:
        self._records: dict[str, OutboxRecord] = {}

    async def save(self, record: OutboxRecord) -> None:
        self._records[record.outbox_id] = record

    async def find_by_id(self, outbox_id: str) -> OutboxRecord | None:
        return self._records.get(outbox_id)

    async def find_latest_by_job_id(self, job_id: str) -> OutboxRecord | None:
        matching = (record for record in self._records.values() if record.job_id == job_id)
        return max(matching, key=lambda record: record.created_at, default=None)

    async def claim_available(
        self, *, owner_service: str, now: datetime, limit: int, lease_ms: int, lease_owner: str
    ) -> list[OutboxRecord]:
        available = sorted(
            (
                record
                for record in self._records.values()
                if record.owner_service == owner_service
                and record.status == OutboxStatus.PENDING
                and record.available_at <= now
                and (record.lease_expires_at is None or record.lease_expires_at <= now)
            ),
            key=lambda record: record.created_at,
        )
        claimed = [
            record.evolve(
                lease_owner=lease_owner,
                lease_expires_at=now + timedelta(milliseconds=lease_ms),
                publish_attempts=record.publish_attempts + 1,
                updated_at=now,
            )
            for record in available[:limit]
        ]
        self._records.update({record.outbox_id: record for record in claimed})
        return claimed

    async def list_all(self) -> list[OutboxRecord]:
        return list(self._records.values())


class InMemoryUnitOfWork:
    """No rollback: enough for local use, where nothing fails between the writes."""

    async def run_in_transaction[T](self, work: Callable[[], Awaitable[T]]) -> T:
        return await work()
