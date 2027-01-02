"""Submission, status, result, reprocessing and dead letter replay."""

from typing import Annotated

from fastapi import APIRouter, Body, Depends, File, Form, Query, UploadFile
from starlette.responses import Response

from ...kernel.constants import DEFAULT_REQUESTED_MODE, JobStatus
from ...kernel.errors import ValidationError
from ...kernel.serialization import Record
from ..bootstrap import Api
from ..responses import POINT_CROP_PATH, JobPage, JobResponse, ResultResponse, SubmitAndWaitResponse
from ..submission import Submission, UploadedFile
from ..submit_and_wait import SubmitDocumentAndWait
from .rendering import JsonResponse
from .request_context import Context

_DEFAULT_PAGE_SIZE = 20
_MAX_PAGE_SIZE = 100


class ReasonRequest(Record):
    reason: str = ""


ReasonBody = Annotated[ReasonRequest, Body(default_factory=ReasonRequest)]


async def _read_submission(
    _: Context,  # a wrong header is reported before a missing file
    file: Annotated[UploadFile | None, File(description="PDF, JPEG or PNG. Required.")] = None,
    requested_mode: Annotated[str, Form(alias="requestedMode")] = DEFAULT_REQUESTED_MODE,
    force_reprocess: Annotated[
        str, Form(alias="forceReprocess", description='"true" ignores compatible results.')
    ] = "false",
    template_id: Annotated[
        str | None,
        Form(
            alias="templateId",
            description="Reads the document with the published version of this template.",
        ),
    ] = None,
) -> Submission:
    if file is None:
        raise ValidationError("file is required")
    return Submission(
        file=UploadedFile(
            original_name=file.filename or "",
            mime_type=file.content_type or "application/octet-stream",
            content=await file.read(),
        ),
        requested_mode=requested_mode,
        force_reprocess=force_reprocess == "true",
        template_id=template_id or None,
    )


SubmissionForm = Annotated[Submission, Depends(_read_submission)]


def _job_response(job: JobResponse) -> JsonResponse:
    """202 while the job waits for processing, 201 when a compatible result was reused."""
    return JsonResponse(job, 202 if job.status == JobStatus.PUBLISH_PENDING else 201)


def jobs_router(api: Api) -> APIRouter:
    router = APIRouter()

    @router.post(
        "/v1/parsing/jobs",
        tags=["Jobs"],
        summary="Submit a document for asynchronous processing",
        status_code=202,
        response_model=JobResponse,
        responses={201: {"model": JobResponse, "description": "A compatible result was reused"}},
    )
    async def submit(context: Context, submission: SubmissionForm) -> JsonResponse:
        return _job_response(await api.submit.execute(submission, context))

    @router.get(
        "/v1/parsing/jobs",
        tags=["Jobs"],
        summary="List jobs, newest first",
        response_model=JobPage,
    )
    async def list_jobs(
        context: Context,
        status: Annotated[
            list[JobStatus] | None, Query(description="Repeat it to accept more than one.")
        ] = None,
        cursor: Annotated[str | None, Query(description="`nextCursor` of the previous page.")] = None,
        limit: Annotated[int, Query(ge=1, le=_MAX_PAGE_SIZE)] = _DEFAULT_PAGE_SIZE,
    ) -> JsonResponse:
        page = await api.list_jobs.execute(context, statuses=status or [], cursor=cursor, limit=limit)
        return JsonResponse(page)

    @router.get(
        "/v1/parsing/jobs/{jobId}",
        tags=["Jobs"],
        summary="Get processing job status",
        response_model=JobResponse,
    )
    async def get_status(jobId: str, context: Context) -> JsonResponse:
        return JsonResponse(await api.get_status.execute(jobId, context))

    @router.get(
        "/v1/parsing/jobs/{jobId}/result",
        tags=["Results"],
        summary="Get the final processing result for a job",
        response_model=ResultResponse,
    )
    async def get_result(jobId: str, context: Context) -> JsonResponse:
        return JsonResponse(await api.get_result.execute(jobId, context))

    @router.get(
        POINT_CROP_PATH,
        tags=["Results"],
        summary="Open the image of a point that has to be checked",
        description="The link is in `cropUrl`, in the points of the result. The image is kept for 30 days.",
        response_class=Response,
        responses={200: {"content": {"image/png": {}}, "description": "PNG with the piece of the page"}},
    )
    async def get_point_crop(jobId: str, pointKey: str, context: Context) -> Response:
        image = await api.get_point_crop.execute(jobId, pointKey, context)
        # The browser must not keep a copy: it would outlive the retention and skip the audit.
        return Response(image.content, media_type=image.mime_type, headers={"cache-control": "no-store"})

    @router.post(
        "/v1/parsing/jobs/{jobId}/reprocess",
        tags=["Jobs"],
        summary="Create a new processing job for an existing document",
        status_code=202,
        response_model=JobResponse,
    )
    async def reprocess(jobId: str, context: Context, body: ReasonBody) -> JsonResponse:
        return _job_response(await api.reprocess.execute(jobId, body.reason, context))

    @router.post(
        "/v1/parsing/dead-letters/{dlqEventId}/replay",
        tags=["Dead Letters"],
        summary="Replay a dead-letter event into a new processing job",
        status_code=202,
        response_model=JobResponse,
    )
    async def replay(dlqEventId: str, context: Context, body: ReasonBody) -> JsonResponse:
        return _job_response(await api.replay.execute(dlqEventId, body.reason, context))

    return router


def dev_convenience_router(submit_and_wait: SubmitDocumentAndWait) -> APIRouter:
    router = APIRouter()

    @router.post(
        "/v1/dev/parsing/jobs/submit-and-wait",
        tags=["Jobs"],
        summary="Dev-only helper that submits a file and waits for a terminal result",
        response_model=SubmitAndWaitResponse,
    )
    async def submit_document_and_wait(context: Context, submission: SubmissionForm) -> JsonResponse:
        return JsonResponse(await submit_and_wait.execute(submission, context))

    return router
