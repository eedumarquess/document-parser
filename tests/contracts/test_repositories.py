"""The in-memory and the MongoDB adapters must behave the same way."""

from datetime import timedelta
from typing import Any

import pytest

from document_parser.infrastructure.dependencies import Dependencies
from document_parser.kernel.constants import JobStatus, OutboxStatus
from document_parser.kernel.errors import ConflictError, NotFoundError
from document_parser.kernel.observability import TelemetryLogEvent, TelemetryMetricEvent, TelemetrySpanEvent
from document_parser.kernel.records import AuditEventRecord, JobMessageBase, OutboxRecord
from document_parser.processing.models import ArtifactRecord, DeadLetterRecord, DocumentRecord, JobRecord
from document_parser.processing.outbox import PublicationFinalization, build_outbox_record

from ..real_infra import mongo_client
from ..support import (
    NOW,
    OWNER,
    build_attempt,
    build_document,
    build_message,
    build_result,
    in_memory_observability,
    published_template,
    queued_job,
)


@pytest.fixture(params=["memory", pytest.param("real", marks=pytest.mark.real_infra)])
def deps(request: pytest.FixtureRequest) -> Dependencies:
    if request.param == "memory":
        return Dependencies(observability=in_memory_observability())
    result: Dependencies = request.getfixturevalue("real_deps")
    return result


async def test_documents_are_unique_by_hash(deps: Dependencies) -> None:
    document = build_document()
    await deps.documents.save(document)
    assert await deps.documents.find_by_hash(document.hash) == document
    assert await deps.documents.find_by_id("doc-1") == document
    assert await deps.documents.find_by_id("doc-404") is None


async def test_jobs_and_attempts_are_replaced_by_id(deps: Dependencies) -> None:
    job, attempt = queued_job(), build_attempt(error_details={"message": "x", "nested": {"value": 1.5}})
    await deps.jobs.save(job)
    await deps.attempts.save(attempt)
    assert await deps.jobs.find_by_id("job-1") == job
    assert await deps.attempts.find_by_id("attempt-1") == attempt

    processing = job.evolve(status=JobStatus.PROCESSING, started_at=NOW)
    assert await deps.jobs.update_if_status(processing, [JobStatus.QUEUED])
    assert not await deps.jobs.update_if_status(job, [JobStatus.QUEUED])
    assert await deps.jobs.list_all() == [processing]

    second = build_attempt(attempt_id="attempt-2", attempt_number=2)
    await deps.attempts.save(second)
    assert await deps.attempts.list_by_job_id("job-1") == [attempt, second]


async def test_a_document_is_replaced_only_at_the_expected_revision(deps: Dependencies) -> None:
    document = build_document()
    await deps.documents.save(document)
    renewed = document.evolve(revision=1, retention_until=NOW + timedelta(days=60))
    assert await deps.documents.replace_if_revision(renewed, 0)
    assert not await deps.documents.replace_if_revision(document.evolve(revision=5), 0)
    assert await deps.documents.find_by_id("doc-1") == renewed


async def test_documents_due_for_deletion(deps: Dependencies) -> None:
    def document(number: int, **changes: Any) -> DocumentRecord:
        return build_document(document_id=f"doc-{number}", hash=f"sha256:{number}", **changes)

    expired = document(1, retention_until=NOW)
    current = document(2, retention_until=NOW + timedelta(seconds=1))
    unfinished = document(3, original_deleted_at=NOW, original_file_name=None)
    forgotten = document(4, original_deleted_at=NOW, original_file_name=None, storage_reference=None)
    for each in (expired, current, unfinished, forgotten):
        await deps.documents.save(each)

    due = await deps.documents.list_due_for_deletion(NOW)
    assert sorted(due, key=lambda item: item.document_id) == [expired, unfinished]
    assert await deps.documents.find_by_id("doc-4") == forgotten


async def test_unfinished_jobs_of_a_document(deps: Dependencies) -> None:
    job = queued_job()
    for status in (JobStatus.COMPLETED, JobStatus.PARTIAL, JobStatus.FAILED):
        await deps.jobs.save(job.evolve(status=status))
        assert not await deps.jobs.has_unfinished("doc-1")
    for status in (JobStatus.PUBLISH_PENDING, JobStatus.QUEUED, JobStatus.PROCESSING):
        await deps.jobs.save(job.evolve(status=status))
        assert await deps.jobs.has_unfinished("doc-1")
    assert not await deps.jobs.has_unfinished("doc-2")


