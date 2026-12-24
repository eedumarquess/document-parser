"""Development helper that submits a document and polls until there is a result."""

import asyncio
import time
from dataclasses import dataclass

from ..kernel.constants import ErrorCode, JobStatus
from ..kernel.errors import ApplicationError, TimeoutFailureError
from .operations import RequestContext
from .queries import GetJobStatus, GetProcessingResult
from .responses import SubmitAndWaitResponse
from .submission import Submission, SubmitDocument


@dataclass(frozen=True, slots=True)
class WaitSettings:
    poll_interval_ms: int = 250
    timeout_ms: int = 15_000


@dataclass(frozen=True, slots=True)
class SubmitDocumentAndWait:
    submit: SubmitDocument
    get_status: GetJobStatus
    get_result: GetProcessingResult
    settings: WaitSettings

    async def execute(self, submission: Submission, context: RequestContext) -> SubmitAndWaitResponse:
        job_id = (await self.submit.execute(submission, context)).job_id
        interval = self.settings.poll_interval_ms / 1000
        deadline = time.monotonic() + self.settings.timeout_ms / 1000

        while True:
            job = await self.get_status.execute(job_id, context)
            if job.status in (JobStatus.COMPLETED, JobStatus.PARTIAL):
                return SubmitAndWaitResponse(job=job, result=await self.get_result.execute(job_id, context))
            if job.status == JobStatus.FAILED:
                raise ApplicationError(
                    ErrorCode.TRANSIENT_FAILURE,
                    "Processing job failed before a result became available",
                    409,
                    {"jobId": job_id, "status": job.status},
                )
            if time.monotonic() + interval > deadline:
                raise TimeoutFailureError(
                    "Processing did not finish before the dev convenience timeout", {"jobId": job_id}
                )
            await asyncio.sleep(interval)
