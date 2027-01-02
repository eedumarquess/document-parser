"""API use cases with in-memory dependencies. The queue is only reached by the dispatcher."""

from datetime import timedelta
from typing import Any

import pytest

from document_parser.api.artifact_preview import describe_artifact
from document_parser.api.bootstrap import ApiOptions, build_api
from document_parser.api.operations import RequestContext
from document_parser.api.responses import JobPage, JobResponse, OperationalContext
from document_parser.api.submission import Submission, UploadedFile, ensure_acceptable
from document_parser.infrastructure.dependencies import Dependencies
from document_parser.infrastructure.memory_adapters import InMemoryBinaryStorage
from document_parser.kernel.constants import MAX_FILE_SIZE_BYTES, ErrorCode, JobStatus, OutboxStatus
from document_parser.kernel.errors import ApplicationError, AuthorizationError, NotFoundError, ValidationError
from document_parser.kernel.observability import InMemoryLogging, InMemoryMetrics, InMemoryTracing
from document_parser.kernel.records import AuditActor, AuditEventRecord, TemplateMatchSnapshot
from document_parser.kernel.serialization import to_json
from document_parser.processing.models import ArtifactRecord, DeadLetterRecord, JobRecord, ResultRecord
from document_parser.worker.bootstrap import WorkerOptions, build_worker

from ..support import (
    NOW,
    OPERATOR,
    OWNER,
    FixedClock,
    IncrementalIds,
    RecordingPublisher,
    build_result,
    count_fake_pages,
    in_memory_observability,
    pdf_bytes,
)


class FailingAudit:
    """Breaks the last write of the submission transaction."""

    async def record(self, event: AuditEventRecord) -> None:
        raise RuntimeError("audit offline")


def as_actor(actor: AuditActor) -> RequestContext:
    return RequestContext(actor, "trace-1")


class Scenario:
    def __init__(self, **dependencies: Any) -> None:
        self.clock = FixedClock()
        self.publisher = RecordingPublisher()
        self.storage = InMemoryBinaryStorage()
        self.observability = in_memory_observability()
        self.deps = Dependencies(
            clock=self.clock,
            ids=IncrementalIds(),
            publisher=self.publisher,
            storage=self.storage,
            observability=self.observability,
        )
        for name, value in dependencies.items():
            setattr(self.deps, name, value)
        self.api = build_api(self.deps, ApiOptions(count_pdf_pages=count_fake_pages))

    async def submit(
        self,
        content: bytes | None = None,
        *,
        mime_type: str = "application/pdf",
        force: bool = False,
        actor: AuditActor = OWNER,
    ) -> JobResponse:
        file = UploadedFile("sample.pdf", mime_type, pdf_bytes() if content is None else content)
        return await self.api.submit.execute(Submission(file, "STANDARD", force), as_actor(actor))

    async def job(self, job_id: str) -> JobRecord:
        job = await self.deps.jobs.find_by_id(job_id)
        assert job is not None
        return job

    async def complete(self, job_id: str, **changes: Any) -> ResultRecord:
        """What the worker leaves behind when it finishes the job."""
        job = await self.job(job_id)
        document = await self.deps.documents.find_by_id(job.document_id)
        assert document is not None
        result = build_result(
            job_id=job_id,
            document_id=job.document_id,
            compatibility_key=f"{document.hash}:STANDARD:dev-sha:2.1.0",
            **changes,
        )
        await self.deps.results.save(result)
        await self.deps.jobs.save(job.evolve(status=result.status, warnings=result.warnings))
        return result

    async def context(self, job_id: str) -> OperationalContext:
        return await self.api.get_context.execute(job_id, as_actor(OPERATOR))

    async def audit_types(self) -> list[str]:
        return [event.event_type for event in await self.deps.audit.list_all()]

    @property
    def metric_names(self) -> list[str]:
        assert isinstance(self.observability.metrics, InMemoryMetrics)
        return [record.name for record in self.observability.metrics.records]


