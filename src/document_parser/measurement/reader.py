"""Reads one document exactly like the worker does, but without job, queue or database."""

import time
from collections import defaultdict
from dataclasses import dataclass, field, replace

from ..api.submission import ensure_acceptable
from ..infrastructure.dependencies import Dependencies
from ..infrastructure.native_tools import PopplerPdfTools
from ..kernel.constants import (
    DEFAULT_OUTPUT_VERSION,
    DEFAULT_PAGE_DPI,
    DEFAULT_PIPELINE_VERSION,
    Role,
)
from ..kernel.errors import ApplicationError, ValidationError, error_message
from ..kernel.observability import InMemoryLogging, InMemoryMetrics, InMemoryTracing, Observability
from ..kernel.records import AuditActor, JobRequestedMessage, PointReading, TemplateChoice
from ..kernel.serialization import iso, utc_now
from ..processing.lifecycle import create_pending_attempt, create_submission_job
from ..processing.models import DocumentRecord, StorageReference
from ..templates.template import TemplateDefinition, create_template, save_draft_version
from ..worker.bootstrap import WorkerOptions, build_template_reading
from ..worker.context import ProcessingContext
from ..worker.extraction.model import OcrEngine, OcrText, PageRenderer, RenderedPage
from ..worker.extraction.pages import PDF_MIME_TYPE

_CHOICE = TemplateChoice(template_id="template-measured", template_version=1)


@dataclass(slots=True)
class Timing:
    """Milliseconds spent on one document. The OCR reads whole pages, so it has no time per point."""

    total: float = 0
    rendering: float = 0
    """Turning the file into pages, before any engine."""
    engines: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    points: dict[str, float] = field(default_factory=lambda: defaultdict(float))

    def add(self, key: str, engine: str, milliseconds: float) -> None:
        self.engines[engine] += milliseconds
        self.points[key] += milliseconds


@dataclass(frozen=True, slots=True)
class ReadDocument:
    points: dict[str, PointReading]
    timing: Timing
    failure: str | None = None
    opened: bool = True
    """False when no page could be seen: the file is refused or broken, or an external program failed."""


@dataclass(frozen=True, slots=True)
class _TimedRenderer:
    renderer: PageRenderer
    timing: Timing

    async def render(
        self, mime_type: str, original: bytes, page_count: int, dpi: int = DEFAULT_PAGE_DPI
    ) -> list[RenderedPage]:
        started = time.perf_counter()
        pages = await self.renderer.render(mime_type, original, page_count, dpi)
        self.timing.rendering = _since(started)
        return pages


@dataclass(slots=True)
class _TimedOcr:
    """Also counts the pages, to tell a document that was read from one that did not even open."""

    ocr: OcrEngine
    timing: Timing
    pages: int = 0

    async def extract(self, page: RenderedPage) -> OcrText:
        started = time.perf_counter()
        text = await self.ocr.extract(page)
        self.timing.engines["tesseract"] += _since(started)
        self.pages += 1
        return text


class DocumentReader:
    """The template is only a draft: it does not have to be published to be measured."""

    def __init__(self, definition: TemplateDefinition, deps: Dependencies, options: WorkerOptions) -> None:
        self.definition = definition
        self._deps = deps
        self._options = options
        self._observability = Observability(InMemoryLogging(), InMemoryMetrics(), InMemoryTracing())

    @classmethod
    async def create(cls, raw_definition: object, options: WorkerOptions) -> "DocumentReader":
        deps = Dependencies()
        now = deps.clock.now()
        template = save_draft_version(
            create_template(template_id=_CHOICE.template_id, name="Medição", now=now), raw_definition, now
        )
        if template.draft is None or not template.draft.has_points:
            raise ValidationError("O template não tem campos nem perguntas")
        await deps.templates.insert(template)
        return cls(template.draft, deps, options)

    async def read(self, name: str, mime_type: str, content: bytes) -> ReadDocument:
        timing = Timing()
        ocr = _TimedOcr(self._options.ocr, timing)
        options = replace(self._options, renderer=_TimedRenderer(self._options.renderer, timing), ocr=ocr)
        reading = replace(
            build_template_reading(self._deps, options, self._observability), on_engine_read=timing.add
        )
        started = time.perf_counter()
        try:
            await _ensure_the_api_would_accept(mime_type, content)
            started = time.perf_counter()
            outcome = await reading.read(_CHOICE, _context(name, mime_type, content), content)
        except Exception as error:  # like the worker: any error fails this document, not the others
            timing.total = _since(started)
            return ReadDocument({}, timing, _describe(error), opened=ocr.pages > 0)
        timing.total = _since(started)
        match = outcome.template_match
        return ReadDocument({point.key: point for point in (match and match.points) or []}, timing)


def _since(started: float) -> float:
    return (time.perf_counter() - started) * 1000


async def _ensure_the_api_would_accept(mime_type: str, content: bytes) -> None:
    pages = await PopplerPdfTools().count_pages(content) if mime_type == PDF_MIME_TYPE else 1
    ensure_acceptable(mime_type=mime_type, file_size_bytes=len(content), page_count=pages)


def _describe(error: Exception) -> str:
    """The message and, when an external program failed, what it said."""
    if not isinstance(error, ApplicationError):
        return error_message(error, type(error).__name__)
    details = error.metadata or {}
    cause = str(details.get("stderr") or details.get("cause") or "").strip()
    return f"{error.message}: {cause.splitlines()[-1]}" if cause else error.message


def _context(name: str, mime_type: str, content: bytes) -> ProcessingContext:
    now = utc_now()
    document_id, job_id, attempt_id = f"document-{name}", f"job-{name}", f"attempt-{name}"
    return ProcessingContext(
        message=JobRequestedMessage(
            document_id=document_id,
            job_id=job_id,
            attempt_id=attempt_id,
            trace_id=f"measurement-{name}",
            requested_mode="STANDARD",
            pipeline_version=DEFAULT_PIPELINE_VERSION,
            published_at=iso(now),
        ),
        job=create_submission_job(
            job_id=job_id,
            document_id=document_id,
            requested_mode="STANDARD",
            queue_name="",
            pipeline_version=DEFAULT_PIPELINE_VERSION,
            output_version=DEFAULT_OUTPUT_VERSION,
            requested_by=AuditActor(actor_id="measurement", role=Role.OWNER),
            force_reprocess=False,
            template=_CHOICE,
            now=now,
        ),
        document=DocumentRecord(
            document_id=document_id,
            hash="",
            original_file_name=name,
            mime_type=mime_type,
            file_size_bytes=len(content),
            page_count=1,
            storage_reference=StorageReference(bucket="", object_key=""),
            retention_until=now,
            created_at=now,
            updated_at=now,
        ),
        attempt=create_pending_attempt(
            attempt_id=attempt_id,
            job_id=job_id,
            attempt_number=1,
            pipeline_version=DEFAULT_PIPELINE_VERSION,
            now=now,
        ),
    )