async def test_documents_by_ids_ignore_the_missing_ones(deps: Dependencies) -> None:
    documents = [build_document(document_id=f"doc-{n}", hash=f"sha256:{n}") for n in (1, 2, 3)]
    for document in documents:
        await deps.documents.save(document)
    found = await deps.documents.list_by_ids({"doc-1", "doc-3", "doc-404"})
    assert sorted(found, key=lambda document: document.document_id) == [documents[0], documents[2]]
    assert await deps.documents.list_by_ids([]) == []


async def test_job_pages_go_from_the_newest_to_the_oldest(deps: Dependencies) -> None:
    def job(number: int, minutes: int, status: JobStatus) -> JobRecord:
        return queued_job(f"job-{number}").evolve(status=status, accepted_at=NOW + timedelta(minutes=minutes))

    queued, failed, completed = JobStatus.QUEUED, JobStatus.FAILED, JobStatus.COMPLETED
    # 2, 3 and 4 were accepted in the same instant: the id decides.
    jobs = {
        1: job(1, 9, queued),
        2: job(2, 5, failed),
        3: job(3, 5, completed),
        4: job(4, 5, failed),
        5: job(5, 0, queued),
    }
    for number in (3, 1, 5, 4, 2):
        await deps.jobs.save(jobs[number])

    async def read(*statuses: JobStatus, after: int | None = None, limit: int = 10) -> list[str]:
        last = None if after is None else jobs[after]
        page = await deps.jobs.list_page(statuses=statuses, after=last, limit=limit)
        return [item.job_id for item in page]

    assert await read() == ["job-1", "job-4", "job-3", "job-2", "job-5"]
    assert await read(limit=2) == ["job-1", "job-4"]
    assert await read(after=4, limit=2) == ["job-3", "job-2"]
    assert await read(after=2, limit=2) == ["job-5"]
    assert await read(after=5) == []
    assert await read(failed) == ["job-4", "job-2"]
    assert await read(failed, queued, after=4) == ["job-2", "job-5"]
    # The last job of a page may change status before the next page is asked.
    assert await read(queued, after=3) == ["job-5"]


@pytest.mark.real_infra
@pytest.mark.parametrize("statuses", [[], [JobStatus.FAILED], [JobStatus.QUEUED, JobStatus.FAILED]])
async def test_a_page_of_jobs_reads_only_what_it_returns(
    real_deps: Dependencies, statuses: list[JobStatus]
) -> None:
    for number in range(40):
        status = (JobStatus.QUEUED, JobStatus.FAILED, JobStatus.COMPLETED)[number % 3]
        accepted_at = NOW + timedelta(minutes=number)
        await real_deps.jobs.save(
            queued_job(f"job-{number:02}").evolve(status=status, accepted_at=accepted_at)
        )
    after = await real_deps.jobs.find_by_id("job-30")
    async with mongo_client() as client:
        database = client.get_default_database()
        await database.command("profile", 2)
        assert len(await real_deps.jobs.list_page(statuses=statuses, after=after, limit=5)) == 5
        await database.command("profile", 0)
        [query] = await database["system.profile"].find({"op": "query", "command.limit": 5}).to_list()
    assert "hasSortStage" not in query
    # Each status is a walk in the index, which fetches the cursor or reads one job ahead.
    # Without the index, it would examine at least the 10 older jobs with one status.
    assert query["docsExamined"] <= 5 + 2 * max(1, len(statuses))


async def test_one_result_per_job_and_the_newest_compatible_one_wins(deps: Dependencies) -> None:
    await deps.results.save(build_result(payload="first"))
    await deps.results.save(build_result(payload="second"))
    stored = await deps.results.find_by_job_id("job-1")
    assert stored is not None
    assert stored.payload == "second"

    newer = build_result(result_id="result-2", job_id="job-2", created_at=NOW + timedelta(minutes=1))
    await deps.results.save(newer)
    assert await deps.results.find_by_compatibility_key(newer.compatibility_key) == newer
    assert await deps.results.find_by_compatibility_key("another-key") is None