class TestAcceptance:
    @pytest.mark.parametrize(
        ("changes", "message"),
        [
            ({"mime_type": "text/plain"}, "Unsupported MIME type"),
            ({"file_size_bytes": MAX_FILE_SIZE_BYTES + 1}, "File exceeds 50 MB limit"),
            ({"page_count": 11}, "Document exceeds 10 page limit"),
        ],
    )
    def test_limits(self, changes: dict[str, Any], message: str) -> None:
        file = {"mime_type": "application/pdf", "file_size_bytes": MAX_FILE_SIZE_BYTES, "page_count": 10}
        ensure_acceptable(**file)
        with pytest.raises(ValidationError, match=message):
            ensure_acceptable(**(file | changes))

    async def test_rejected_files_leave_nothing_behind(self) -> None:
        scenario = Scenario()
        with pytest.raises(ValidationError, match="empty"):
            await scenario.submit(b"")
        with pytest.raises(ValidationError, match="10 page limit"):
            await scenario.submit(pdf_bytes(pages=11))
        with pytest.raises(ValidationError, match="MIME"):
            await scenario.submit(b"text", mime_type="text/plain")
        with pytest.raises(AuthorizationError, match="Only OWNER can submit"):
            await scenario.submit(actor=OPERATOR)
        assert (await scenario.deps.jobs.list_all(), scenario.storage.objects) == ([], {})
        assert scenario.metric_names.count("orchestrator.submit_document.failed") == 4

    async def test_images_count_as_one_page_without_calling_the_pdf_tools(self) -> None:
        async def fail(_: bytes) -> int:
            raise AssertionError("pdf tools called for an image")

        scenario = Scenario()
        scenario.api = build_api(scenario.deps, ApiOptions(count_pdf_pages=fail))
        job = await scenario.submit(b"image", mime_type="image/png")
        document = await scenario.deps.documents.find_by_id(job.document_id)
        assert document is not None
        assert document.page_count == 1


class TestSubmission:
    async def test_new_document_waits_in_the_outbox(self) -> None:
        scenario = Scenario()
        response = await scenario.submit()

        assert (response.status, response.reused_result) == ("PUBLISH_PENDING", False)
        assert scenario.publisher.messages == []
        document = await scenario.deps.documents.find_by_id(response.document_id)
        assert document is not None
        assert document.hash.startswith("sha256:")
        assert document.retention_until == NOW + timedelta(days=30)
        assert await scenario.storage.read(document.storage_reference) == pdf_bytes()
        [attempt] = await scenario.deps.attempts.list_by_job_id(response.job_id)
        assert (attempt.attempt_number, attempt.status) == (1, "PENDING")
        [record] = await scenario.deps.outbox.list_all()
        assert (record.owner_service, record.flow_type, record.dispatch_kind, record.status) == (
            "orchestrator-api",
            "submission",
            "publish_requested",
            "PENDING",
        )
        assert record.message_base.to_document() == {
            "documentId": response.document_id,
            "jobId": response.job_id,
            "attemptId": attempt.attempt_id,
            "traceId": "trace-1",
            "requestedMode": "STANDARD",
            "pipelineVersion": "dev-sha",
        }
        assert await scenario.audit_types() == ["DOCUMENT_STORED", "DOCUMENT_ACCEPTED"]

    async def test_every_step_is_observed(self) -> None:
        scenario = Scenario()
        await scenario.submit()
        assert scenario.metric_names == [
            "orchestrator.queue_publication_outbox.enqueued",
            "orchestrator.submit_document.accepted",
            "orchestrator.submit_document.duration_ms",
        ]
        tracing, logging = scenario.observability.tracing, scenario.observability.logging
        assert isinstance(tracing, InMemoryTracing)
        assert isinstance(logging, InMemoryLogging)
        assert [span.span_name for span in tracing.spans] == ["orchestrator.submit_document"]
        [entry] = logging.entries
        assert (entry.message, entry.trace_id) == (
            "Document submission accepted for asynchronous queue publication",
            "trace-1",
        )

    async def test_same_file_keeps_a_single_document(self) -> None:
        scenario = Scenario()
        first = await scenario.submit()
        second = await scenario.submit()
        assert second.document_id == first.document_id
        assert second.job_id != first.job_id
        assert len(scenario.storage.objects) == 1
        assert (await scenario.audit_types()).count("DOCUMENT_STORED") == 1

    async def test_failed_transaction_removes_the_uploaded_binary(self) -> None:
        scenario = Scenario(audit=FailingAudit())
        with pytest.raises(RuntimeError, match="audit offline"):
            await scenario.submit()
        assert scenario.storage.objects == {}


