"""MongoDB repositories. Collections, field names and indexes are documented in docs/database-schemas.md."""

from collections.abc import Collection, Sequence
from datetime import datetime, timedelta

from pymongo import IndexModel, ReplaceOne, ReturnDocument

from ..kernel.constants import FINISHED_JOB_STATUSES, AttemptStatus, JobStatus, OutboxStatus
from ..kernel.observability import TelemetryEvent, telemetry_event_adapter
from ..kernel.records import AuditEventRecord, OutboxRecord
from ..processing.models import (
    ArtifactRecord,
    AttemptRecord,
    DeadLetterRecord,
    DocumentRecord,
    JobRecord,
    ResultRecord,
    StorageReference,
)
from .mongo import Document, MongoCollection, MongoProvider


def _index(*keys: str, unique: bool = False) -> IndexModel:
    """Index by field names; a leading "-" means descending."""
    return IndexModel([(key.lstrip("-"), -1 if key.startswith("-") else 1) for key in keys], unique=unique)


def _expires_at_retention() -> IndexModel:
    return IndexModel([("retentionUntil", 1)], expireAfterSeconds=0)


class MongoDocumentRepository:
    def __init__(self, provider: MongoProvider) -> None:
        self._collection = MongoCollection(
            provider,
            "documents",
            # No TTL here: the record stays, and the file has to be deleted before it is forgotten.
            [
                _index("documentId", unique=True),
                _index("hash", unique=True),
                _index("-createdAt"),
                _index("originalDeletedAt", "retentionUntil"),
            ],
        )

    async def find_by_hash(self, hash: str) -> DocumentRecord | None:
        return self._to_record(await self._collection.find_one({"hash": hash}))

    async def find_by_id(self, document_id: str) -> DocumentRecord | None:
        return self._to_record(await self._collection.find_one({"documentId": document_id}))

    async def list_by_ids(self, document_ids: Collection[str]) -> list[DocumentRecord]:
        stored = await self._collection.find({"documentId": {"$in": [*document_ids]}}, [("documentId", 1)])
        return [record for item in stored if (record := self._to_record(item)) is not None]

    async def save(self, document: DocumentRecord) -> None:
        await self._collection.upsert({"documentId": document.document_id}, self._to_stored(document))

    async def replace_if_revision(self, document: DocumentRecord, revision: int) -> bool:
        # Records written before the revision existed do not have the field.
        expected: object = revision if revision else {"$in": [0, None]}
        return await self._collection.replace_existing(
            {"documentId": document.document_id, "revision": expected}, self._to_stored(document)
        )

    async def list_due_for_deletion(self, now: datetime) -> list[DocumentRecord]:
        stored = await self._collection.find(
            {
                "$or": [
                    {"originalDeletedAt": None, "retentionUntil": {"$lte": now}},
                    {"originalDeletedAt": {"$ne": None}, "storageObjectKey": {"$ne": None}},
                ]
            },
            [("retentionUntil", 1)],
        )
        return [record for item in stored if (record := self._to_record(item)) is not None]

    @staticmethod
    def _to_stored(document: DocumentRecord) -> Document:
        stored = document.to_document()
        stored.pop("storageReference", None)
        reference = document.storage_reference
        if reference is not None:
            stored["storageBucket"] = reference.bucket
            stored["storageObjectKey"] = reference.object_key
            if reference.version_id is not None:
                stored["storageVersionId"] = reference.version_id
        return stored

    @staticmethod
    def _to_record(stored: Document | None) -> DocumentRecord | None:
        if stored is None:
            return None
        reference = None
        if stored.get("storageObjectKey") is not None:
            reference = StorageReference(
                bucket=stored["storageBucket"],
                object_key=stored["storageObjectKey"],
                version_id=stored.get("storageVersionId"),
            )
        return DocumentRecord.model_validate({**stored, "storageReference": reference})


