"""Builders and fakes shared by the tests."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from document_parser.kernel.constants import (
    DEFAULT_OUTPUT_VERSION,
    DEFAULT_PAGE_DPI,
    DEFAULT_PIPELINE_VERSION,
    DEFAULT_PROCESSING_QUEUE_NAME,
    JobStatus,
    Role,
)
from document_parser.kernel.errors import FatalFailureError, TransientFailureError
from document_parser.kernel.records import AuditActor, JobRequestedMessage, ProcessingOutcome
from document_parser.kernel.serialization import iso
from document_parser.processing.lifecycle import (
    create_submission_job,
    mark_job_publish_pending,
    mark_job_queued,
    mark_job_stored,
    mark_job_validated,
)
from document_parser.processing.models import (
    AttemptRecord,
    DocumentRecord,
    JobRecord,
    ResultRecord,
    StorageReference,
)
from document_parser.templates.template import (
    TemplateRecord,
    create_template,
    publish_template_version,
    save_draft_version,
)
from document_parser.worker.bootstrap import WorkerOptions
from document_parser.worker.extraction.model import OcrText, RenderedPage
from document_parser.worker.extraction.pages import DocumentOcrEngine

NOW = datetime(2026, 3, 25, 12, tzinfo=UTC)
OWNER = AuditActor(actor_id="owner-1", role=Role.OWNER)
OPERATOR = AuditActor(actor_id="operator-1", role=Role.OPERATOR)


class FixedClock:
    def __init__(self, now: datetime = NOW) -> None:
        self.current = now

    def now(self) -> datetime:
        return self.current

    def advance(self, **delta: float) -> None:
        self.current += timedelta(**delta)


class IncrementalIds:
    def __init__(self, start: int = 0) -> None:
        self._sequence = start

    def next(self, prefix: str) -> str:
        self._sequence += 1
        return f"{prefix}-{self._sequence}"


class RecordingPublisher:
    """Publisher that can be told to fail."""

    def __init__(self) -> None:
        self.messages: list[JobRequestedMessage] = []
        self.retry_messages: list[tuple[JobRequestedMessage, int]] = []
        self.error: Exception | None = None

    async def publish_requested(self, message: JobRequestedMessage) -> None:
        if self.error is not None:
            raise self.error
        self.messages.append(message)

    async def publish_retry(self, message: JobRequestedMessage, retry_attempt: int) -> None:
        await self.publish_requested(message)
        self.retry_messages.append((message, retry_attempt))


def published_template(name: str, definition: dict[str, Any]) -> TemplateRecord:
    template = create_template(template_id=f"template-{name.lower()}", name=name, now=NOW)
    return publish_template_version(save_draft_version(template, definition, NOW), 1, NOW)


def pdf_bytes(pages: int = 1, body: str = "hello world") -> bytes:
    """Not a real PDF: just enough markers for the fake page counter."""
    markers = "\n".join(["/Type /Page"] * pages)
    return f"%PDF-1.4\n{markers}\n{body}".encode()


async def count_fake_pages(pdf: bytes) -> int:
    return pdf.count(b"/Type /Page")


def build_message(**changes: Any) -> JobRequestedMessage:
    values: dict[str, Any] = {
        "document_id": "doc-1",
        "job_id": "job-1",
        "attempt_id": "attempt-1",
        "trace_id": "trace-1",
        "requested_mode": "STANDARD",
        "pipeline_version": DEFAULT_PIPELINE_VERSION,
        "published_at": iso(NOW),
    }
    return JobRequestedMessage(**(values | changes))


def build_document(**changes: Any) -> DocumentRecord:
    values: dict[str, Any] = {
        "document_id": "doc-1",
        "hash": "sha256:hash",
        "original_file_name": "sample.pdf",
        "mime_type": "application/pdf",
        "file_size_bytes": 100,
        "page_count": 1,
        "storage_reference": StorageReference(bucket="documents", object_key="original/doc-1/sample.pdf"),
        "retention_until": NOW + timedelta(days=30),
        "created_at": NOW,
        "updated_at": NOW,
    }
    return DocumentRecord(**(values | changes))


def received_job(
    job_id: str = "job-1", document_id: str = "doc-1", force_reprocess: bool = False
) -> JobRecord:
    return create_submission_job(
        job_id=job_id,
        document_id=document_id,
        requested_mode="STANDARD",
        queue_name=DEFAULT_PROCESSING_QUEUE_NAME,
        pipeline_version=DEFAULT_PIPELINE_VERSION,
        output_version=DEFAULT_OUTPUT_VERSION,
        requested_by=OWNER,
        force_reprocess=force_reprocess,
        template=None,
        now=NOW,
    )


def publish_pending_job(job_id: str = "job-1", document_id: str = "doc-1") -> JobRecord:
    validated = mark_job_validated(received_job(job_id, document_id), NOW)
    return mark_job_publish_pending(mark_job_stored(validated, NOW), NOW)


def queued_job(job_id: str = "job-1", document_id: str = "doc-1") -> JobRecord:
    return mark_job_queued(publish_pending_job(job_id, document_id), NOW)


def build_attempt(**changes: Any) -> AttemptRecord:
    values: dict[str, Any] = {
        "attempt_id": "attempt-1",
        "job_id": "job-1",
        "attempt_number": 1,
        "pipeline_version": DEFAULT_PIPELINE_VERSION,
        "status": "QUEUED",
        "created_at": NOW,
    }
    return AttemptRecord(**(values | changes))


def build_result(**changes: Any) -> ResultRecord:
    values: dict[str, Any] = {
        "result_id": "result-1",
        "job_id": "job-1",
        "document_id": "doc-1",
        "compatibility_key": f"sha256:hash:STANDARD:{DEFAULT_PIPELINE_VERSION}:{DEFAULT_OUTPUT_VERSION}",
        "status": JobStatus.COMPLETED,
        "requested_mode": "STANDARD",
        "pipeline_version": DEFAULT_PIPELINE_VERSION,
        "output_version": DEFAULT_OUTPUT_VERSION,
        "confidence": 0.98,
        "warnings": [],
        "payload": "texto consolidado",
        "engine_used": "OCR",
        "created_at": NOW,
        "updated_at": NOW,
        "retention_until": NOW + timedelta(days=90),
    }
    return ResultRecord(**(values | changes))


def build_outcome(**changes: Any) -> ProcessingOutcome:
    values: dict[str, Any] = {
        "status": JobStatus.COMPLETED,
        "engine_used": "OCR",
        "confidence": 0.95,
        "warnings": [],
        "payload": "texto consolidado",
        "artifacts": [],
        "normalization_version": "git:norm",
    }
    return ProcessingOutcome(**(values | changes))


@dataclass(frozen=True, slots=True)
class TextPage(RenderedPage):
    """A page that is only text: there is no image for the OCR to read."""

    source_text: str = ""


def split_text_pages(original: bytes, page_count: int) -> list[RenderedPage]:
    """Splits at [[PAGE_BREAK]] or form feed, with at least page_count pages."""
    chunks = re.split(r"\[\[PAGE_BREAK\]\]|\f", original.decode("utf-8", errors="replace"))
    chunks += [""] * (page_count - len(chunks))
    return [TextPage(number, source_text=chunk.strip()) for number, chunk in enumerate(chunks, start=1)]


class TextRenderer:
    """Lets the real pipeline read the text of the fake documents, without Poppler.

    [[TRANSIENT_FAILURE]] and [[FATAL_FAILURE]] exercise the retry and dead letter flows.
    """

    async def render(
        self, mime_type: str, original: bytes, page_count: int, dpi: int = DEFAULT_PAGE_DPI
    ) -> list[RenderedPage]:
        if b"[[TRANSIENT_FAILURE]]" in original:
            raise TransientFailureError("Deterministic extraction pipeline transient failure")
        if b"[[FATAL_FAILURE]]" in original:
            raise FatalFailureError("Simulated fatal failure")
        return split_text_pages(original, page_count)


def read_marked_text(source_text: str) -> OcrText:
    """Deterministic OCR for text pages, with markers that simulate each reading problem."""
    text = "" if "[[OCR_EMPTY]]" in source_text else source_text.strip()
    if not text:
        confidence = 0.12
    elif "[[LOW_CONFIDENCE]]" in text:
        confidence = 0.34
    else:
        confidence = 0.94
    if "[[ILLEGIBLE]]" in source_text:
        confidence = min(confidence, 0.62)
    return OcrText(text, confidence, {"provider": "deterministic-ocr", "rawTextLength": len(text)})


class MarkedTextOcr(DocumentOcrEngine):
    """Reads text pages by their markers, and the others as the worker does."""

    async def extract(self, page: RenderedPage) -> OcrText:
        if isinstance(page, TextPage):
            return read_marked_text(page.source_text)
        return await super().extract(page)


def text_worker_options(**changes: Any) -> WorkerOptions:
    return WorkerOptions(**({"renderer": TextRenderer(), "ocr": MarkedTextOcr()} | changes))