class TestReuse:
    async def test_compatible_result_finishes_the_new_job(self) -> None:
        scenario = Scenario()
        original = await scenario.submit()
        match = TemplateMatchSnapshot(
            status="UNKNOWN", fields=[], missing_required=[], classified_at="2026-03-25"
        )
        source = await scenario.complete(original.job_id, prompt_version="prompt-1", template_match=match)
        scenario.clock.advance(days=1)
        response = await scenario.submit()

        assert (response.status, response.reused_result) == ("COMPLETED", True)
        job = await scenario.job(response.job_id)
        assert (job.source_job_id, job.source_result_id) == (original.job_id, source.result_id)
        copy = await scenario.deps.results.find_by_job_id(response.job_id)
        assert copy is not None
        assert copy.result_id != source.result_id
        assert (copy.payload, copy.prompt_version, copy.template_match, copy.source_job_id) == (
            source.payload,
            "prompt-1",
            match,
            original.job_id,
        )
        assert copy.retention_until == scenario.clock.now() + timedelta(days=90)
        assert len(await scenario.deps.outbox.list_all()) == 1
        assert "COMPATIBLE_RESULT_REUSED" in await scenario.audit_types()
        assert "orchestrator.submit_document.reused_result" in scenario.metric_names

    async def test_chained_reuse_points_to_the_job_that_processed(self) -> None:
        scenario = Scenario()
        original = await scenario.submit()
        await scenario.complete(original.job_id)
        for _ in range(2):
            scenario.clock.advance(minutes=1)
            reused = await scenario.submit()
            assert (await scenario.job(reused.job_id)).source_job_id == original.job_id

    async def test_force_reprocess_ignores_compatible_results(self) -> None:
        scenario = Scenario()
        original = await scenario.submit()
        await scenario.complete(original.job_id)
        forced = await scenario.submit(force=True)
        assert (forced.status, forced.reused_result) == ("PUBLISH_PENDING", False)
        assert (await scenario.job(forced.job_id)).force_reprocess is True


class TestDispatch:
    async def test_published_job_becomes_queued(self) -> None:
        scenario = Scenario()
        response = await scenario.submit()
        await scenario.api.dispatcher.dispatch_available()

        [message] = scenario.publisher.messages
        assert (message.job_id, message.published_at) == (response.job_id, "2026-03-25T12:00:00.000Z")
        job = await scenario.job(response.job_id)
        assert (job.status, job.queued_at) == ("QUEUED", NOW)
        [record] = await scenario.deps.outbox.list_all()
        assert (record.status, record.published_at, record.lease_owner) == ("PUBLISHED", NOW, None)
        event = (await scenario.deps.audit.list_all())[-1]
        assert event.event_type == "PROCESSING_JOB_QUEUED"
        assert (event.aggregate_id, event.actor, event.trace_id) == (response.job_id, OWNER, "trace-1")

    async def test_publication_failure_is_terminal(self) -> None:
        scenario = Scenario()
        response = await scenario.submit()
        scenario.publisher.error = RuntimeError("publisher offline")
        await scenario.api.dispatcher.dispatch_available()

        job = await scenario.job(response.job_id)
        assert (job.status, job.error_code, job.error_message) == (
            JobStatus.FAILED,
            ErrorCode.TRANSIENT_FAILURE,
            "publisher offline",
        )
        [attempt] = await scenario.deps.attempts.list_by_job_id(response.job_id)
        assert (attempt.status, attempt.error_details) == ("FAILED", {"message": "publisher offline"})
        [record] = await scenario.deps.outbox.list_all()
        assert (record.status, record.last_error, record.lease_owner) == (
            OutboxStatus.FAILED,
            "publisher offline",
            None,
        )
        assert (await scenario.audit_types())[-1] == "PROCESSING_JOB_QUEUEING_FAILED"

        scenario.publisher.error = None
        await scenario.api.dispatcher.dispatch_available()
        assert scenario.publisher.messages == []

        context = await scenario.context(response.job_id)
        assert context.summary.status == "FAILED"
        assert context.queue_publication is not None
        assert (context.queue_publication.status, context.queue_publication.last_error) == (
            "FAILED",
            "publisher offline",
        )


