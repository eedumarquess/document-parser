"""API and worker connected by the in-memory queue, and the fakes the end-to-end tests use."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from document_parser.infrastructure.dependencies import Dependencies
from document_parser.kernel.constants import DEFAULT_PAGE_DPI, ArtifactType, JobStatus
from document_parser.kernel.errors import TransientFailureError
from document_parser.kernel.records import ArtifactReference, ProcessingOutcome
from document_parser.worker.bootstrap import Worker
from document_parser.worker.context import ProcessingContext
from document_parser.worker.extraction.model import LlmRequest, LlmResponse, RenderedPage
from document_parser.worker.extraction.pages import split_text_pages

from ..support import (
    FixedClock,
    build_outcome,
    pdf_bytes,
)

OPERATOR = {"x-role": "OPERATOR"}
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

DRAFT: dict[str, Any] = {
    "matchingRules": {"requiredAnchors": ["ficha clinica"], "optionalAnchors": ["paciente"], "minScore": 0},
    "fields": [
        {"key": "patient_name", "label": "Paciente", "type": "TEXT", "required": True},
        {"key": "birth_date", "label": "Nascimento", "type": "DATE", "required": False},
    ],
}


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


class TextRenderer:
    """Lets the real pipeline read the text of the fake PDFs, without Poppler."""

    async def render(
        self, mime_type: str, original: bytes, page_count: int, dpi: int = DEFAULT_PAGE_DPI
    ) -> list[RenderedPage]:
        return split_text_pages(original, page_count)


class FailsOnce(TextRenderer):
    """The first attempt fails in a way that schedules a retry."""

    def __init__(self) -> None:
        self.failed = False

    async def render(
        self, mime_type: str, original: bytes, page_count: int, dpi: int = DEFAULT_PAGE_DPI
    ) -> list[RenderedPage]:
        if not self.failed:
            self.failed = True
            raise TransientFailureError("busy")
        return await super().render(mime_type, original, page_count, dpi)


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
        """Fails right away when the job ends in another status."""
        async with asyncio.timeout(5):
            path = f"/v1/parsing/jobs/{job_id}"
            while (current := (await self.http.get(path)).json()["status"]) != status:
                assert current not in ("COMPLETED", "PARTIAL"), current
                await asyncio.sleep(0.005)

    async def completed_job(self, text: str = "conteudo", **headers: str) -> dict[str, Any]:
        job: dict[str, Any] = (await self.submit(text, **headers)).json()
        await self.wait_for(job["jobId"], "COMPLETED")
        return job


def pdf_upload(text: str) -> dict[str, tuple[str, bytes, str]]:
    return {"file": ("sample.pdf", pdf_bytes(body=text), "application/pdf")}


type StartServer = Callable[..., Any]
