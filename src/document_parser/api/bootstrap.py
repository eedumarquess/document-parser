"""Puts the API together: from the environment, or from explicit dependencies in the tests."""

from dataclasses import dataclass, field

from ..infrastructure.dependencies import Dependencies, dependencies_from_env
from ..infrastructure.native_tools import PopplerPdfTools
from ..infrastructure.runtime import RuntimeMode, RuntimeResources, resolve_runtime_mode
from ..kernel.audit import AuditRecorder
from ..processing.outbox import DispatcherIdentity, OutboxDispatcher
from ..templates.use_cases import ChosenTemplates, TemplateAdministration
from .operations import OperationRecorder, UnexpectedErrorLog
from .point_crops import GetPointCrop
from .publication import ORCHESTRATOR_OWNER_SERVICE, PublicationFailure, PublicationQueue
from .queries import GetJobStatus, GetProcessingResult, ListJobs
from .reprocessing import DerivedJobs, ReplayDeadLetter, ReprocessDocument
from .submission import PdfPageCounter, SubmitDocument
from .template_administration import TemplateAuditTrail


@dataclass(slots=True, kw_only=True)
class ApiOptions:
    runtime_mode: RuntimeMode = "memory"
    count_pdf_pages: PdfPageCounter = field(default_factory=lambda: PopplerPdfTools().count_pages)


@dataclass(slots=True, kw_only=True)
class Api:
    runtime_mode: RuntimeMode
    submit: SubmitDocument
    list_jobs: ListJobs
    get_status: GetJobStatus
    get_result: GetProcessingResult
    get_point_crop: GetPointCrop
    reprocess: ReprocessDocument
    replay: ReplayDeadLetter
    templates: TemplateAdministration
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
    audit = AuditRecorder(deps.audit, deps.ids)
    operations = OperationRecorder(deps.clock, deps.logging)
    queue = PublicationQueue(deps.ids, deps.jobs, deps.attempts, deps.outbox)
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
    get_status = GetJobStatus(deps.clock, deps.jobs, deps.attempts, deps.dead_letters, audit, operations)
    get_result = GetProcessingResult(deps.clock, deps.jobs, deps.results, audit, operations)
    return Api(
        runtime_mode=options.runtime_mode,
        submit=submit,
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
        reprocess=ReprocessDocument(deps.clock, deps.jobs, derived_jobs, operations),
        replay=ReplayDeadLetter(deps.clock, deps.jobs, deps.dead_letters, derived_jobs, operations),
        templates=TemplateAdministration(deps.templates, deps.clock, deps.ids, TemplateAuditTrail(audit)),
        unexpected_errors=UnexpectedErrorLog(deps.clock, deps.logging),
        dispatcher=OutboxDispatcher(
            identity=DispatcherIdentity(ORCHESTRATOR_OWNER_SERVICE, "Orchestrator"),
            settings=deps.dispatcher,
            clock=deps.clock,
            jobs=deps.jobs,
            attempts=deps.attempts,
            dead_letters=deps.dead_letters,
            outbox=deps.outbox,
            publisher=deps.publisher,
            unit_of_work=deps.unit_of_work,
            audit=audit,
            logging=deps.logging,
            on_publish_failed=PublicationFailure(
                deps.clock, deps.jobs, deps.attempts, deps.outbox, deps.unit_of_work, audit
            ).handle,
        ),
    )


def api_from_env() -> Api:
    mode = resolve_runtime_mode("ORCHESTRATOR_RUNTIME_MODE", "orchestrator")
    resources = RuntimeResources()
    deps = dependencies_from_env(mode, resources)
    api = build_api(deps, ApiOptions(runtime_mode=mode))
    api.resources = resources
    return api