class TestReprocess:
    async def test_creates_a_job_that_points_to_the_original(self) -> None:
        scenario = Scenario()
        original = await scenario.submit()
        await scenario.complete(original.job_id)
        before = await scenario.job(original.job_id)
        response = await scenario.api.reprocess.execute(original.job_id, "model update", as_actor(OWNER))

        job = await scenario.job(response.job_id)
        assert (job.status, job.reprocess_of_job_id, job.force_reprocess) == (
            "PUBLISH_PENDING",
            original.job_id,
            True,
        )
        assert await scenario.job(original.job_id) == before
        assert (await scenario.deps.outbox.list_all())[-1].flow_type == "reprocess"
        assert (await scenario.audit_types())[-1] == "JOB_REPROCESSING_REQUESTED"

    async def test_rejections(self) -> None:
        reprocess = Scenario().api.reprocess
        with pytest.raises(AuthorizationError, match="Only OWNER can request reprocessing"):
            await reprocess.execute("job-1", "reason", as_actor(OPERATOR))
        with pytest.raises(ValidationError, match="reason is required"):
            await reprocess.execute("job-1", "  ", as_actor(OWNER))
        with pytest.raises(NotFoundError, match="Processing job not found"):
            await reprocess.execute("job-1", "reason", as_actor(OWNER))


async def save_dead_letter(scenario: Scenario, job_id: str, **changes: Any) -> DeadLetterRecord:
    record = DeadLetterRecord(
        dlq_event_id="dlq-1",
        job_id=job_id,
        attempt_id="attempt-9",
        trace_id="trace-dlq",
        queue_name="document-processing.requested",
        reason_code="DLQ_ERROR",
        reason_message="retries exhausted",
        retry_count=3,
        payload_snapshot={"jobId": job_id},
        first_seen_at=NOW,
        last_seen_at=NOW,
        retention_until=NOW + timedelta(days=180),
    ).evolve(**changes)
    await scenario.deps.dead_letters.save(record)
    return record


class TestReplay:
    async def test_dead_letter_is_marked_only_after_the_publication(self) -> None:
        scenario = Scenario()
        original = await scenario.submit()
        await scenario.api.dispatcher.dispatch_available()
        await scenario.deps.jobs.save(
            (await scenario.job(original.job_id)).evolve(queue_name="another-queue", status=JobStatus.FAILED)
        )
        await save_dead_letter(scenario, original.job_id)

        response = await scenario.api.replay.execute("dlq-1", "manual replay", as_actor(OWNER))
        job = await scenario.job(response.job_id)
        assert (job.reprocess_of_job_id, job.queue_name) == (original.job_id, "another-queue")
        assert (await scenario.audit_types())[-1] == "DEAD_LETTER_REPLAY_REQUESTED"
        pending = await scenario.deps.dead_letters.find_by_id("dlq-1")
        assert pending is not None
        assert pending.replayed_at is None

        await scenario.api.dispatcher.dispatch_available()
        replayed = await scenario.deps.dead_letters.find_by_id("dlq-1")
        assert replayed is not None
        assert replayed.replayed_at == NOW
        with pytest.raises(ValidationError, match="already been replayed"):
            await scenario.api.replay.execute("dlq-1", "again", as_actor(OWNER))

    async def test_rejections(self) -> None:
        scenario = Scenario()
        await save_dead_letter(scenario, "job-missing")
        replay = scenario.api.replay
        with pytest.raises(AuthorizationError):
            await replay.execute("dlq-1", "reason", as_actor(OPERATOR))
        with pytest.raises(ValidationError, match="Replay reason is required"):
            await replay.execute("dlq-1", "", as_actor(OWNER))
        with pytest.raises(NotFoundError, match="Dead letter event not found"):
            await replay.execute("dlq-404", "reason", as_actor(OWNER))
        with pytest.raises(NotFoundError, match="Processing job not found"):
            await replay.execute("dlq-1", "reason", as_actor(OWNER))


