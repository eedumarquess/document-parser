"""Worker use case with in-memory dependencies and the real pipeline."""

from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from document_parser.infrastructure.dependencies import Dependencies
from document_parser.kernel.constants import AttemptStatus, JobStatus
from document_parser.kernel.errors import FatalFailureError, TransientFailureError
from document_parser.kernel.observability import InMemoryLogging, InMemoryMetrics, InMemoryTracing
from document_parser.kernel.records import OutboxRecord, ProcessingOutcome
from document_parser.processing.lifecycle import start_attempt
from document_parser.processing.models import AttemptRecord, DeadLetterRecord, JobRecord, ResultRecord
from document_parser.worker.bootstrap import WorkerOptions, build_worker
from document_parser.worker.context import ContextIntegrityError, ProcessingContext
from document_parser.worker.extraction.pages import split_text_pages
from document_parser.worker.template_stage import TemplateClassificationMode

from ..support import (
    NOW,
    FixedClock,
    IncrementalIds,
    RecordingPublisher,
    build_attempt,
    build_document,
    build_message,
    build_outcome,
    in_memory_observability,
    published_template,
    queued_job,
)

FICHA = {
    "matchingRules": {"requiredAnchors": ["ficha clinica"], "optionalAnchors": [], "minScore": 0},
    "fields": [
        {"key": "patient_name", "label": "Paciente", "type": "TEXT", "required": True},
        {"key": "birth_date", "label": "Nascimento", "type": "DATE", "required": True},
    ],
}


class Scenario:
    """One queued job, whose document has the given content."""

    def __init__(self, content: bytes, options: WorkerOptions | None = None) -> None:
        self.content = content
        self.clock = FixedClock()
        self.publisher = RecordingPublisher()
        self.deps = Dependencies(
            clock=self.clock,
            ids=IncrementalIds(100),
            publisher=self.publisher,
            observability=in_memory_observability(),
        )
        self.worker = build_worker(self.deps, options)

    async def prepare(self, *, without: str = "", attempt_number: int = 1) -> None:
        reference = await self.deps.storage.store_original(
            document_id="doc-1", mime_type="text/plain", original_name="sample", content=self.content
        )
        pages = len(split_text_pages(self.content, 1))
        if without != "document":
            await self.deps.documents.save(
                build_document(mime_type="text/plain", storage_reference=reference, page_count=pages)
            )
        if without != "job":
            await self.deps.jobs.save(queued_job())
        if without != "attempt":
            await self.deps.attempts.save(build_attempt(attempt_number=attempt_number))

    async def run(self, **preparation: Any) -> None:
        await self.prepare(**preparation)
        await self.process()

    async def process(self, *, redelivered: bool = False) -> None:
        await self.worker.process_job.execute(build_message(), redelivered)

    async def job(self) -> JobRecord:
        job = await self.deps.jobs.find_by_id("job-1")
        assert job is not None
        return job

    async def attempt(self, attempt_id: str = "attempt-1") -> AttemptRecord:
        attempt = await self.deps.attempts.find_by_id(attempt_id)
        assert attempt is not None
        return attempt

    async def result(self) -> ResultRecord:
        result = await self.deps.results.find_by_job_id("job-1")
        assert result is not None
        return result

    async def dead_letter(self) -> DeadLetterRecord:
        [dead_letter] = await self.deps.dead_letters.list_all()
        return dead_letter

    async def retry(self) -> OutboxRecord:
        [record] = await self.deps.outbox.list_all()
        return record

    @property
    def metric_names(self) -> list[str]:
        metrics = self.deps.observability.metrics
        assert isinstance(metrics, InMemoryMetrics)
        return [record.name for record in metrics.records]

    @property
    def span_names(self) -> list[str]:
        tracing = self.deps.observability.tracing
        assert isinstance(tracing, InMemoryTracing)
        return [span.span_name for span in tracing.spans]

    @property
    def log_messages(self) -> list[str]:
        logging = self.deps.observability.logging
        assert isinstance(logging, InMemoryLogging)
        return [entry.message for entry in logging.entries]