async def test_artifacts_by_job(deps: Dependencies) -> None:
    artifact = ArtifactRecord(
        artifact_id="artifact-1",
        artifact_type="OCR_JSON",
        storage_bucket="artifacts",
        storage_object_key="ocr/job-1/page-1.json",
        mime_type="application/json",
        page_number=1,
        metadata={"rawText": "text"},
        document_id="doc-1",
        job_id="job-1",
        created_at=NOW,
        retention_until=NOW + timedelta(days=90),
    )
    await deps.artifacts.save_many([artifact, artifact])
    await deps.artifacts.save_many([])
    assert await deps.artifacts.find_by_id("artifact-1") == artifact
    assert await deps.artifacts.find_by_id("artifact-404") is None
    assert await deps.artifacts.list_by_job_id("job-1") == [artifact]


async def test_dead_letters_by_job_and_trace(deps: Dependencies) -> None:
    record = DeadLetterRecord(
        dlq_event_id="dlq-1",
        job_id="job-1",
        attempt_id="attempt-1",
        trace_id="trace-1",
        queue_name="queue",
        reason_code="DLQ_ERROR",
        reason_message="retries exhausted",
        retry_count=3,
        payload_snapshot={"jobId": "job-1"},
        first_seen_at=NOW,
        last_seen_at=NOW,
        retention_until=NOW + timedelta(days=180),
    )
    await deps.dead_letters.save(record)
    replayed = record.evolve(replayed_at=NOW)
    await deps.dead_letters.save(replayed)
    assert await deps.dead_letters.find_by_id("dlq-1") == replayed
    for found in (
        await deps.dead_letters.list_all(),
        await deps.dead_letters.list_by_job_id("job-1"),
        await deps.dead_letters.list_by_trace_id("trace-1"),
    ):
        assert found == [replayed]


async def test_audit_events_by_job_and_trace(deps: Dependencies) -> None:
    def event(event_id: str, **changes: Any) -> AuditEventRecord:
        return AuditEventRecord(
            event_id=event_id,
            event_type="DOCUMENT_ACCEPTED",
            trace_id="trace-1",
            actor=OWNER,
            created_at=NOW,
            retention_until=NOW + timedelta(days=180),
        ).evolve(**changes)

    by_aggregate = event("audit-1", aggregate_type="PROCESSING_JOB", aggregate_id="job-1")
    by_metadata = event("audit-2", metadata={"jobId": "job-1"}, trace_id="trace-2")
    unrelated = event("audit-3", metadata={"jobId": "job-2"})
    for item in (by_aggregate, by_metadata, unrelated):
        await deps.audit.record(item)
    assert await deps.audit.list_by_job_id("job-1") == [by_aggregate, by_metadata]
    assert await deps.audit.list_by_trace_id("trace-1") == [by_aggregate, unrelated]
    assert len(await deps.audit.list_all()) == 3


async def test_telemetry_of_every_kind(deps: Dependencies) -> None:
    common: dict[str, Any] = {
        "service_name": "document-parser-worker",
        "job_id": "job-1",
        "trace_id": "trace-1",
        "attempt_id": "attempt-1",
        "occurred_at": NOW,
        "retention_until": NOW + timedelta(days=30),
    }
    events = [
        TelemetryLogEvent(telemetry_event_id="1", level="info", message="m", context="c", **common),
        TelemetryMetricEvent(
            telemetry_event_id="2", metric_kind="counter", name="n", value=1, tags={"a": "b"}, **common
        ),
        TelemetrySpanEvent(
            telemetry_event_id="3", span_name="s", started_at=NOW, ended_at=NOW, status="ok", **common
        ),
    ]
    for event in events:
        await deps.telemetry.save(event)
    assert await deps.telemetry.list_by_job_id("job-1") == events
    assert await deps.telemetry.list_by_trace_id("trace-1") == events
    assert await deps.telemetry.list_by_attempt_id("attempt-1") == events
    assert await deps.telemetry.list_by_job_id("job-2") == []