class TestQueries:
    async def test_result_content_never_reaches_audit_or_logs(self) -> None:
        scenario = Scenario()
        job = await scenario.submit()
        await scenario.complete(job.job_id, payload="cpf 123.456.789-00")
        response = await scenario.api.get_result.execute(job.job_id, as_actor(OPERATOR))

        assert response.payload == "cpf 123.456.789-00"
        event = (await scenario.deps.audit.list_all())[-1]
        assert (event.event_type, event.actor) == ("RESULT_QUERIED", OPERATOR)
        assert event.metadata is not None
        assert "payload" not in event.metadata
        assert event.redacted_payload is not None
        assert event.redacted_payload["payload"] == "[REDACTED]"
        logging = scenario.observability.logging
        assert isinstance(logging, InMemoryLogging)
        assert "123.456.789-00" not in str([entry.data for entry in logging.entries])

    async def test_missing_job_or_result(self) -> None:
        scenario = Scenario()
        with pytest.raises(NotFoundError, match="Processing job not found"):
            await scenario.api.get_status.execute("job-404", as_actor(OWNER))
        job = await scenario.submit()
        with pytest.raises(NotFoundError, match="not available yet"):
            await scenario.api.get_result.execute(job.job_id, as_actor(OWNER))
        assert "orchestrator.processing_result.failed" in scenario.metric_names


class TestJobList:
    async def list_page(
        self, scenario: Scenario, *statuses: JobStatus, cursor: str | None = None, limit: int = 2
    ) -> JobPage:
        return await scenario.api.list_jobs.execute(
            as_actor(OPERATOR), statuses=statuses, cursor=cursor, limit=limit
        )

    async def test_pages_have_the_name_of_the_file_and_do_not_move_with_new_jobs(self) -> None:
        scenario = Scenario()
        submitted = []
        for number in range(3):
            submitted.append((await scenario.submit(pdf_bytes(body=f"file {number}"))).job_id)
            scenario.clock.advance(seconds=1)
        first = await self.list_page(scenario)
        assert [job.job_id for job in first.jobs] == [submitted[2], submitted[1]]
        assert {job.file_name for job in first.jobs} == {"sample.pdf"}
        assert first.next_cursor == submitted[1]

        await scenario.submit(pdf_bytes(body="another"))
        last = await self.list_page(scenario, cursor=first.next_cursor)
        assert ([job.job_id for job in last.jobs], last.next_cursor) == ([submitted[0]], None)

    async def test_filter_by_status_and_exact_last_page(self) -> None:
        scenario = Scenario()
        done = await scenario.submit(pdf_bytes(body="done"))
        waiting = await scenario.submit(pdf_bytes(body="waiting"))
        await scenario.complete(done.job_id)
        page = await self.list_page(scenario, JobStatus.COMPLETED, JobStatus.PARTIAL, limit=1)
        assert ([job.job_id for job in page.jobs], page.next_cursor) == ([done.job_id], None)
        page = await self.list_page(scenario, JobStatus.PUBLISH_PENDING)
        assert [job.job_id for job in page.jobs] == [waiting.job_id]
        assert await self.list_page(scenario, JobStatus.FAILED) == JobPage(jobs=[])

    async def test_every_listing_is_audited_without_the_names(self) -> None:
        scenario = Scenario()
        job = await scenario.submit()
        await self.list_page(scenario, JobStatus.PUBLISH_PENDING)
        [event] = [item for item in await scenario.deps.audit.list_all() if item.event_type == "JOBS_LISTED"]
        assert (event.actor, event.trace_id) == (OPERATOR, "trace-1")
        assert event.metadata == {"status": ["PUBLISH_PENDING"], "jobIds": [job.job_id]}
        assert await scenario.deps.audit.list_by_job_id(job.job_id) != []
        assert event not in await scenario.deps.audit.list_by_job_id(job.job_id)
        assert isinstance(scenario.observability.logging, InMemoryLogging)
        assert "sample.pdf" not in to_json(event) + to_json(scenario.observability.logging.entries)
        assert "orchestrator.job_list.queried" in scenario.metric_names

    async def test_unknown_cursor(self) -> None:
        with pytest.raises(ValidationError, match="cursor"):
            await self.list_page(Scenario(), cursor="job-404")


