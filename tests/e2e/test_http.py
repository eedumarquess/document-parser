"""HTTP contract, with the API and the worker connected by the in-memory queue."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest

from document_parser.api.bootstrap import Api, ApiOptions, build_api
from document_parser.api.http.app import create_app
from document_parser.api.submit_and_wait import WaitSettings
from document_parser.infrastructure.dependencies import Dependencies
from document_parser.infrastructure.memory_adapters import InMemoryJobPublisher
from document_parser.kernel.constants import ArtifactType, JobStatus
from document_parser.kernel.errors import TransientFailureError
from document_parser.kernel.observability import InMemoryLogging
from document_parser.kernel.records import ArtifactReference, ProcessingOutcome, TemplateMatchSnapshot
from document_parser.processing.models import DeadLetterRecord
from document_parser.processing.outbox import DispatcherSettings
from document_parser.worker.bootstrap import Worker, WorkerOptions, build_worker
from document_parser.worker.context import ProcessingContext
from document_parser.worker.extraction.model import LlmRequest, LlmResponse, RenderedPage
from document_parser.worker.extraction.pages import split_text_pages

from ..support import (
    NOW,
    FixedClock,
    IncrementalIds,
    RecordingPublisher,
    build_outcome,
    build_result,
    count_fake_pages,
    in_memory_observability,
    pdf_bytes,
    queued_job,
)

PDF_FIXTURE = Path(__file__).parents[1] / "fixtures" / "clinical-one-page.pdf"
JOB_FIELDS = {
    "createdAt",
    "documentId",
    "jobId",
    "outputVersion",
    "pipelineVersion",
    "requestedMode",
    "reusedResult",
    "status",
}
OPERATOR = {"x-role": "OPERATOR"}


class EchoExtraction:
    """The payload is the uploaded content; [[ILLEGIBLE]] makes it partial."""

    async def extract(self, context: ProcessingContext, original: bytes) -> ProcessingOutcome:
        partial = b"[[ILLEGIBLE]]" in original
        secrets = {
            ArtifactType.OCR_JSON: {"rawText": "cpf 123.456.789-00 email paciente@example.com"},
            ArtifactType.LLM_PROMPT: {"promptText": "cpf 123.456.789-00 bearer sk_live_secret_token_12345"},
            ArtifactType.LLM_RESPONSE: {"responseText": "email paciente@example.com"},
        }
        return build_outcome(
            status=JobStatus.PARTIAL if partial else JobStatus.COMPLETED,
            warnings=["ILLEGIBLE_CONTENT"] if partial else [],
            payload="[ilegivel]" if partial else original.decode(),
            artifacts=[
                ArtifactReference(
                    artifact_id=f"{artifact_type}-{context.job.job_id}",
                    artifact_type=artifact_type,
                    storage_bucket="artifacts",
                    storage_object_key=f"{context.job.job_id}/{artifact_type}.json",
                    mime_type="application/json",
                    page_number=1,
                    metadata=metadata,
                )
                for artifact_type, metadata in secrets.items()
            ],
        )


class FailsOnce(EchoExtraction):
    """The first attempt fails in a way that schedules a retry."""

    def __init__(self) -> None:
        self.failed = False

    async def extract(self, context: ProcessingContext, original: bytes) -> ProcessingOutcome:
        if not self.failed:
            self.failed = True
            raise TransientFailureError("busy")
        return await super().extract(context, original)


class TextRenderer:
    """Lets the real pipeline read the text of the fake PDFs, without Poppler."""

    async def render(self, mime_type: str, original: bytes, page_count: int) -> list[RenderedPage]:
        return split_text_pages(original, page_count)


class RecordingLlm:
    model_version = "recording"

    def __init__(self) -> None:
        self.requests: list[LlmRequest] = []

    async def extract_targets(self, requests: list[LlmRequest]) -> list[LlmResponse]:
        self.requests += requests
        return [LlmResponse(request.target_id, "lido", "lido") for request in requests]


@dataclass
class Server:
    deps: Dependencies
    http: httpx.AsyncClient
    worker: Worker
    clock: FixedClock

    async def submit(self, text: str = "conteudo", **headers: str) -> httpx.Response:
        return await self.http.post("/v1/parsing/jobs", files=pdf_upload(text), headers=headers)

    async def submit_with(self, template_id: str, text: str) -> httpx.Response:
        return await self.http.post(
            "/v1/parsing/jobs", files=pdf_upload(text), data={"templateId": template_id}
        )

    async def result(self, job_id: str) -> dict[str, Any]:
        body: dict[str, Any] = (await self.http.get(f"/v1/parsing/jobs/{job_id}/result")).json()
        return body

    async def wait_for(self, job_id: str, status: str) -> None:
        async with asyncio.timeout(5):
            path = f"/v1/parsing/jobs/{job_id}"
            while (await self.http.get(path)).json()["status"] != status:  # noqa: ASYNC110
                await asyncio.sleep(0.005)

    async def completed_job(self, text: str = "conteudo", **headers: str) -> dict[str, Any]:
        job: dict[str, Any] = (await self.submit(text, **headers)).json()
        await self.wait_for(job["jobId"], "COMPLETED")
        return job


def pdf_upload(text: str) -> dict[str, tuple[str, bytes, str]]:
    return {"file": ("sample.pdf", pdf_bytes(body=text), "application/pdf")}


type StartServer = Callable[..., Any]


@pytest.fixture
async def start() -> AsyncIterator[StartServer]:
    async with AsyncExitStack() as stack:

        async def start_server(
            *, publisher: Any = None, worker: WorkerOptions | None = None, **options: Any
        ) -> Server:
            queue = InMemoryJobPublisher()
            clock = FixedClock()
            deps = Dependencies(
                clock=clock,
                ids=IncrementalIds(),
                publisher=publisher or queue,
                observability=in_memory_observability(),
                dispatcher=DispatcherSettings(poll_interval_ms=5),
            )
            worker_options = worker or WorkerOptions(extraction=EchoExtraction())
            built_worker = build_worker(deps, worker_options)
            queue.subscribe(built_worker.process_job.execute)
            api: Api = build_api(deps, ApiOptions(**({"count_pdf_pages": count_fake_pages} | options)))
            await api.start()
            stack.push_async_callback(api.stop)
            http = await stack.enter_async_context(
                httpx.AsyncClient(transport=httpx.ASGITransport(create_app(api)), base_url="http://api")
            )
            return Server(deps, http, built_worker, clock)

        yield start_server


@pytest.fixture
async def server(start: StartServer) -> Server:
    result: Server = await start()
    return result


async def test_health(server: Server) -> None:
    response = await server.http.get("/health")
    body = response.json()
    assert response.status_code == 200
    assert body.pop("timestamp").endswith("Z")
    assert body == {"status": "ok", "service": "document-parser-orchestrator-api", "runtimeMode": "memory"}


async def test_openapi_documents_every_public_route(server: Server) -> None:
    document = (await server.http.get("/docs-json")).json()
    assert document["openapi"].startswith("3.")
    assert set(document["paths"]) == {
        "/health",
        "/v1/parsing/jobs",
        "/v1/parsing/jobs/{jobId}",
        "/v1/parsing/jobs/{jobId}/result",
        "/v1/parsing/jobs/{jobId}/reprocess",
        "/v1/parsing/dead-letters/{dlqEventId}/replay",
        "/v1/ops/jobs/{jobId}/context",
        "/v1/templates",
        "/v1/templates/classify",
        "/v1/templates/{templateId}",
        "/v1/templates/{templateId}/draft",
        "/v1/templates/{templateId}/versions/{version}/publish",
        "/v1/templates/{templateId}/archive",
    }
    assert {tag["name"] for tag in document["tags"]} == {
        "Jobs",
        "Results",
        "Operations",
        "Dead Letters",
        "Templates",
        "System",
    }
    draft_body = document["paths"]["/v1/templates/{templateId}/draft"]["put"]["requestBody"]
    draft_schema = draft_body["content"]["application/json"]["schema"]
    assert set(draft_schema["properties"]) == {"matchingRules", "fields", "checkboxes"}
    responses = document["paths"]["/v1/parsing/jobs"]["post"]["responses"]
    assert set(responses) == {"201", "202", "4XX"}
    assert (await server.http.get("/docs")).status_code == 200


class TestJobs:
    async def test_submit_status_and_result(self, server: Server) -> None:
        created = await server.submit("conteudo extraido", **{"x-trace-id": "trace-submit"})
        assert created.status_code == 202
        assert created.headers["x-trace-id"] == "trace-submit"
        job = created.json()
        assert set(job) == JOB_FIELDS
        assert (job["status"], job["createdAt"]) == ("PUBLISH_PENDING", "2026-03-25T12:00:00.000Z")

        await server.wait_for(job["jobId"], "COMPLETED")
        status = await server.http.get(f"/v1/parsing/jobs/{job['jobId']}", headers=OPERATOR)
        assert set(status.json()) == JOB_FIELDS
        assert status.headers["x-trace-id"]
        assert isinstance(server.deps.publisher, InMemoryJobPublisher)
        assert [message.trace_id for message in server.deps.publisher.messages] == ["trace-submit"]

        result = await server.http.get(f"/v1/parsing/jobs/{job['jobId']}/result", headers=OPERATOR)
        body = result.json()
        assert "conteudo extraido" in body.pop("payload")
        assert body == {
            "jobId": job["jobId"],
            "documentId": job["documentId"],
            "status": "COMPLETED",
            "requestedMode": "STANDARD",
            "pipelineVersion": "dev-sha",
            "outputVersion": "1.0.0",
            "confidence": 0.95,
            "warnings": [],
        }

    async def test_partial_result(self, server: Server) -> None:
        job = (await server.submit("[[ILLEGIBLE]]")).json()
        await server.wait_for(job["jobId"], "PARTIAL")
        result = (await server.http.get(f"/v1/parsing/jobs/{job['jobId']}/result")).json()
        assert (result["payload"], result["warnings"]) == ("[ilegivel]", ["ILLEGIBLE_CONTENT"])

    async def test_reused_result_answers_201(self, server: Server) -> None:
        await server.completed_job()
        reused = await server.submit()
        assert reused.status_code == 201
        assert (reused.json()["status"], reused.json()["reusedResult"]) == ("COMPLETED", True)
        forced = await server.http.post(
            "/v1/parsing/jobs", files=pdf_upload("conteudo"), data={"forceReprocess": "true"}
        )
        assert forced.status_code == 202

    async def test_reprocess_keeps_the_original_history(self, server: Server) -> None:
        original = await server.completed_job()
        response = await server.http.post(
            f"/v1/parsing/jobs/{original['jobId']}/reprocess", json={"reason": "model update"}
        )
        assert response.status_code == 202
        derived = response.json()["jobId"]
        assert derived != original["jobId"]
        await server.wait_for(derived, "COMPLETED")
        stored = await server.deps.jobs.find_by_id(derived)
        assert stored is not None
        assert stored.reprocess_of_job_id == original["jobId"]
        assert len(await server.deps.attempts.list_by_job_id(original["jobId"])) == 1

        without_reason = await server.http.post(f"/v1/parsing/jobs/{original['jobId']}/reprocess")
        assert (without_reason.status_code, without_reason.json()["message"]) == (
            400,
            "Reprocess reason is required",
        )

    async def test_replay_of_a_dead_letter(self, server: Server) -> None:
        original = await server.completed_job()
        await server.deps.dead_letters.save(
            DeadLetterRecord(
                dlq_event_id="dlq-1",
                job_id=original["jobId"],
                attempt_id="attempt-1",
                trace_id="trace-dlq",
                queue_name="document-processing.requested",
                reason_code="DLQ_ERROR",
                reason_message="retries exhausted",
                retry_count=3,
                payload_snapshot={},
                first_seen_at=NOW,
                last_seen_at=NOW,
                retention_until=NOW,
            )
        )
        response = await server.http.post(
            "/v1/parsing/dead-letters/dlq-1/replay",
            json={"reason": "manual replay"},
            headers={"x-trace-id": "trace-replay"},
        )
        assert (response.status_code, response.headers["x-trace-id"]) == (202, "trace-replay")
        await server.wait_for(response.json()["jobId"], "COMPLETED")
        dead_letter = await server.deps.dead_letters.find_by_id("dlq-1")
        assert dead_letter is not None
        assert dead_letter.replayed_at == NOW

    async def test_publication_failure_reaches_the_status(self, start: StartServer) -> None:
        publisher = RecordingPublisher()
        publisher.error = RuntimeError("publisher offline")
        server: Server = await start(publisher=publisher)
        job = await server.submit()
        assert job.status_code == 202
        await server.wait_for(job.json()["jobId"], "FAILED")
        assert (await server.http.get(f"/v1/parsing/jobs/{job.json()['jobId']}/result")).status_code == 404


class TestErrors:
    async def test_missing_file(self, server: Server) -> None:
        response = await server.http.post("/v1/parsing/jobs")
        assert response.status_code == 400
        assert response.headers["x-trace-id"]
        assert response.json() == {"errorCode": "VALIDATION_ERROR", "message": "file is required"}

    async def test_unknown_job(self, server: Server) -> None:
        response = await server.http.get("/v1/parsing/jobs/job-404")
        assert response.status_code == 404
        assert response.json() == {
            "errorCode": "NOT_FOUND",
            "message": "Processing job not found",
            "metadata": {"jobId": "job-404"},
        }

    @pytest.mark.parametrize("role", ["INVALID", "owner", ""])
    @pytest.mark.parametrize(
        ("method", "path"),
        [
            ("POST", "/v1/parsing/jobs"),
            ("GET", "/v1/parsing/jobs/job-1"),
            ("POST", "/v1/parsing/dead-letters/dlq-1/replay"),
            ("GET", "/v1/ops/jobs/job-1/context"),
            ("GET", "/v1/templates"),
        ],
    )
    async def test_invalid_role(self, server: Server, method: str, path: str, role: str) -> None:
        response = await server.http.request(method, path, headers={"x-role": role})
        assert response.status_code == 400
        assert response.headers["x-trace-id"]
        assert response.json() == {
            "errorCode": "VALIDATION_ERROR",
            "message": "Invalid x-role header",
            "metadata": {"header": "x-role", "acceptedValues": ["OWNER", "OPERATOR"], "receivedValue": role},
        }

    async def test_operator_cannot_reprocess(self, server: Server) -> None:
        response = await server.http.post(
            "/v1/parsing/jobs/job-1/reprocess", json={"reason": "x"}, headers=OPERATOR
        )
        assert response.status_code == 403
        assert response.json() == {
            "errorCode": "AUTHORIZATION_ERROR",
            "message": "Only OWNER can request reprocessing",
        }

    async def test_framework_errors_use_the_same_envelope(self, server: Server) -> None:
        unknown = await server.http.get("/v1/unknown")
        assert (unknown.status_code, unknown.json()["errorCode"]) == (404, "NOT_FOUND")
        malformed = await server.http.post(
            "/v1/templates", content="{", headers={"content-type": "application/json"}
        )
        assert (malformed.status_code, malformed.json()["errorCode"]) == (400, "VALIDATION_ERROR")

    async def test_unexpected_failure_is_logged_but_not_shown(
        self, server: Server, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def broken(*_: object) -> None:
            raise RuntimeError("db:27017 refused ana@example.com")

        monkeypatch.setattr(server.deps.templates, "list_by_status", broken)
        response = await server.http.get("/v1/templates", headers={"x-trace-id": "trace-500"})
        assert response.status_code == 500
        assert response.headers["x-trace-id"] == "trace-500"
        assert response.json() == {"errorCode": "FATAL_FAILURE", "message": "Internal server error"}

        logging = server.deps.observability.logging
        assert isinstance(logging, InMemoryLogging)
        entry = logging.entries[-1]
        assert (entry.level, entry.trace_id) == ("error", "trace-500")
        assert entry.data is not None
        assert (entry.data["request"], entry.data["errorType"]) == ("GET /v1/templates", "RuntimeError")
        assert entry.data["errorMessage"].endswith("refused [email]")
        assert "in broken" in entry.data["stack"]
        # The operational context reads the telemetry, so the stack must not reach it.
        assert await server.deps.telemetry.list_by_trace_id("trace-500") == []

    async def test_default_actor(self, server: Server) -> None:
        await server.completed_job()
        events = await server.deps.audit.list_all()
        actors = {event.actor.actor_id for event in events if event.event_type == "JOB_STATUS_QUERIED"}
        assert actors == {"local-owner"}


class TestSubmitAndWait:
    PATH = "/v1/dev/parsing/jobs/submit-and-wait"

    async def test_disabled_by_default(self, server: Server) -> None:
        assert (await server.http.post(self.PATH, files=pdf_upload("x"))).status_code == 404

    async def test_returns_the_job_and_its_result(self, start: StartServer) -> None:
        server: Server = await start(submit_and_wait=WaitSettings(5, 2000))
        response = await server.http.post(self.PATH, files=pdf_upload("submit and wait"))
        assert response.status_code == 200
        assert response.json()["job"]["status"] == "COMPLETED"
        assert "submit and wait" in response.json()["result"]["payload"]

    async def test_timeout(self, start: StartServer) -> None:
        server: Server = await start(
            publisher=RecordingPublisher(), submit_and_wait=WaitSettings(poll_interval_ms=5, timeout_ms=25)
        )
        response = await server.http.post(self.PATH, files=pdf_upload("x"))
        assert (response.status_code, response.json()["errorCode"]) == (504, "TIMEOUT")
        assert response.json()["metadata"]["jobId"]

    async def test_failed_job(self, start: StartServer) -> None:
        publisher = RecordingPublisher()
        publisher.error = RuntimeError("offline")
        server: Server = await start(publisher=publisher, submit_and_wait=WaitSettings(5, 2000))
        response = await server.http.post(self.PATH, files=pdf_upload("x"))
        assert (response.status_code, response.json()["errorCode"]) == (409, "TRANSIENT_FAILURE")
        assert response.json()["metadata"]["status"] == "FAILED"


class TestOperations:
    async def test_context_and_panel_hide_personal_data(self, server: Server) -> None:
        job = await server.completed_job("<script>alert(1)</script>", **{"x-trace-id": "trace-ops"})
        response = await server.http.get(f"/v1/ops/jobs/{job['jobId']}/context", headers=OPERATOR)
        assert response.status_code == 200
        context = response.json()
        assert context["summary"]["status"] == "COMPLETED"
        assert context["queuePublication"]["flowType"] == "submission"
        assert "trace-ops" in context["traceIds"]
        assert {artifact["artifactType"]: artifact["previewText"] for artifact in context["artifacts"]} == {
            "OCR_JSON": "cpf [cpf] email [email]",
            "LLM_PROMPT": "cpf [cpf] [token]",
            "LLM_RESPONSE": "email [email]",
        }
        assert {event["kind"] for event in context["telemetryEvents"]} == {"log", "metric", "span"}

        panel = await server.http.get(f"/ops/jobs/{job['jobId']}", headers=OPERATOR)
        assert panel.status_code == 200
        assert panel.headers["content-type"] == "text/html; charset=utf-8"
        for expected in ("Operational Context", job["jobId"], "Queue Publication", "cpf [cpf] email [email]"):
            assert expected in panel.text
        assert "<script>" not in panel.text
        for page in (response.text, panel.text):
            for secret in ("123.456.789-00", "paciente@example.com", "sk_live_secret"):
                assert secret not in page

    async def test_panel_of_a_job_with_nothing_yet(self, server: Server) -> None:
        await server.deps.jobs.save(queued_job())
        panel = await server.http.get("/ops/jobs/job-1")
        assert "No result persisted yet." in panel.text
        assert "No queue publication outbox record" in panel.text
        assert (await server.http.get("/ops/jobs/job-404")).status_code == 404


DRAFT: dict[str, Any] = {
    "matchingRules": {"requiredAnchors": ["ficha clinica"], "optionalAnchors": ["paciente"], "minScore": 0},
    "fields": [
        {"key": "patient_name", "label": "Paciente", "type": "TEXT", "required": True},
        {"key": "birth_date", "label": "Nascimento", "type": "DATE", "required": False},
    ],
    "checkboxes": [{"key": "fever", "label": "Febre", "required": False}],
}


class TestTemplates:
    @staticmethod
    async def publish(server: Server) -> str:
        created = await server.http.post("/v1/templates", json={"name": "Ficha clinica", "draft": DRAFT})
        assert created.status_code == 201
        template_id: str = created.json()["templateId"]
        published = await server.http.post(f"/v1/templates/{template_id}/versions/1/publish")
        assert published.status_code == 200
        return template_id

    async def test_lifecycle(self, server: Server) -> None:
        template_id = await self.publish(server)
        path = f"/v1/templates/{template_id}"
        draft = await server.http.put(f"{path}/draft", json=DRAFT)
        assert [version["status"] for version in draft.json()["versions"]] == ["PUBLISHED", "DRAFT"]
        again = await server.http.post(f"{path}/versions/2/publish")
        assert [version["status"] for version in again.json()["versions"]] == ["DEPRECATED", "PUBLISHED"]
        archived = await server.http.post(f"{path}/archive")
        assert (archived.status_code, archived.json()["status"]) == (200, "ARCHIVED")
        assert (await server.http.get(path)).json() == archived.json()

        assert (await server.http.get("/v1/templates?status=ACTIVE")).json() == []
        for query in ("", "?status=", "?status=ARCHIVED"):
            assert len((await server.http.get(f"/v1/templates{query}", headers=OPERATOR)).json()) == 1
        events = await server.deps.audit.list_all()
        assert {(event.aggregate_type, event.aggregate_id) for event in events} == {("TEMPLATE", template_id)}
        assert [event.event_type for event in events] == [
            "TEMPLATE_CREATED",
            "TEMPLATE_VERSION_PUBLISHED",
            "TEMPLATE_DRAFT_SAVED",
            "TEMPLATE_VERSION_PUBLISHED",
            "TEMPLATE_ARCHIVED",
        ]

    async def test_classify(self, server: Server) -> None:
        unknown = await server.http.post("/v1/templates/classify", json={"text": "qualquer coisa"})
        assert unknown.json()["reason"] == "NO_PUBLISHED_TEMPLATES"

        template_id = await self.publish(server)
        text = "FICHA CLÍNICA\nPaciente: Ana Souza\nNascimento: 04/01/2000\nFebre: [marcado]"
        response = await server.http.post("/v1/templates/classify", json={"text": text}, headers=OPERATOR)
        body = response.json()
        assert (response.status_code, body["status"], body["templateId"]) == (200, "MATCHED", template_id)
        assert [field["value"] for field in body["fields"]] == ["Ana Souza", "2000-01-04"]
        assert [checkbox["status"] for checkbox in body["checkboxes"]] == ["CHECKED"]
        assert await server.deps.jobs.list_all() == []

    @pytest.mark.parametrize(
        ("method", "path", "body", "status", "code"),
        [
            ("POST", "", {}, 400, "VALIDATION_ERROR"),
            ("POST", "", ["not", "an", "object"], 400, "VALIDATION_ERROR"),
            ("POST", "", {"name": "Outra", "draft": {**DRAFT, "fields": [{"key": "Bad Key"}]}}, 400, None),
            ("POST", "", {"name": "FICHA CLÍNICA"}, 409, "CONFLICT"),
            ("POST", "/classify", {}, 400, "VALIDATION_ERROR"),
            ("GET", "/template-404", None, 404, "NOT_FOUND"),
            ("POST", "/template-1/versions/abc/publish", None, 400, "VALIDATION_ERROR"),
            ("GET", "?status=DELETED", None, 400, "VALIDATION_ERROR"),
        ],
    )
    async def test_rejections(
        self, server: Server, method: str, path: str, body: Any, status: int, code: str | None
    ) -> None:
        await self.publish(server)
        response = await server.http.request(method, f"/v1/templates{path}", json=body)
        assert response.status_code == status
        assert response.json()["errorCode"] == (code or "VALIDATION_ERROR")

    async def test_operator_cannot_write(self, server: Server) -> None:
        response = await server.http.post("/v1/templates", json={"name": "Ficha"}, headers=OPERATOR)
        assert response.status_code == 403
        assert await server.deps.audit.list_all() == []

    async def test_result_shows_the_match_only_when_the_worker_classified(self, server: Server) -> None:
        match = TemplateMatchSnapshot(
            status="MATCHED",
            template_id="template-1",
            fields=[],
            checkboxes=[],
            missing_required=[],
            classified_at="2026-03-25T12:00:00.000Z",
        )
        for job_id, snapshot in (("job-with", match), ("job-without", None)):
            await server.deps.jobs.save(queued_job(job_id))
            await server.deps.results.save(
                build_result(result_id=f"result-{job_id}", job_id=job_id, template_match=snapshot)
            )
        with_match = (await server.http.get("/v1/parsing/jobs/job-with/result")).json()
        assert with_match["templateMatch"] == match.to_document()
        assert "templateMatch" not in (await server.http.get("/v1/parsing/jobs/job-without/result")).json()


class TestChosenTemplate:
    """The text never has the anchors of the template, so only the choice explains the fields."""

    TEXT = "Paciente: Ana Souza\nResponsavel: Bia Lima"

    @staticmethod
    async def publish(server: Server, label: str = "Paciente") -> str:
        """The label tells the versions apart: each one reads a different person."""
        draft = {**DRAFT, "checkboxes": [], "fields": [{**DRAFT["fields"][0], "label": label}]}
        created = await server.http.post("/v1/templates", json={"name": "Ficha clinica", "draft": draft})
        template_id: str = created.json()["templateId"]
        await server.http.post(f"/v1/templates/{template_id}/versions/1/publish")
        return template_id

    @staticmethod
    async def publish_version_2(server: Server, template_id: str) -> None:
        path = f"/v1/templates/{template_id}"
        fields = [{**DRAFT["fields"][0], "label": "Responsavel"}]
        await server.http.put(f"{path}/draft", json={**DRAFT, "checkboxes": [], "fields": fields})
        published = await server.http.post(f"{path}/versions/2/publish")
        assert published.status_code == 200

    @staticmethod
    async def value_read(server: Server, job_id: str) -> tuple[int, str]:
        match = (await server.result(job_id))["templateMatch"]
        return match["templateVersion"], match["fields"][0]["value"]

    async def test_job_and_result_show_the_template_that_read_the_fields(self, start: StartServer) -> None:
        # In required mode, classifying this text would fail the job.
        options = WorkerOptions(extraction=EchoExtraction(), template_mode="required")
        server: Server = await start(worker=options)
        template_id = await self.publish(server)
        response = await server.submit_with(template_id, self.TEXT)
        job = response.json()
        assert response.status_code == 202
        assert job["template"] == {"templateId": template_id, "templateVersion": 1}

        await server.wait_for(job["jobId"], "COMPLETED")
        status = (await server.http.get(f"/v1/parsing/jobs/{job['jobId']}")).json()
        assert status["template"] == job["template"]
        match = (await server.result(job["jobId"]))["templateMatch"]
        assert match.pop("fields")[0]["value"] == "Ana Souza"
        assert match == {
            "status": "SELECTED",
            "templateId": template_id,
            "templateName": "Ficha clinica",
            "templateVersion": 1,
            "checkboxes": [],
            "missingRequired": [],
            "classifiedAt": "2026-03-25T12:00:00.000Z",
        }

    async def test_missing_required_field_makes_the_result_partial(self, server: Server) -> None:
        template_id = await self.publish(server)
        job = (await server.submit_with(template_id, "outro documento")).json()
        await server.wait_for(job["jobId"], "PARTIAL")
        result = await server.result(job["jobId"])
        assert result["warnings"] == ["TEMPLATE_REQUIRED_FIELD_MISSING"]
        assert result["templateMatch"]["missingRequired"] == ["patient_name"]

    async def test_unusable_templates_are_rejected_before_anything_is_stored(self, server: Server) -> None:
        archived = await self.publish(server)
        await server.http.post(f"/v1/templates/{archived}/archive")
        created = await server.http.post("/v1/templates", json={"name": "Rascunho", "draft": DRAFT})
        unpublished = created.json()["templateId"]

        for template_id, status, code, message in (
            ("template-404", 404, "NOT_FOUND", "Template not found"),
            (archived, 409, "CONFLICT", "Template is archived"),
            (unpublished, 409, "CONFLICT", "Template has no published version"),
        ):
            response = await server.submit_with(template_id, self.TEXT)
            assert response.status_code == status
            assert response.json() == {
                "errorCode": code,
                "message": message,
                "metadata": {"templateId": template_id},
            }
        assert await server.deps.jobs.list_all() == []
        events = {event.event_type for event in await server.deps.audit.list_all()}
        assert "DOCUMENT_STORED" not in events

    async def test_llm_fallback_runs_only_without_a_template(self, start: StartServer) -> None:
        llm = RecordingLlm()
        server: Server = await start(worker=WorkerOptions(renderer=TextRenderer(), llm=llm))
        template_id = await self.publish(server)
        text = f"{self.TEXT}\n[[HANDWRITING:observacao]]"

        chosen = (await server.submit_with(template_id, text)).json()
        await server.wait_for(chosen["jobId"], "PARTIAL")
        result = await server.result(chosen["jobId"])
        assert llm.requests == []
        assert result["payload"].endswith("[manuscrito] [ilegivel]")
        assert await self.value_read(server, chosen["jobId"]) == (1, "Ana Souza")

        await server.completed_job(text)
        assert [request.target_type for request in llm.requests] == ["HANDWRITING"]

    async def test_result_is_reused_only_for_the_same_template_version(self, server: Server) -> None:
        template_id = await self.publish(server)
        first = (await server.submit_with(template_id, self.TEXT)).json()
        await server.wait_for(first["jobId"], "COMPLETED")

        again = await server.submit_with(template_id, self.TEXT)
        assert (again.status_code, again.json()["reusedResult"]) == (201, True)
        assert again.json()["template"] == first["template"]
        assert await self.value_read(server, again.json()["jobId"]) == (1, "Ana Souza")

        await self.publish_version_2(server, template_id)
        newer = await server.submit_with(template_id, self.TEXT)
        assert (newer.status_code, newer.json()["template"]["templateVersion"]) == (202, 2)
        await server.wait_for(newer.json()["jobId"], "COMPLETED")
        assert await self.value_read(server, newer.json()["jobId"]) == (2, "Bia Lima")

    async def test_submission_without_a_template_stays_as_it_was(self, server: Server) -> None:
        template_id = await self.publish(server)
        chosen = (await server.submit_with(template_id, self.TEXT)).json()
        await server.wait_for(chosen["jobId"], "COMPLETED")

        # An empty form field is the same as no choice.
        plain = await server.submit_with("", self.TEXT)
        assert plain.status_code == 202
        assert set(plain.json()) == JOB_FIELDS
        await server.wait_for(plain.json()["jobId"], "COMPLETED")
        assert "templateMatch" not in await server.result(plain.json()["jobId"])
        stored = await server.deps.results.find_by_job_id(plain.json()["jobId"])
        document = await server.deps.documents.find_by_id(plain.json()["documentId"])
        assert stored is not None
        assert document is not None
        assert stored.compatibility_key == f"{document.hash}:STANDARD:dev-sha:1.0.0"

    async def test_automatic_retry_keeps_the_version_of_the_submission(self, start: StartServer) -> None:
        server: Server = await start(worker=WorkerOptions(extraction=FailsOnce()))
        template_id = await self.publish(server)
        job = (await server.submit_with(template_id, self.TEXT)).json()
        async with asyncio.timeout(5):
            while len(await server.deps.attempts.list_by_job_id(job["jobId"])) < 2:  # noqa: ASYNC110
                await asyncio.sleep(0.005)

        await self.publish_version_2(server, template_id)
        server.clock.advance(minutes=1)
        await server.worker.dispatcher.dispatch_available()
        await server.wait_for(job["jobId"], "COMPLETED")
        assert await self.value_read(server, job["jobId"]) == (1, "Ana Souza")

    @pytest.mark.parametrize("flow", ["reprocess", "replay"])
    async def test_reprocess_and_replay_use_the_version_published_now(
        self, server: Server, flow: str
    ) -> None:
        template_id = await self.publish(server)
        original = (await server.submit_with(template_id, self.TEXT)).json()
        await server.wait_for(original["jobId"], "COMPLETED")
        await server.deps.dead_letters.save(
            DeadLetterRecord(
                dlq_event_id="dlq-1",
                job_id=original["jobId"],
                attempt_id="attempt-1",
                trace_id="trace-dlq",
                queue_name="document-processing.requested",
                reason_code="DLQ_ERROR",
                reason_message="retries exhausted",
                retry_count=3,
                payload_snapshot={},
                first_seen_at=NOW,
                last_seen_at=NOW,
                retention_until=NOW,
            )
        )
        path = {
            "reprocess": f"/v1/parsing/jobs/{original['jobId']}/reprocess",
            "replay": "/v1/parsing/dead-letters/dlq-1/replay",
        }[flow]
        await self.publish_version_2(server, template_id)

        response = await server.http.post(path, json={"reason": "template corrigido"})
        assert response.json()["template"] == {"templateId": template_id, "templateVersion": 2}
        await server.wait_for(response.json()["jobId"], "COMPLETED")
        assert await self.value_read(server, response.json()["jobId"]) == (2, "Bia Lima")
        assert await self.value_read(server, original["jobId"]) == (1, "Ana Souza")

    async def test_reprocess_is_rejected_when_the_template_was_archived(self, server: Server) -> None:
        template_id = await self.publish(server)
        job = (await server.submit_with(template_id, self.TEXT)).json()
        await server.wait_for(job["jobId"], "COMPLETED")
        await server.http.post(f"/v1/templates/{template_id}/archive")
        response = await server.http.post(
            f"/v1/parsing/jobs/{job['jobId']}/reprocess", json={"reason": "de novo"}
        )
        assert (response.status_code, response.json()["message"]) == (409, "Template is archived")

    async def test_operations_show_the_template(self, server: Server) -> None:
        template_id = await self.publish(server)
        job = (await server.submit_with(template_id, self.TEXT)).json()
        await server.wait_for(job["jobId"], "COMPLETED")
        context = (await server.http.get(f"/v1/ops/jobs/{job['jobId']}/context")).json()
        assert context["summary"]["template"] == job["template"]
        [accepted] = [event for event in context["auditEvents"] if event["eventType"] == "DOCUMENT_ACCEPTED"]
        assert accepted["metadata"]["template"] == job["template"]
        panel = await server.http.get(f"/ops/jobs/{job['jobId']}")
        assert f"{template_id} v1" in panel.text


@pytest.mark.native_pdf
async def test_real_pdf_goes_through_the_whole_pipeline(start: StartServer) -> None:
    from document_parser.infrastructure.native_tools import PopplerPdfTools

    server: Server = await start(
        worker=WorkerOptions(),
        count_pdf_pages=PopplerPdfTools().count_pages,
        submit_and_wait=WaitSettings(50, 30_000),
    )
    upload = {"file": ("clinical.pdf", PDF_FIXTURE.read_bytes(), "application/pdf")}
    response = await server.http.post("/v1/dev/parsing/jobs/submit-and-wait", files=upload)
    assert response.status_code == 200
    result = response.json()["result"]
    assert result["payload"].strip()
    assert "%PDF" not in result["payload"]
    broken = {"file": ("broken.pdf", b"not a pdf", "application/pdf")}
    rejected = await server.http.post("/v1/parsing/jobs", files=broken)
    assert rejected.status_code == 500
    assert rejected.json() == {"errorCode": "FATAL_FAILURE", "message": "Native PDF/OCR command failed"}
