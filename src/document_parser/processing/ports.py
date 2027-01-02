"""What the API and the worker need from the outside world."""

from collections.abc import Awaitable, Callable, Collection, Sequence
from datetime import datetime
from typing import Protocol

from ..kernel.audit import AuditSink, IdGenerator
from ..kernel.constants import AttemptStatus, JobStatus
from ..kernel.observability import TelemetryEvent, TelemetrySink
from ..kernel.records import AuditEventRecord, JobRequestedMessage, OutboxRecord
from .models import (
    ArtifactRecord,
    AttemptRecord,
    DeadLetterRecord,
    DocumentRecord,
    JobRecord,
    ResultRecord,
    StorageReference,
)

__all__ = ["IdGenerator"]


class Clock(Protocol):
    def now(self) -> datetime: ...


class BinaryStorage(Protocol):
    async def store_original(self, *, document_id: str, mime_type: str, content: bytes) -> StorageReference:
        """Every call uses a new key, so deleting an old file never reaches a newer one."""
        ...

    async def store_crop(self, *, job_id: str, name: str, content: bytes) -> StorageReference:
        """PNG that shows a piece of a document. The storage deletes it by itself when it expires."""
        ...

    async def read(self, reference: StorageReference) -> bytes: ...

    async def delete(self, reference: StorageReference) -> None: ...


class DocumentRepository(Protocol):
    async def find_by_hash(self, hash: str) -> DocumentRecord | None: ...

    async def find_by_id(self, document_id: str) -> DocumentRecord | None: ...

    async def list_by_ids(self, document_ids: Collection[str]) -> list[DocumentRecord]:
        """In any order, without the ones that do not exist."""
        ...

    async def save(self, document: DocumentRecord) -> None: ...

    async def replace_if_revision(self, document: DocumentRecord, revision: int) -> bool:
        """Replaces the record only if the stored one is still at `revision`."""
        ...

    async def list_due_for_deletion(self, now: datetime) -> list[DocumentRecord]:
        """Originals past their deadline, and the ones whose deletion did not finish."""
        ...


class JobRepository(Protocol):
    async def find_by_id(self, job_id: str) -> JobRecord | None: ...

    async def save(self, job: JobRecord) -> None: ...

    async def update_if_status(self, job: JobRecord, current: Collection[JobStatus]) -> bool:
        """Replaces the job only if the stored status is one of `current`."""
        ...

    async def list_page(
        self, *, statuses: Collection[JobStatus], after: JobRecord | None, limit: int
    ) -> list[JobRecord]:
        """Newest first. No statuses means all of them; `after` is the last job of the previous page."""
        ...

    async def list_all(self) -> list[JobRecord]: ...

    async def has_unfinished(self, document_id: str) -> bool:
        """A job of the document is still waiting, processing or scheduled to retry."""
        ...


class AttemptRepository(Protocol):
    async def find_by_id(self, attempt_id: str) -> AttemptRecord | None: ...

    async def save(self, attempt: AttemptRecord) -> None: ...

    async def update_if_status(self, attempt: AttemptRecord, current: Collection[AttemptStatus]) -> bool:
        """Replaces the attempt only if the stored status is one of `current`."""
        ...

    async def list_by_job_id(self, job_id: str) -> list[AttemptRecord]: ...


class ResultRepository(Protocol):
    async def find_by_job_id(self, job_id: str) -> ResultRecord | None: ...

    async def find_by_compatibility_key(self, compatibility_key: str) -> ResultRecord | None:
        """Newest COMPLETED or PARTIAL result with this key."""
        ...

    async def save(self, result: ResultRecord) -> None: ...


class ArtifactRepository(Protocol):
    async def save_many(self, artifacts: Sequence[ArtifactRecord]) -> None: ...

    async def find_by_id(self, artifact_id: str) -> ArtifactRecord | None: ...

    async def list_by_job_id(self, job_id: str) -> list[ArtifactRecord]: ...


class DeadLetterRepository(Protocol):
    async def save(self, record: DeadLetterRecord) -> None: ...

    async def find_by_id(self, dlq_event_id: str) -> DeadLetterRecord | None: ...

    async def list_all(self) -> list[DeadLetterRecord]: ...

    async def list_by_job_id(self, job_id: str) -> list[DeadLetterRecord]: ...

    async def list_by_trace_id(self, trace_id: str) -> list[DeadLetterRecord]: ...


class OutboxRepository(Protocol):
    async def save(self, record: OutboxRecord) -> None: ...

    async def find_by_id(self, outbox_id: str) -> OutboxRecord | None: ...

    async def find_latest_by_job_id(self, job_id: str) -> OutboxRecord | None: ...

    async def list_all(self) -> list[OutboxRecord]: ...

    async def claim_available(
        self, *, owner_service: str, now: datetime, limit: int, lease_ms: int, lease_owner: str
    ) -> list[OutboxRecord]:
        """Leases pending records so that only one dispatcher publishes each of them."""
        ...


class AuditRepository(AuditSink, Protocol):
    async def list_all(self) -> list[AuditEventRecord]: ...

    async def list_by_job_id(self, job_id: str) -> list[AuditEventRecord]: ...

    async def list_by_trace_id(self, trace_id: str) -> list[AuditEventRecord]: ...


class TelemetryRepository(TelemetrySink, Protocol):
    async def list_by_job_id(self, job_id: str) -> list[TelemetryEvent]: ...

    async def list_by_trace_id(self, trace_id: str) -> list[TelemetryEvent]: ...

    async def list_by_attempt_id(self, attempt_id: str) -> list[TelemetryEvent]: ...


class JobPublisher(Protocol):
    async def publish_requested(self, message: JobRequestedMessage) -> None: ...

    async def publish_retry(self, message: JobRequestedMessage, retry_attempt: int) -> None: ...


class UnitOfWork(Protocol):
    async def run_in_transaction[T](self, work: Callable[[], Awaitable[T]]) -> T: ...