class MongoJobRepository:
    def __init__(self, provider: MongoProvider) -> None:
        self._collection = MongoCollection(
            provider,
            "processing_jobs",
            [
                _index("jobId", unique=True),
                _index("documentId"),
                _index("status", "-acceptedAt", "-jobId"),
                _index("requestedMode"),
                _index("pipelineVersion"),
                _index("-acceptedAt", "-jobId"),
            ],
        )

    async def find_by_id(self, job_id: str) -> JobRecord | None:
        stored = await self._collection.find_one({"jobId": job_id})
        return None if stored is None else JobRecord.model_validate(stored)

    async def save(self, job: JobRecord) -> None:
        await self._collection.upsert({"jobId": job.job_id}, job.to_document())

    async def update_if_status(self, job: JobRecord, current: Collection[JobStatus]) -> bool:
        return await self._collection.replace_existing(
            {"jobId": job.job_id, "status": {"$in": [status.value for status in current]}}, job.to_document()
        )

    async def list_page(
        self, *, statuses: Collection[JobStatus], after: JobRecord | None, limit: int
    ) -> list[JobRecord]:
        query: Document = {}
        if statuses:
            query["status"] = {"$in": [status.value for status in statuses]}
        if after is not None:
            # The first condition alone is redundant, but it lets the index start at the right place.
            query["acceptedAt"] = {"$lte": after.accepted_at}
            query["$or"] = [
                {"acceptedAt": {"$lt": after.accepted_at}},
                {"acceptedAt": after.accepted_at, "jobId": {"$lt": after.job_id}},
            ]
        stored = await self._collection.find(query, [("acceptedAt", -1), ("jobId", -1)], limit)
        return [JobRecord.model_validate(item) for item in stored]

    async def list_all(self) -> list[JobRecord]:
        stored = await self._collection.find({}, [("acceptedAt", -1)])
        return [JobRecord.model_validate(item) for item in stored]

    async def has_unfinished(self, document_id: str) -> bool:
        finished = [status.value for status in FINISHED_JOB_STATUSES]
        query = {"documentId": document_id, "status": {"$nin": finished}}
        return await self._collection.find_one(query) is not None


class MongoAttemptRepository:
    def __init__(self, provider: MongoProvider) -> None:
        self._collection = MongoCollection(
            provider,
            "job_attempts",
            [
                _index("attemptId", unique=True),
                _index("jobId", "attemptNumber", unique=True),
                _index("status"),
                _index("pipelineVersion"),
            ],
        )

    async def find_by_id(self, attempt_id: str) -> AttemptRecord | None:
        stored = await self._collection.find_one({"attemptId": attempt_id})
        return None if stored is None else AttemptRecord.model_validate(stored)

    async def save(self, attempt: AttemptRecord) -> None:
        await self._collection.upsert({"attemptId": attempt.attempt_id}, attempt.to_document())

    async def update_if_status(self, attempt: AttemptRecord, current: Collection[AttemptStatus]) -> bool:
        return await self._collection.replace_existing(
            {"attemptId": attempt.attempt_id, "status": {"$in": [status.value for status in current]}},
            attempt.to_document(),
        )

    async def list_by_job_id(self, job_id: str) -> list[AttemptRecord]:
        stored = await self._collection.find({"jobId": job_id}, [("attemptNumber", 1)])
        return [AttemptRecord.model_validate(item) for item in stored]