async def test_clean_document_completes_without_fallback() -> None:
    scenario = Scenario(b"conteudo extraido")
    await scenario.run()

    result = await scenario.result()
    assert (result.status, result.engine_used, result.payload) == ("COMPLETED", "OCR", "conteudo extraido")
    assert (result.confidence, result.warnings, result.total_latency_ms) == (0.96, [], 360)
    assert (result.model_version, result.template_match) == (None, None)
    assert result.compatibility_key == "sha256:hash:STANDARD:dev-sha:2.0.0"
    assert (await scenario.job()).status == JobStatus.COMPLETED
    assert (await scenario.attempt()).status == AttemptStatus.COMPLETED

    artifacts = await scenario.deps.artifacts.list_by_job_id("job-1")
    assert [artifact.artifact_type for artifact in artifacts] == ["RENDERED_IMAGE", "OCR_JSON"]
    assert [(artifact.retention_until - NOW).days for artifact in artifacts] == [30, 90]

    [event] = await scenario.deps.audit.list_all()
    assert (event.event_type, event.aggregate_id) == ("PROCESSING_COMPLETED", "attempt-1")
    assert event.metadata == {"jobId": "job-1", "attemptId": "attempt-1", "status": "COMPLETED"}
    assert event.actor.to_document() == {"actorId": "document-processing-worker", "role": "OWNER"}


async def test_every_stage_is_observed() -> None:
    scenario = Scenario(b"conteudo")
    await scenario.run()
    assert scenario.span_names == [
        "worker.context_load",
        "worker.attempt_start",
        "worker.page_extraction",
        "worker.fallback_resolution",
        "worker.outcome_assembly",
        "worker.extraction",
        "worker.success_persist",
        "worker.process_job_message",
    ]
    assert scenario.metric_names == [
        "worker.page_extraction.duration_ms",
        "worker.fallback_resolution.duration_ms",
        "worker.outcome_assembly.duration_ms",
        "worker.process_job_message.succeeded",
        "worker.process_job_message.duration_ms",
    ]
    assert scenario.log_messages == ["Processing completed successfully"]
    stored = await scenario.deps.telemetry.list_by_job_id("job-1")
    assert len(stored) == 14
    assert all("conteudo" not in str(event.to_document()) for event in stored)


async def test_fallback_keeps_what_was_sent_to_the_llm() -> None:
    scenario = Scenario(b"[[CRITICAL_MISSING:cpf:123.456.789-00]]")
    await scenario.run()

    result = await scenario.result()
    assert (result.payload, result.engine_used) == ("cpf: 123.456.789-00", "OCR+LLM")
    assert result.model_version == "local-heuristic-v1"
    attempt = await scenario.attempt()
    assert (attempt.fallback_used, attempt.fallback_reason) == (True, "CRITICAL_TARGET_MISSING")

    artifacts = {item.artifact_type: item for item in await scenario.deps.artifacts.list_by_job_id("job-1")}
    assert list(artifacts) == ["RENDERED_IMAGE", "OCR_JSON", "MASKED_TEXT", "LLM_PROMPT", "LLM_RESPONSE"]
    assert artifacts["MASKED_TEXT"].metadata == {
        "targetId": "field-1-1",
        "maskedText": "cpf:[cpf_1]",
        "fallbackReason": "CRITICAL_TARGET_MISSING",
    }
    assert artifacts["LLM_RESPONSE"].metadata == {
        "targetId": "field-1-1",
        "responseText": "[cpf_1]",
        "resolvedText": "[cpf_1]",
    }
    assert "123.456.789-00" not in str(artifacts["LLM_PROMPT"].metadata)


async def test_page_that_cannot_be_recovered_makes_the_result_partial() -> None:
    scenario = Scenario(b"Primeira pagina valida[[PAGE_BREAK]][[OCR_EMPTY]] [[LLM_UNAVAILABLE]]")
    await scenario.run()
    result = await scenario.result()
    assert (result.status, result.payload) == ("PARTIAL", "Primeira pagina valida\n\n[ilegivel]")
    assert result.warnings == ["ILLEGIBLE_CONTENT", "LLM_FALLBACK_UNAVAILABLE"]
    assert (await scenario.job()).warnings == result.warnings
    assert len(await scenario.deps.artifacts.list_by_job_id("job-1")) == 7


async def test_document_without_usable_text_goes_to_the_dead_letters() -> None:
    scenario = Scenario(b"[[OCR_EMPTY]] [[LLM_UNAVAILABLE]]")
    with pytest.raises(FatalFailureError, match="No usable payload after OCR"):
        await scenario.run()
    assert (await scenario.job()).status == JobStatus.FAILED
    assert (await scenario.dead_letter()).reason_code == "FATAL_FAILURE"
    assert await scenario.deps.results.find_by_job_id("job-1") is None