class TestOutbox:
    @staticmethod
    def record(outbox_id: str, **changes: Any) -> OutboxRecord:
        return build_outbox_record(
            outbox_id=outbox_id,
            owner_service="orchestrator-api",
            flow_type="submission",
            dispatch_kind="publish_requested",
            queue_name="queue",
            message=JobMessageBase(**build_message().model_dump(exclude={"published_at"})),
            finalization=PublicationFinalization(audit_event_type="PROCESSING_JOB_QUEUED", actor=OWNER),
            now=NOW,
        ).evolve(**changes)

    @staticmethod
    async def claim(deps: Dependencies, owner: str = "dispatcher-1", **delay: float) -> list[str]:
        claimed = await deps.outbox.claim_available(
            owner_service="orchestrator-api",
            now=NOW + timedelta(**delay),
            limit=10,
            lease_ms=30_000,
            lease_owner=owner,
        )
        assert all(record.lease_owner == owner for record in claimed)
        return [record.outbox_id for record in claimed]

    async def test_claims_only_what_is_available(self, deps: Dependencies) -> None:
        for record in (
            self.record("outbox-1"),
            self.record("outbox-later", available_at=NOW + timedelta(seconds=5)),
            self.record("outbox-worker", owner_service="document-processing-worker"),
            self.record("outbox-done", status=OutboxStatus.PUBLISHED),
        ):
            await deps.outbox.save(record)
        assert await self.claim(deps) == ["outbox-1"]
        assert await self.claim(deps, "dispatcher-2") == []
        assert await self.claim(deps, "dispatcher-2", seconds=31) == ["outbox-1", "outbox-later"]
        claimed = await deps.outbox.find_by_id("outbox-1")
        assert claimed is not None
        assert claimed.publish_attempts == 2

    async def test_released_lease_can_be_claimed_again(self, deps: Dependencies) -> None:
        await deps.outbox.save(self.record("outbox-1"))
        assert await self.claim(deps) == ["outbox-1"]
        claimed = await deps.outbox.find_by_id("outbox-1")
        assert claimed is not None
        await deps.outbox.save(claimed.evolve(lease_owner=None, lease_expires_at=None))
        assert await self.claim(deps) == ["outbox-1"]

    async def test_latest_of_a_job(self, deps: Dependencies) -> None:
        latest = self.record("outbox-2", created_at=NOW + timedelta(seconds=1))
        for record in (self.record("outbox-1"), latest):
            await deps.outbox.save(record)
        assert await deps.outbox.find_latest_by_job_id("job-1") == latest
        assert await deps.outbox.find_latest_by_job_id("job-2") is None


async def test_templates_use_unique_names_and_optimistic_concurrency(deps: Dependencies) -> None:
    definition = {
        "matchingRules": {"requiredAnchors": ["ficha"], "optionalAnchors": [], "minScore": 0.5},
        "fields": [{"key": "name", "label": "Nome", "type": "TEXT", "required": True}],
        "questions": [
            {
                "key": "smokes",
                "label": "Fuma?",
                "options": [
                    {"value": value, "position": {"page": 1, "box": [left, 0.1, left + 0.05, 0.12]}}
                    for value, left in (("Sim", 0.1), ("Não", 0.3))
                ],
            }
        ],
        "stages": [
            {"stage": "render", "engine": "poppler", "params": {"dpi": 200}},
            {"stage": "clean", "engine": "median-filter"},
            {"stage": "read"},
        ],
    }
    template = await deps.templates.insert(published_template("Ficha", definition))
    assert template.revision == 1
    with pytest.raises(ConflictError):
        await deps.templates.insert(template.evolve(template_id="template-other", name="FÍCHA"))

    updated = await deps.templates.update(template.evolve(description="changed"))
    assert updated.revision == 2
    with pytest.raises(ConflictError):
        await deps.templates.update(template.evolve(description="stale"))
    assert await deps.templates.find_by_id(template.template_id) == updated
    assert await deps.templates.list_published() == [updated]
    assert await deps.templates.list_by_status("ARCHIVED") == []


async def test_original_binaries(deps: Dependencies) -> None:
    content = bytes(range(256))
    reference = await deps.storage.store_original(
        document_id="doc-1", mime_type="application/pdf", content=content
    )
    assert await deps.storage.read(reference) == content
    await deps.storage.delete(reference)
    with pytest.raises(NotFoundError, match="Stored binary not found"):
        await deps.storage.read(reference)


async def test_images_of_points(deps: Dependencies) -> None:
    await deps.storage.store_crop(job_id="job-1", name="fuma", content=b"first attempt")
    reference = await deps.storage.store_crop(job_id="job-1", name="fuma", content=b"png")
    other = await deps.storage.store_crop(job_id="job-2", name="fuma", content=b"other")
    assert await deps.storage.read(reference) == b"png"
    assert await deps.storage.read(other) == b"other"
