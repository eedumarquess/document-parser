"""Public contract of the API. Built from the records, whose extra fields are left out."""

from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import Field

from ..kernel.records import (
    Metadata,
    PointSummary,
    TemplateChoice,
)
from ..kernel.serialization import Record

POINT_CROP_PATH = "/v1/parsing/jobs/{jobId}/points/{pointKey}/crop"


class Response(Record):
    @classmethod
    def of(cls, record: Record) -> Self:
        return cls.model_validate(record.to_document())


class ErrorResponse(Response):
    error_code: str
    message: str
    metadata: Metadata | None = None


class HealthResponse(Response):
    status: Literal["ok"] = "ok"
    service: str
    runtime_mode: Literal["memory", "real"]
    timestamp: datetime


type ChosenTemplate = Annotated[
    TemplateChoice | None, Field(description="Present only when the submission chose a template.")
]


class JobResponse(Response):
    job_id: str
    document_id: str
    status: str
    requested_mode: str
    pipeline_version: str
    output_version: str
    reused_result: bool
    template: ChosenTemplate = None
    created_at: datetime


class JobListItem(JobResponse):
    file_name: Annotated[
        str | None,
        Field(description="Name in the first submission of this file: the same content is stored once."),
    ] = None


class JobPage(Response):
    jobs: list[JobListItem]
    next_cursor: Annotated[
        str | None, Field(description="Send it as `cursor` to get the next page. Absent in the last one.")
    ] = None


class ResultBase(Response):
    job_id: str
    document_id: str
    status: str
    requested_mode: str
    pipeline_version: str
    output_version: str
    confidence: float
    warnings: list[str]
    payload: str


class Point(Response):
    """What was read in one point of interest: a field or a question of the chosen template."""

    key: str
    label: str
    kind: Literal["FIELD", "QUESTION"]
    required: bool
    status: Literal["CERTAIN", "DOUBTFUL", "UNREAD"]
    blank: bool
    value: str | int | float | list[str] | None = None
    raw_value: str | None = None
    candidates: list[str] | None = None
    confidence: float | None = None
    engine: str | None = None
    warnings: list[str]
    reason: str | None = None
    crop_url: Annotated[
        str | None, Field(description="Image to check a point that is not certain, for 30 days.")
    ] = None


class TemplateMatch(Response):
    status: str
    template_id: str | None = None
    template_name: str | None = None
    template_version: int | None = None
    points: list[Point] | None = None
    summary: PointSummary | None = None
    missing_required: list[str]
    classified_at: str


class ResultResponse(ResultBase):
    @classmethod
    def of(cls, record: Record) -> Self:
        """The link has the id of this job, even when the image is from the job it was reused from."""
        document = record.to_document()
        for point in document.get("templateMatch", {}).get("points", []):
            if "cropArtifactId" in point:
                point["cropUrl"] = POINT_CROP_PATH.format(jobId=document["jobId"], pointKey=point["key"])
        return cls.model_validate(document)

    template_match: Annotated[
        TemplateMatch | None,
        Field(description="Present when the submission chose a template."),
    ] = None


class Attempt(Response):
    attempt_id: str
    attempt_number: int
    status: str
    error_code: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class DeadLetter(Response):
    dlq_event_id: str
    reason_code: str
    replayed_at: datetime | None = None


class JobStatusResponse(JobResponse):
    error_code: str | None = None
    error_message: str | None = None
    attempts: list[Attempt]
    dead_letters: Annotated[
        list[DeadLetter], Field(description="Send `dlqEventId` to the replay route to try again.")
    ]