class TestOperationalContext:
    async def test_joins_what_the_api_and_the_worker_registered(self) -> None:
        scenario = Scenario()
        worker = build_worker(scenario.deps, WorkerOptions())
        response = await scenario.submit(b"image", mime_type="image/png")
        document = await scenario.deps.documents.find_by_id(response.document_id)
        assert document is not None
        await scenario.deps.documents.save(document.evolve(mime_type="text/plain"))
        await scenario.api.dispatcher.dispatch_available()
        await worker.process_job.execute(scenario.publisher.messages[0])

        context = await scenario.context(response.job_id)
        assert context.summary.status == "COMPLETED"
        assert [attempt.status for attempt in context.attempts] == ["COMPLETED"]
        assert context.result is not None
        assert context.result.payload == "image"
        assert context.trace_ids == ["trace-1"]
        assert {item.source for item in context.timeline} == {
            "job",
            "attempt",
            "result",
            "outbox",
            "audit",
            "telemetry",
        }
        moments = [item.occurred_at for item in context.timeline]
        assert moments == sorted(moments)
        ids = [event.telemetry_event_id for event in context.telemetry_events]
        assert len(ids) == len(set(ids)) > 0
        assert {artifact.artifact_type for artifact in context.artifacts} == {"RENDERED_IMAGE", "OCR_JSON"}

    async def test_dead_letters_appear_in_the_timeline(self) -> None:
        scenario = Scenario()
        job = await scenario.submit()
        await save_dead_letter(scenario, job.job_id)
        # Only the trace id ties this one to the job.
        await save_dead_letter(scenario, "job-other", dlq_event_id="dlq-2", first_seen_at=NOW - timedelta(1))

        context = await scenario.context(job.job_id)
        assert [record.dlq_event_id for record in context.dead_letters] == ["dlq-2", "dlq-1"]
        assert context.trace_ids == ["trace-1", "trace-dlq"]
        assert "DLQ DLQ_ERROR" in [item.title for item in context.timeline]


class TestArtifactPreview:
    @staticmethod
    def describe(artifact_type: str, metadata: dict[str, Any]) -> Any:
        return describe_artifact(
            ArtifactRecord(
                artifact_id="artifact-1",
                artifact_type=artifact_type,
                storage_bucket="artifacts",
                storage_object_key="key",
                mime_type="application/json",
                metadata=metadata,
                document_id="doc-1",
                job_id="job-1",
                created_at=NOW,
                retention_until=NOW,
            )
        )

    @pytest.mark.parametrize(
        "text",
        [
            "%PDF-1.7 endstream FlateDecode",
            "/Type /Page\n1 0 obj\n<< /Length 12 >>\nstream\nendobj",
            "binary \x00 content",
        ],
    )
    def test_pdf_bytes_have_no_preview(self, text: str) -> None:
        assert self.describe("OCR_JSON", {"rawText": text}).preview_text is None

    @pytest.mark.parametrize(
        ("artifact_type", "key", "text"),
        [
            ("LLM_PROMPT", "promptText", "Explique o stream de sinais vitais desta pagina."),
            ("OCR_JSON", "rawText", "Paciente segue em stream de sinais vitais."),
            ("OCR_JSON", "rawText", "Paciente relata termo endstream no texto reconhecido."),
        ],
    )
    def test_ordinary_text_is_kept(self, artifact_type: str, key: str, text: str) -> None:
        assert self.describe(artifact_type, {key: text}).preview_text == text

    def test_preview_is_masked_and_short_and_raw_content_is_removed(self) -> None:
        text = "cpf 123.456.789-00\n" + "a " * 300
        artifact = self.describe("OCR_JSON", {"rawText": text, "pageNumber": 1})
        assert artifact.preview_text.startswith("cpf [cpf] a a")
        assert (len(artifact.preview_text), artifact.preview_text[-3:]) == (240, "...")
        assert artifact.metadata == {"pageNumber": 1}

    def test_type_without_text_has_no_preview(self) -> None:
        artifact = self.describe("RENDERED_IMAGE", {})
        assert (artifact.preview_text, artifact.metadata) == (None, None)


async def test_classify_text_limits() -> None:
    classify = Scenario().api.classify_text
    for text in (None, 10, "  ", "a" * 200_001):
        with pytest.raises(ApplicationError, match="text is"):
            await classify.execute(text, OPERATOR)
    assert (await classify.execute("a" * 200_000, OPERATOR)).reason == "NO_PUBLISHED_TEMPLATES"
