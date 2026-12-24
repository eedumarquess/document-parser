"""Job status and result. Every read is audited."""

from dataclasses import dataclass

from ..kernel.audit import AuditRecorder
from ..kernel.errors import NotFoundError
from ..processing.models import JobRecord
from ..processing.ports import Clock, JobRepository, ResultRepository
from .authorization import ensure_can_read
from .operations import Operation, OperationRecorder, RequestContext
from .responses import JobResponse, ResultResponse

_STATUS = Operation(
    name="get_job_status",
    metric="orchestrator.job_status",
    component="GetJobStatus",
    failure_message="Job status query failed",
)
_RESULT = Operation(
    name="get_processing_result",
    metric="orchestrator.processing_result",
    component="GetProcessingResult",
    failure_message="Processing result query failed",
)


async def load_job(jobs: JobRepository, job_id: str) -> JobRecord:
    job = await jobs.find_by_id(job_id)
    if job is None:
        raise NotFoundError("Processing job not found", {"jobId": job_id})
    return job


@dataclass(frozen=True, slots=True)
class GetJobStatus:
    clock: Clock
    jobs: JobRepository
    audit: AuditRecorder
    operations: OperationRecorder

    async def execute(self, job_id: str, context: RequestContext) -> JobResponse:
        async with self.operations.track(_STATUS, context, {"jobId": job_id}, job_id=job_id):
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
                outcome="queried",
                message="Job status queried",
                job_id=job_id,
                document_id=job.document_id,
                details={"status": job.status},
            )
            return JobResponse.of(job)


@dataclass(frozen=True, slots=True)
class GetProcessingResult:
    clock: Clock
    jobs: JobRepository
    results: ResultRepository
    audit: AuditRecorder
    operations: OperationRecorder

    async def execute(self, job_id: str, context: RequestContext) -> ResultResponse:
        async with self.operations.track(_RESULT, context, {"jobId": job_id}, job_id=job_id):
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
                outcome="queried",
                message="Processing result queried",
                job_id=job_id,
                document_id=job.document_id,
                details={"status": result.status, **content},
            )
            return ResultResponse.of(result)