class MongoResultRepository:
    def __init__(self, provider: MongoProvider) -> None:
        self._collection = MongoCollection(
            provider,
            "processing_results",
            [
                _index("resultId", unique=True),
                _index("jobId", unique=True),
                _index("compatibilityKey", "-createdAt"),
                _index("documentId"),
                _index("status"),
                _expires_at_retention(),
            ],
        )

    async def find_by_job_id(self, job_id: str) -> ResultRecord | None:
        stored = await self._collection.find_one({"jobId": job_id})
        return None if stored is None else ResultRecord.model_validate(stored)

    async def find_by_compatibility_key(self, compatibility_key: str) -> ResultRecord | None:
        reusable = [JobStatus.COMPLETED.value, JobStatus.PARTIAL.value]
        stored = await self._collection.find_one(
            {"compatibilityKey": compatibility_key, "status": {"$in": reusable}}, [("createdAt", -1)]
        )
        return None if stored is None else ResultRecord.model_validate(stored)

    async def save(self, result: ResultRecord) -> None:
        await self._collection.upsert({"jobId": result.job_id}, result.to_document())


class MongoArtifactRepository:
    def __init__(self, provider: MongoProvider) -> None:
        self._collection = MongoCollection(
            provider,
            "page_artifacts",
            [
                _index("artifactId", unique=True),
                _index("jobId", "createdAt"),
                _index("documentId"),
                _expires_at_retention(),
            ],
        )

    async def save_many(self, artifacts: Sequence[ArtifactRecord]) -> None:
        if not artifacts:
            return
        collection = await self._collection.raw()
        await collection.bulk_write(
            [
                ReplaceOne({"artifactId": artifact.artifact_id}, artifact.to_document(), upsert=True)
                for artifact in artifacts
            ],
            session=self._collection.session,
        )

    async def find_by_id(self, artifact_id: str) -> ArtifactRecord | None:
        stored = await self._collection.find_one({"artifactId": artifact_id})
        return None if stored is None else ArtifactRecord.model_validate(stored)

    async def list_by_job_id(self, job_id: str) -> list[ArtifactRecord]:
        stored = await self._collection.find({"jobId": job_id}, [("pageNumber", 1), ("createdAt", 1)])
        return [ArtifactRecord.model_validate(item) for item in stored]


class MongoDeadLetterRepository:
    def __init__(self, provider: MongoProvider) -> None:
        self._collection = MongoCollection(
            provider,
            "dead_letter_events",
            [
                _index("dlqEventId", unique=True),
                _index("jobId"),
                _index("reasonCode"),
                _index("traceId"),
                _expires_at_retention(),
            ],
        )

    async def save(self, record: DeadLetterRecord) -> None:
        await self._collection.upsert({"dlqEventId": record.dlq_event_id}, record.to_document())

    async def find_by_id(self, dlq_event_id: str) -> DeadLetterRecord | None:
        stored = await self._collection.find_one({"dlqEventId": dlq_event_id})
        return None if stored is None else DeadLetterRecord.model_validate(stored)

    async def list_all(self) -> list[DeadLetterRecord]:
        return await self._find({})

    async def list_by_job_id(self, job_id: str) -> list[DeadLetterRecord]:
        return await self._find({"jobId": job_id})

    async def list_by_trace_id(self, trace_id: str) -> list[DeadLetterRecord]:
        return await self._find({"traceId": trace_id})

    async def _find(self, query: Document) -> list[DeadLetterRecord]:
        stored = await self._collection.find(query, [("lastSeenAt", -1)])
        return [DeadLetterRecord.model_validate(item) for item in stored]


class MongoAuditRepository:
    def __init__(self, provider: MongoProvider) -> None:
        self._collection = MongoCollection(
            provider,
            "audit_events",
            [
                _index("eventId", unique=True),
                _index("eventType"),
                _index("aggregateType", "aggregateId"),
                _index("traceId"),
                _index("-createdAt"),
                _expires_at_retention(),
            ],
        )

    async def record(self, event: AuditEventRecord) -> None:
        await self._collection.upsert({"eventId": event.event_id}, event.to_document())

    async def list_all(self) -> list[AuditEventRecord]:
        return await self._find({})

    async def list_by_job_id(self, job_id: str) -> list[AuditEventRecord]:
        return await self._find({"$or": [{"aggregateId": job_id}, {"metadata.jobId": job_id}]})

    async def list_by_trace_id(self, trace_id: str) -> list[AuditEventRecord]:
        return await self._find({"traceId": trace_id})

    async def _find(self, query: Document) -> list[AuditEventRecord]:
        stored = await self._collection.find(query, [("createdAt", -1)])
        return [AuditEventRecord.model_validate(item) for item in stored]


