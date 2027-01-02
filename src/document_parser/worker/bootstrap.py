"""Puts the worker together: from the environment, or from explicit dependencies in the tests."""

import os
from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import Protocol, cast

import httpx

from ..infrastructure.dependencies import Dependencies, dependencies_from_env
from ..infrastructure.native_tools import SparseTextOcr, TesseractPointOcr
from ..infrastructure.rabbitmq import RabbitMqJobListener
from ..infrastructure.runtime import RuntimeResources, required_env, resolve_runtime_mode
from ..kernel.audit import AuditRecorder
from ..kernel.constants import Role
from ..kernel.observability import Observability, fan_out
from ..kernel.records import AuditActor, OutboxRecord
from ..processing.original_retention import OriginalCleanup
from ..processing.outbox import DispatcherIdentity, OutboxDispatcher
from ..templates.use_cases import ChosenTemplates, DocumentClassifier
from .attempt import AttemptExecutor, AttemptStarter, SuccessPersister
from .context import ContextLoader
from .extraction.model import LlmExtraction, OcrEngine, PageRenderer
from .extraction.page_reader import PageReader
from .extraction.pages import DocumentOcrEngine, DocumentPageRenderer
from .extraction.pipeline import ExtractionPipeline, OcrLlmPipeline
from .failure_recovery import WORKER_OWNER_SERVICE, FailureRecovery
from .llm.local import LocalHeuristicLlm
from .llm.remote import ExecutionLimits, RemoteLlm, provider_from_env
from .process_job import ProcessJobMessage
from .reading.crops import PointCrops
from .reading.ink import InkEngine
from .reading.template_reading import AlignmentRetryOcr, TemplateReading
from .reading.tesseract import PointOcr, TesseractEngine
from .template_stage import TemplateClassificationMode, TemplateClassificationStage

_WORKER_ACTOR = AuditActor(actor_id=WORKER_OWNER_SERVICE, role=Role.OWNER)


@dataclass(slots=True, kw_only=True)
class WorkerOptions:
    renderer: PageRenderer = field(default_factory=DocumentPageRenderer)
    ocr: OcrEngine = field(default_factory=DocumentOcrEngine)
    llm: LlmExtraction = field(default_factory=LocalHeuristicLlm)
    template_mode: TemplateClassificationMode = "disabled"
    extraction: ExtractionPipeline | None = None
    """Replaces the reading of jobs without a chosen template."""
    alignment_retry_ocr: AlignmentRetryOcr | None = field(default_factory=SparseTextOcr)
    """Second OCR pass for a page that does not align with the first one. None turns it off."""
    point_ocr: PointOcr = field(default_factory=TesseractPointOcr)
    """Reads the fields that have a position in the template."""


class QueueListener(Protocol):
    async def start(self) -> None: ...

    async def close(self) -> None: ...


@dataclass(slots=True)
class Worker:
    process_job: ProcessJobMessage
    dispatcher: OutboxDispatcher
    original_cleanup: OriginalCleanup
    resources: RuntimeResources = field(default_factory=RuntimeResources)
    listener: QueueListener | None = None

    async def start(self) -> None:
        self.dispatcher.start()
        self.original_cleanup.start()
        if self.listener is not None:
            await self.listener.start()

    async def stop(self) -> None:
        """First the queue, then the pending publications, then the connections."""
        if self.listener is not None:
            await self.listener.close()
        await self.dispatcher.stop()
        await self.original_cleanup.stop()
        await self.resources.close_all()


def _page_reader(options: WorkerOptions, observability: Observability) -> PageReader:
    return PageReader(options.renderer, options.ocr, observability)


def build_template_reading(
    deps: Dependencies, options: WorkerOptions, observability: Observability
) -> TemplateReading:
    """Also used by the measurement, which has to read exactly like the worker, but keeps no image."""
    return TemplateReading(
        _page_reader(options, observability),
        ChosenTemplates(deps.templates, deps.clock),
        {"ink": InkEngine(), "tesseract": TesseractEngine(options.point_ocr)},
        observability,
        retry_ocr=options.alignment_retry_ocr,
    )


