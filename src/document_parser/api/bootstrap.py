"""Puts the API together: from the environment, or from explicit dependencies in the tests."""

import os
from dataclasses import dataclass, field

from ..infrastructure.dependencies import Dependencies, dependencies_from_env
from ..infrastructure.native_tools import PopplerPdfTools
from ..infrastructure.runtime import RuntimeMode, RuntimeResources, int_env, resolve_runtime_mode
from ..kernel.audit import AuditRecorder
from ..kernel.observability import fan_out
from ..processing.outbox import DispatcherIdentity, OutboxDispatcher
from ..templates.use_cases import ChosenTemplates, DocumentClassifier, TemplateAdministration
from .operational_context import GetOperationalContext
from .operations import OperationRecorder, UnexpectedErrorLog
from .point_crops import GetPointCrop
from .publication import ORCHESTRATOR_OWNER_SERVICE, PublicationFailure, PublicationQueue
from .queries import GetJobStatus, GetProcessingResult, ListJobs
from .reprocessing import DerivedJobs, ReplayDeadLetter, ReprocessDocument
from .submission import PdfPageCounter, SubmitDocument
from .submit_and_wait import SubmitDocumentAndWait, WaitSettings
from .template_administration import ClassifyText, TemplateAuditTrail


@dataclass(slots=True, kw_only=True)
class ApiOptions:
    runtime_mode: RuntimeMode = "memory"
    count_pdf_pages: PdfPageCounter = field(default_factory=lambda: PopplerPdfTools().count_pages)
    submit_and_wait: WaitSettings | None = None
    """Enables the development endpoint."""


@dataclass(slots=True, kw_only=True)
class Api:
    runtime_mode: RuntimeMode
    submit: SubmitDocument
    submit_and_wait: SubmitDocumentAndWait | None
    list_jobs: ListJobs
    get_status: GetJobStatus
    get_result: GetProcessingResult
    get_point_crop: GetPointCrop
    get_context: GetOperationalContext
    reprocess: ReprocessDocument
    replay: ReplayDeadLetter
    templates: TemplateAdministration
    classify_text: ClassifyText
    dispatcher: OutboxDispatcher
    unexpected_errors: UnexpectedErrorLog
    resources: RuntimeResources = field(default_factory=RuntimeResources)

    async def start(self) -> None:
        self.dispatcher.start()

    async def stop(self) -> None:
        await self.dispatcher.stop()
        await self.resources.close_all()


def build_api(deps: Dependencies, options: ApiOptions | None = None) -> Api:
    options = options or ApiOptions()
    observability = fan_out(deps.service_name, deps.observability, deps.telemetry)
    audit = AuditRecorder(deps.audit, deps.ids)
    operations = OperationRecorder(deps.clock, observability)
    queue = PublicationQueue(deps.ids, deps.jobs, deps.attempts, deps.outbox, observability.metrics)
    chosen_templates = ChosenTemplates(deps.templates, deps.clock)
    derived_jobs = DerivedJobs(deps.ids, deps.documents, chosen_templates, queue, deps.unit_of_work, audit)

    submit = SubmitDocument(
        clock=deps.clock,
        ids=deps.ids,
        count_pdf_pages=options.count_pdf_pages,
        storage=deps.storage,
        documents=deps.documents,
        jobs=deps.jobs,
        results=deps.results,
        templates=chosen_templates,
        queue=queue,
        unit_of_work=deps.unit_of_work,
        audit=audit,
        operations=operations,
    )
    get_status = GetJobStatus(deps.clock, deps.jobs, audit, operations)
    get_result = GetProcessingResult(deps.clock, deps.jobs, deps.results, audit, operations)
    submit_and_wait = None
    if options.submit_and_wait is not None:
        submit_and_wait = SubmitDocumentAndWait(submit, get_status, get_result, options.submit_and_wait)

    return Api(
        runtime_mode=options.runtime_mode,
        submit=submit,
        submit_and_wait=submit_and_wait,
        list_jobs=ListJobs(deps.clock, deps.jobs, deps.documents, audit, operations),
        get_status=get_status,
        get_result=get_result,
        get_point_crop=GetPointCrop(
            clock=deps.clock,
            jobs=deps.jobs,
            results=deps.results,
            artifacts=deps.artifacts,
            storage=deps.storage,
            audit=audit,
            operations=operations,
        ),
        get_context=GetOperationalContext(
            clock=deps.clock,
            jobs=deps.jobs,
            attempts=deps.attempts,
            results=deps.results,
            artifacts=deps.artifacts,
            dead_letters=deps.dead_letters,
            outbox=deps.outbox,
            audit_events=deps.audit,
            telemetry=deps.telemetry,
            audit=audit,
            operations=operations,
        ),
        reprocess=ReprocessDocument(deps.clock, deps.jobs, derived_jobs, operations),
        replay=ReplayDeadLetter(deps.clock, deps.jobs, deps.dead_letters, derived_jobs, operations),
        templates=TemplateAdministration(deps.templates, deps.clock, deps.ids, TemplateAuditTrail(audit)),
        classify_text=ClassifyText(DocumentClassifier(deps.templates, deps.clock)),
        # Not the fan-out: the operational context would show the stack to the API clients.
        unexpected_errors=UnexpectedErrorLog(deps.clock, deps.observability.logging),
        dispatcher=OutboxDispatcher(
            identity=DispatcherIdentity(ORCHESTRATOR_OWNER_SERVICE, "orchestrator", "Orchestrator"),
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
            on_publish_failed=PublicationFailure(
                deps.clock, deps.jobs, deps.attempts, deps.outbox, deps.unit_of_work, audit
            ).handle,
        ),
    )


def api_from_env() -> Api:
    mode = resolve_runtime_mode("ORCHESTRATOR_RUNTIME_MODE", "orchestrator")
    resources = RuntimeResources()
    deps = dependencies_from_env(mode, "document-parser-orchestrator-api", resources)
    api = build_api(deps, ApiOptions(runtime_mode=mode, submit_and_wait=_wait_settings_from_env()))
    api.resources = resources
    return api


def _wait_settings_from_env() -> WaitSettings | None:
    if os.environ.get("ENABLE_DEV_CONVENIENCE_ENDPOINTS", "").strip().lower() != "true":
        return None
    defaults = WaitSettings()
    return WaitSettings(
        poll_interval_ms=int_env("DEV_CONVENIENCE_POLL_INTERVAL_MS", defaults.poll_interval_ms),
        timeout_ms=int_env("DEV_CONVENIENCE_TIMEOUT_MS", defaults.timeout_ms),
    )