class TestRetry:
    async def test_transient_failure_schedules_the_next_attempt(self) -> None:
        scenario = Scenario(b"[[TRANSIENT_FAILURE]]")
        await scenario.run()

        assert (await scenario.job()).status == JobStatus.PUBLISH_PENDING
        failed = await scenario.attempt()
        assert (failed.status, failed.error_code) == ("FAILED", "TRANSIENT_FAILURE")

        record = await scenario.retry()
        assert (record.owner_service, record.flow_type) == ("document-processing-worker", "retry")
        assert (record.dispatch_kind, record.retry_attempt, record.status) == ("publish_retry", 1, "PENDING")
        assert record.message_base.trace_id == "trace-1"
        following = await scenario.attempt(record.attempt_id)
        assert (following.attempt_number, following.status) == (2, "PENDING")
        assert await scenario.deps.audit.list_all() == []
        assert scenario.metric_names[-3:] == [
            "worker.queue_publication_outbox.enqueued",
            "worker.process_job_message.retry_scheduled",
            "worker.process_job_message.duration_ms",
        ]

    async def test_dispatcher_publishes_it_and_registers_the_audit(self) -> None:
        scenario = Scenario(b"[[TRANSIENT_FAILURE]]")
        await scenario.run()
        await scenario.worker.dispatcher.dispatch_available()

        [(message, retry_attempt)] = scenario.publisher.retry_messages
        assert (retry_attempt, message.job_id) == (1, "job-1")
        assert message.published_at == "2026-03-25T12:00:00.000Z"
        assert (await scenario.job()).status == JobStatus.QUEUED
        assert (await scenario.attempt(message.attempt_id)).status == AttemptStatus.QUEUED
        [event] = await scenario.deps.audit.list_all()
        assert event.event_type == "PROCESSING_RETRY_SCHEDULED"
        assert event.metadata is not None
        assert event.metadata["retryDelayMs"] == 2000

    async def test_publication_that_fails_is_tried_again_later(self) -> None:
        scenario = Scenario(b"[[TRANSIENT_FAILURE]]")
        await scenario.run()
        scenario.publisher.error = TransientFailureError("queue down")

        waits = []
        for _ in range(7):
            await scenario.worker.dispatcher.dispatch_available()
            record = await scenario.retry()
            assert (record.status, record.last_error) == ("PENDING", "queue down")
            assert (record.lease_owner, record.lease_expires_at) == (None, None)
            waits.append((record.available_at - scenario.clock.now()).total_seconds())
            scenario.clock.current = record.available_at
        assert waits == [1, 2, 4, 8, 16, 30, 30]

        scenario.publisher.error = None
        await scenario.worker.dispatcher.dispatch_available()
        assert (await scenario.retry()).status == "PUBLISHED"

    async def test_third_failure_goes_to_the_dead_letters(self) -> None:
        scenario = Scenario(b"[[TRANSIENT_FAILURE]]")
        with pytest.raises(TransientFailureError):
            await scenario.run(attempt_number=3)

        job = await scenario.job()
        assert (job.status, job.error_code) == ("FAILED", "DLQ_ERROR")
        assert (await scenario.attempt()).status == AttemptStatus.MOVED_TO_DLQ
        dead_letter = await scenario.dead_letter()
        assert (dead_letter.trace_id, dead_letter.retry_count) == ("trace-1", 3)
        assert await scenario.deps.outbox.list_all() == []
        assert scenario.log_messages == ["Processing moved to dead letter"]