def build_worker(deps: Dependencies, options: WorkerOptions | None = None) -> Worker:
    options = options or WorkerOptions()
    observability = fan_out(deps.service_name, deps.observability, deps.telemetry)
    audit = AuditRecorder(deps.audit, deps.ids, default_actor=_WORKER_ACTOR)
    pages = _page_reader(options, observability)
    extraction = options.extraction or OcrLlmPipeline(pages, options.llm, observability)
    classification = TemplateClassificationStage(
        DocumentClassifier(deps.templates, deps.clock), options.template_mode, observability.metrics
    )
    template_reading = replace(
        build_template_reading(deps, options, observability),
        crops=PointCrops(deps.storage, deps.clock, observability),
    )

    async def postpone_publication(record: OutboxRecord, message: str) -> None:
        """The record stays PENDING and is published again later, at most 30 s apart."""
        now = deps.clock.now()
        delay_ms = min(1000 * 2 ** max(0, record.publish_attempts - 1), 30_000)
        await deps.outbox.save(
            record.evolve(
                available_at=now + timedelta(milliseconds=delay_ms),
                lease_owner=None,
                lease_expires_at=None,
                last_error=message,
                updated_at=now,
            )
        )

    return Worker(
        process_job=ProcessJobMessage(
            clock=deps.clock,
            observability=observability,
            loader=ContextLoader(jobs=deps.jobs, documents=deps.documents, attempts=deps.attempts),
            starter=AttemptStarter(jobs=deps.jobs, attempts=deps.attempts, unit_of_work=deps.unit_of_work),
            executor=AttemptExecutor(
                storage=deps.storage,
                extraction=extraction,
                classification=classification,
                template_reading=template_reading,
            ),
            persister=SuccessPersister(
                ids=deps.ids,
                jobs=deps.jobs,
                attempts=deps.attempts,
                results=deps.results,
                artifacts=deps.artifacts,
                unit_of_work=deps.unit_of_work,
                audit=audit,
            ),
            recovery=FailureRecovery(
                ids=deps.ids,
                jobs=deps.jobs,
                attempts=deps.attempts,
                dead_letters=deps.dead_letters,
                outbox=deps.outbox,
                unit_of_work=deps.unit_of_work,
                audit=audit,
            ),
        ),
        original_cleanup=OriginalCleanup(
            interval_ms=deps.cleanup_interval_ms,
            clock=deps.clock,
            ids=deps.ids,
            storage=deps.storage,
            documents=deps.documents,
            jobs=deps.jobs,
            unit_of_work=deps.unit_of_work,
            audit=audit,
            logging=observability.logging,
        ),
        dispatcher=OutboxDispatcher(
            identity=DispatcherIdentity(WORKER_OWNER_SERVICE, "worker", "Worker"),
            settings=deps.dispatcher,
            clock=deps.clock,
            jobs=deps.jobs,
            attempts=deps.attempts,
            dead_letters=deps.dead_letters,
            outbox=deps.outbox,
            publisher=deps.publisher,
            unit_of_work=deps.unit_of_work,
            audit=audit,
            observability=observability,
            on_publish_failed=postpone_publication,
        ),
    )


def worker_from_env() -> Worker:
    """In `memory` mode nothing is shared with the API, so the worker runs but stays idle."""
    mode = resolve_runtime_mode("WORKER_RUNTIME_MODE", "worker")
    resources = RuntimeResources()
    deps = dependencies_from_env(mode, "document-parser-worker", resources)
    options = WorkerOptions(llm=_llm_from_env(resources), template_mode=template_mode_from_env())
    worker = build_worker(deps, options)
    worker.resources = resources
    if mode == "real":
        worker.listener = RabbitMqJobListener(
            required_env("RABBITMQ_URL"),
            required_env("RABBITMQ_QUEUE_PROCESSING_REQUESTED"),
            worker.process_job.execute,
        )
    return worker


def template_mode_from_env() -> TemplateClassificationMode:
    raw = os.environ.get("TEMPLATE_CLASSIFICATION_MODE", "").strip().lower() or "disabled"
    if raw not in ("disabled", "optional", "required"):
        raise ValueError(
            f'Invalid TEMPLATE_CLASSIFICATION_MODE "{raw}". Expected one of: disabled, optional, required'
        )
    return cast(TemplateClassificationMode, raw)


def _llm_from_env(resources: RuntimeResources) -> LlmExtraction:
    provider = provider_from_env()
    if provider is None:
        return LocalHeuristicLlm()
    client = httpx.AsyncClient(timeout=None)  # RemoteLlm limits the time of each request
    resources.on_close(client.aclose)
    return RemoteLlm(provider, client, ExecutionLimits.from_env())