class MongoTelemetryRepository:
    def __init__(self, provider: MongoProvider) -> None:
        self._collection = MongoCollection(
            provider,
            "telemetry_events",
            [
                _index("telemetryEventId", unique=True),
                _index("jobId", "occurredAt"),
                _index("traceId", "occurredAt"),
                _index("attemptId", "occurredAt"),
                _index("serviceName", "occurredAt"),
                _expires_at_retention(),
            ],
        )

    async def save(self, event: TelemetryEvent) -> None:
        await self._collection.upsert({"telemetryEventId": event.telemetry_event_id}, event.to_document())

    async def list_by_job_id(self, job_id: str) -> list[TelemetryEvent]:
        return await self._find({"jobId": job_id})

    async def list_by_trace_id(self, trace_id: str) -> list[TelemetryEvent]:
        return await self._find({"traceId": trace_id})

    async def list_by_attempt_id(self, attempt_id: str) -> list[TelemetryEvent]:
        return await self._find({"attemptId": attempt_id})

    async def _find(self, query: Document) -> list[TelemetryEvent]:
        stored = await self._collection.find(query, [("occurredAt", 1)])
        return [telemetry_event_adapter.validate_python(item) for item in stored]


class MongoOutboxRepository:
    def __init__(self, provider: MongoProvider) -> None:
        self._collection = MongoCollection(
            provider,
            "queue_publication_outbox",
            [
                _index("outboxId", unique=True),
                _index("ownerService", "status", "availableAt"),
                _index("jobId", "-createdAt"),
                _index("attemptId", "-createdAt"),
                _index("leaseExpiresAt"),
                _expires_at_retention(),
            ],
        )

    async def save(self, record: OutboxRecord) -> None:
        await self._collection.upsert({"outboxId": record.outbox_id}, record.to_document())

    async def find_by_id(self, outbox_id: str) -> OutboxRecord | None:
        stored = await self._collection.find_one({"outboxId": outbox_id})
        return None if stored is None else OutboxRecord.model_validate(stored)

    async def find_latest_by_job_id(self, job_id: str) -> OutboxRecord | None:
        stored = await self._collection.find_one({"jobId": job_id}, [("createdAt", -1)])
        return None if stored is None else OutboxRecord.model_validate(stored)

    async def list_all(self) -> list[OutboxRecord]:
        stored = await self._collection.find({}, [("createdAt", -1)])
        return [OutboxRecord.model_validate(item) for item in stored]

    async def claim_available(
        self, *, owner_service: str, now: datetime, limit: int, lease_ms: int, lease_owner: str
    ) -> list[OutboxRecord]:
        collection = await self._collection.raw()
        claimed: list[OutboxRecord] = []
        while len(claimed) < limit:
            stored = await collection.find_one_and_update(
                {
                    "ownerService": owner_service,
                    "status": OutboxStatus.PENDING.value,
                    "availableAt": {"$lte": now},
                    # {"leaseExpiresAt": None} matches both a missing field and a stored null.
                    "$or": [{"leaseExpiresAt": {"$lte": now}}, {"leaseExpiresAt": None}],
                },
                {
                    "$set": {
                        "leaseOwner": lease_owner,
                        "leaseExpiresAt": now + timedelta(milliseconds=lease_ms),
                        "updatedAt": now,
                    },
                    "$inc": {"publishAttempts": 1},
                },
                sort=[("createdAt", 1)],
                return_document=ReturnDocument.AFTER,
                session=self._collection.session,
            )
            if stored is None:
                break
            claimed.append(OutboxRecord.model_validate(stored))
        return claimed