class TestDuplicateDelivery:
    async def test_message_of_a_job_that_already_advanced_is_ignored(self) -> None:
        scenario = Scenario(b"conteudo")
        await scenario.run()
        await scenario.process()
        assert "worker.queue_publication_outbox.duplicate_skipped" in scenario.metric_names
        assert await scenario.deps.dead_letters.list_all() == []

    async def test_job_is_restored_when_another_delivery_took_the_attempt(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        scenario = Scenario(b"conteudo")
        await scenario.prepare()

        async def lost_race(*_: object) -> bool:
            return False

        monkeypatch.setattr(scenario.deps.attempts, "update_if_status", lost_race)
        await scenario.process()
        assert (await scenario.job()).status == JobStatus.QUEUED
        assert await scenario.deps.results.find_by_job_id("job-1") is None


class HookedPipeline:
    """Runs something else while the document is being extracted."""

    def __init__(self, hook: Callable[[], Awaitable[None]]) -> None:
        self.hook = hook

    async def extract(self, _: ProcessingContext, __: bytes) -> ProcessingOutcome:
        await self.hook()
        return build_outcome()


class TestInterruptedWorker:
    """The worker died halfway: RabbitMQ delivers the message again, with the job in PROCESSING."""

    async def interrupted(self, *, attempt_number: int = 1) -> Scenario:
        scenario = Scenario(b"conteudo extraido")
        await scenario.prepare(attempt_number=attempt_number)
        job, attempt = start_attempt(await scenario.job(), await scenario.attempt(), NOW)
        await scenario.deps.jobs.save(job)
        await scenario.deps.attempts.save(attempt)
        return scenario

    async def test_redelivery_schedules_a_new_attempt(self) -> None:
        scenario = await self.interrupted()
        await scenario.process(redelivered=True)

        assert (await scenario.job()).status == JobStatus.PUBLISH_PENDING
        attempt = await scenario.attempt()
        assert (attempt.status, attempt.error_code) == (AttemptStatus.FAILED, "TRANSIENT_FAILURE")
        assert (await scenario.attempt((await scenario.retry()).attempt_id)).attempt_number == 2

    async def test_document_that_always_kills_the_worker_ends_in_the_dead_letters(self) -> None:
        scenario = await self.interrupted(attempt_number=3)
        with pytest.raises(TransientFailureError):
            await scenario.process(redelivered=True)
        assert (await scenario.job()).status == JobStatus.FAILED
        assert (await scenario.dead_letter()).retry_count == 3

    async def test_copy_of_the_message_does_not_interrupt_the_worker_in_progress(self) -> None:
        scenario = await self.interrupted()
        await scenario.process()
        assert (await scenario.job()).status == JobStatus.PROCESSING
        assert await scenario.deps.outbox.list_all() == []

    async def test_redelivery_of_a_finished_job_is_ignored(self) -> None:
        scenario = Scenario(b"conteudo extraido")
        await scenario.run()
        await scenario.process(redelivered=True)
        assert (await scenario.job()).status == JobStatus.COMPLETED
        assert await scenario.deps.outbox.list_all() == []

    @pytest.mark.parametrize("error", [None, TransientFailureError("late failure")])
    async def test_worker_that_lost_the_attempt_changes_nothing(self, error: Exception | None) -> None:
        """It was only disconnected from RabbitMQ, and another worker took the job over."""

        async def lose_the_attempt() -> None:
            await scenario.process(redelivered=True)
            if error is not None:
                raise error

        pipeline = HookedPipeline(lose_the_attempt)
        scenario = Scenario(b"conteudo extraido", WorkerOptions(extraction=pipeline))
        await scenario.run()

        assert (await scenario.job()).status == JobStatus.PUBLISH_PENDING
        assert await scenario.deps.results.find_by_job_id("job-1") is None
        assert len(await scenario.deps.attempts.list_by_job_id("job-1")) == 2
        assert len(await scenario.deps.outbox.list_all()) == 1
        assert "worker.queue_publication_outbox.duplicate_skipped" in scenario.metric_names


class TestBrokenContext:
    async def test_missing_document_fails_the_job(self) -> None:
        scenario = Scenario(b"conteudo")
        with pytest.raises(ContextIntegrityError, match="Worker context is incomplete"):
            await scenario.run(without="document")

        job, attempt = await scenario.job(), await scenario.attempt()
        assert (job.status, job.error_code) == ("FAILED", "FATAL_FAILURE")
        assert (attempt.status, attempt.error_code) == ("MOVED_TO_DLQ", "FATAL_FAILURE")
        assert attempt.error_details is not None
        assert attempt.error_details["missingResources"] == ["document"]
        assert (await scenario.dead_letter()).payload_snapshot["missingResources"] == ["document"]
        [event] = await scenario.deps.audit.list_all()
        assert event.metadata is not None
        assert event.metadata["missingResources"] == ["document"]
        assert scenario.log_messages == ["Processing moved to dead letter due to invalid worker context"]

    @pytest.mark.parametrize(("missing", "retry_count"), [("job", 1), ("attempt", 0)])
    async def test_missing_job_or_attempt_only_registers_the_message(
        self, missing: str, retry_count: int
    ) -> None:
        scenario = Scenario(b"conteudo")
        with pytest.raises(ContextIntegrityError):
            await scenario.run(without=missing)
        dead_letter = await scenario.dead_letter()
        assert dead_letter.payload_snapshot["missingResources"] == [missing]
        assert dead_letter.retry_count == retry_count
        assert dead_letter.queue_name == "document-processing.requested"
        if missing == "attempt":
            assert (await scenario.job()).status == JobStatus.QUEUED

    async def test_records_that_do_not_belong_together_are_left_alone(self) -> None:
        scenario = Scenario(b"conteudo")
        await scenario.prepare()
        await scenario.deps.attempts.save(build_attempt(job_id="job-foreign"))
        with pytest.raises(ContextIntegrityError, match="Worker context is inconsistent"):
            await scenario.process()

        assert (await scenario.job()).status == JobStatus.QUEUED
        assert (await scenario.attempt()).status == AttemptStatus.QUEUED
        assert (await scenario.dead_letter()).payload_snapshot["mismatches"] == [
            {"rule": "attempt.jobId === job.jobId", "expected": "job-1", "actual": "job-foreign"}
        ]

    async def test_job_of_another_document(self) -> None:
        scenario = Scenario(b"conteudo")
        await scenario.prepare()
        await scenario.deps.jobs.save(queued_job(document_id="doc-foreign"))
        with pytest.raises(ContextIntegrityError):
            await scenario.process()
        [mismatch] = (await scenario.dead_letter()).payload_snapshot["mismatches"]
        assert mismatch["rule"] == "job.documentId === document.documentId"


class TestTemplateClassification:
    async def scenario(self, content: bytes, mode: TemplateClassificationMode) -> Scenario:
        scenario = Scenario(content, WorkerOptions(template_mode=mode))
        await scenario.deps.templates.insert(published_template("Ficha", FICHA))
        await scenario.prepare()
        return scenario

    async def test_match_is_stored_and_missing_fields_make_it_partial(self) -> None:
        scenario = await self.scenario(b"FICHA CLINICA\nPaciente: Ana Souza", "optional")
        await scenario.process()
        result = await scenario.result()
        assert (result.status, result.warnings) == ("PARTIAL", ["TEMPLATE_REQUIRED_FIELD_MISSING"])
        match = result.template_match
        assert match is not None
        assert (match.status, match.template_id) == ("MATCHED", "template-ficha")
        assert match.fields is not None
        assert match.fields[0].value == "Ana Souza"
        assert match.missing_required == ["birth_date"]
        assert "worker.template_classification.completed" in scenario.metric_names

    async def test_optional_mode_accepts_unknown_documents(self) -> None:
        scenario = await self.scenario(b"outro documento", "optional")
        await scenario.process()
        result = await scenario.result()
        assert result.status == JobStatus.COMPLETED
        assert result.template_match is not None
        assert result.template_match.status == "UNKNOWN"

    async def test_disabled_mode_does_not_classify(self) -> None:
        scenario = await self.scenario(b"FICHA CLINICA", "disabled")
        await scenario.process()
        assert (await scenario.result()).template_match is None

    async def test_required_mode_fails_unknown_documents(self) -> None:
        scenario = await self.scenario(b"outro documento", "required")
        with pytest.raises(FatalFailureError, match="did not match any published template") as error:
            await scenario.process()
        assert error.value.metadata is not None
        assert error.value.metadata["templateReason"] == "NO_TEMPLATE_MATCHED"
        assert (await scenario.dead_letter()).reason_code == "FATAL_FAILURE"

    async def test_warning_is_not_duplicated(self) -> None:
        outcome = build_outcome(
            payload="ficha clinica", warnings=["TEMPLATE_REQUIRED_FIELD_MISSING"], status=JobStatus.PARTIAL
        )

        class StubPipeline:
            async def extract(self, context: ProcessingContext, original: bytes) -> ProcessingOutcome:
                return outcome

        scenario = Scenario(b"x", WorkerOptions(template_mode="optional", extraction=StubPipeline()))
        await scenario.deps.templates.insert(published_template("Ficha", FICHA))
        await scenario.run()
        assert (await scenario.result()).warnings == ["TEMPLATE_REQUIRED_FIELD_MISSING"]
