"""List of jobs, job status and result. Every read is audited."""

from collections.abc import Sequence
from dataclasses import dataclass

from ..kernel.audit import AuditRecorder
from ..kernel.constants import JobStatus
from ..kernel.errors import NotFoundError, ValidationError
from ..processing.models import JobRecord
from ..processing.ports import (
    AttemptRepository,
    Clock,
    DeadLetterRepository,
    DocumentRepository,
    JobRepository,
    ResultRepository,
)
from .authorization import ensure_can_read
from .operations import Operation, OperationRecorder, RequestContext
from .responses import (
    Attempt,
    DeadLetter,
    JobListItem,
    JobPage,
    JobStatusResponse,
    ResultResponse,
)

_LIST = Operation(
    name="list_jobs",
    component="ListJobs",
    failure_message="Job list query failed",
)
_STATUS = Operation(
    name="get_job_status",
    component="GetJobStatus",
    failure_message="Job status query failed",
)
_RESULT = Operation(
    name="get_processing_result",
    component="GetProcessingResult",
    failure_message="Processing result query failed",
)


async def load_job(jobs: JobRepository, job_id: str) -> JobRecord:
    job = await jobs.find_by_id(job_id)
    if job is None:
        raise NotFoundError("Processing job not found", {"jobId": job_id})
    return job


@dataclass(frozen=True, slots=True)
class ListJobs:
    """Newest first. The cursor is the last job of the page, so new jobs never move the next one."""

    clock: Clock
    jobs: JobRepository
    documents: DocumentRepository
    audit: AuditRecorder
    operations: OperationRecorder

    async def execute(
        self, context: RequestContext, *, statuses: Sequence[JobStatus], cursor: str | None, limit: int
    ) -> JobPage:
        details = {"status": [status.value for status in statuses], "limit": limit}
        async with self.operations.track(_LIST, context, details):
            ensure_can_read(context.actor)
            after = None if cursor is None else await self.jobs.find_by_id(cursor)
            if cursor is not None and after is None:
                raise ValidationError("Invalid job list cursor", {"field": "cursor", "receivedValue": cursor})

            # One more than asked, only to know if there is a next page.
            found = await self.jobs.list_page(statuses=statuses, after=after, limit=limit + 1)
            jobs = found[:limit]
            documents = await self.documents.list_by_ids({job.document_id for job in jobs})
            names = {document.document_id: document.original_file_name for document in documents}

            # The names of the files may identify patients: the audit has only the ids.
            await self.audit.record(
                "JOBS_LISTED",
                trace_id=context.trace_id,
                actor=context.actor,
                metadata={"status": details["status"], "jobIds": [job.job_id for job in jobs]},
                created_at=self.clock.now(),
            )
            await self.operations.succeeded(
                _LIST,
                context,
                message="Jobs listed",
                details={**details, "count": len(jobs)},
            )
            return JobPage(
                jobs=[JobListItem.of(job).evolve(file_name=names.get(job.document_id)) for job in jobs],
                next_cursor=jobs[-1].job_id if len(found) > limit else None,
            )


@dataclass(frozen=True, slots=True)
class GetJobStatus:
    clock: Clock
    jobs: JobRepository
    attempts: AttemptRepository
    dead_letters: DeadLetterRepository
    audit: AuditRecorder
    operations: OperationRecorder

    async def execute(self, job_id: str, context: RequestContext) -> JobStatusResponse:
        async with self.operations.track(_STATUS, context, {"jobId": job_id}):
            ensure_can_read(context.actor)
            job = await load_job(self.jobs, job_id)
            await self.audit.record(
                "JOB_STATUS_QUERIED",
                aggregate_type="PROCESSING_JOB",
                aggregate_id=job_id,
                trace_id=context.trace_id,
                actor=context.actor,
                metadata={
                    "jobId": job_id,
                    "documentId": job.document_id,
                    "status": job.status,
                    "operation": _STATUS.name,
                },
                created_at=self.clock.now(),
            )
            await self.operations.succeeded(
                _STATUS,
                context,
                message="Job status queried",
                job_id=job_id,
                document_id=job.document_id,
                details={"status": job.status},
            )
            attempts = await self.attempts.list_by_job_id(job_id)
            dead_letters = await self.dead_letters.list_by_job_id(job_id)
            return JobStatusResponse.model_validate(
                job.to_document()
                | {
                    "attempts": [Attempt.of(attempt) for attempt in attempts],
                    "deadLetters": [DeadLetter.of(record) for record in dead_letters],
                }
            )


@dataclass(frozen=True, slots=True)
class GetProcessingResult:
    clock: Clock
    jobs: JobRepository
    results: ResultRepository
    audit: AuditRecorder
    operations: OperationRecorder

    async def execute(self, job_id: str, context: RequestContext) -> ResultResponse:
        async with self.operations.track(_RESULT, context, {"jobId": job_id}):
            ensure_can_read(context.actor)
            job = await load_job(self.jobs, job_id)
            result = await self.results.find_by_job_id(job_id)
            if result is None:
                raise NotFoundError("Processing result not available yet", {"jobId": job_id})

            content = {"payload": result.payload, "warnings": result.warnings}
            await self.audit.record(
                "RESULT_QUERIED",
                aggregate_type="PROCESSING_JOB",
                aggregate_id=job_id,
                trace_id=context.trace_id,
                actor=context.actor,
                metadata={"jobId": job_id, "documentId": job.document_id, "operation": _RESULT.name},
                sensitive_payload=content,
                created_at=self.clock.now(),
            )
            await self.operations.succeeded(
                _RESULT,
                context,
                message="Processing result queried",
                job_id=job_id,
                document_id=job.document_id,
                details={"status": result.status, **content},
            )
            return ResultResponse.of(result)
