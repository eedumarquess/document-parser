"""Loads and checks everything a queue message refers to."""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Literal

from ..kernel.constants import AttemptStatus, JobStatus
from ..kernel.errors import FatalFailureError
from ..kernel.records import JobRequestedMessage, Metadata
from ..kernel.serialization import without_none
from ..processing.models import AttemptRecord, DocumentRecord, JobRecord
from ..processing.ports import AttemptRepository, DocumentRepository, JobRepository


def message_tags(message: JobRequestedMessage, operation: str) -> dict[str, str]:
    """Correlation used by every span, metric and log of the worker."""
    return {
        "jobId": message.job_id,
        "documentId": message.document_id,
        "attemptId": message.attempt_id,
        "operation": operation,
    }


@dataclass(frozen=True, slots=True)
class ProcessingContext:
    message: JobRequestedMessage
    job: JobRecord
    document: DocumentRecord
    attempt: AttemptRecord

    @property
    def trace_id(self) -> str:
        return self.message.trace_id

    @property
    def in_progress(self) -> bool:
        return self.job.status == JobStatus.PROCESSING and self.attempt.status == AttemptStatus.PROCESSING

    def tags(self, operation: str) -> dict[str, str]:
        return message_tags(self.message, operation)

    def with_state(self, job: JobRecord, attempt: AttemptRecord) -> "ProcessingContext":
        return replace(self, job=job, attempt=attempt)


@dataclass(eq=False)
class ContextIntegrityError(FatalFailureError):
    """The message points to records that are missing or do not belong together."""

    message_received: JobRequestedMessage
    issue: Literal["missing_resource", "relationship_mismatch"]
    job: JobRecord | None = None
    attempt: AttemptRecord | None = None
    missing_resources: list[str] | None = None
    mismatches: list[Mapping[str, str]] | None = None

    def __post_init__(self) -> None:
        state = "incomplete" if self.issue == "missing_resource" else "inconsistent"
        super().__init__(f"Worker context is {state}", {**self.identifiers, **self.details})

    @property
    def identifiers(self) -> Metadata:
        received = self.message_received
        return {
            "jobId": received.job_id,
            "attemptId": received.attempt_id,
            "documentId": received.document_id,
        }

    @property
    def details(self) -> Metadata:
        return without_none(
            {
                "contextIssue": self.issue,
                "missingResources": self.missing_resources,
                "mismatches": self.mismatches,
            }
        )


@dataclass(frozen=True, slots=True)
class ContextLoader:
    jobs: JobRepository
    documents: DocumentRepository
    attempts: AttemptRepository

    async def load(self, message: JobRequestedMessage) -> ProcessingContext:
        job, document, attempt = await asyncio.gather(
            self.jobs.find_by_id(message.job_id),
            self.documents.find_by_id(message.document_id),
            self.attempts.find_by_id(message.attempt_id),
        )
        if job is None or document is None or attempt is None:
            found = {"job": job, "document": document, "attempt": attempt}
            raise ContextIntegrityError(
                message,
                "missing_resource",
                job,
                attempt,
                missing_resources=[name for name, record in found.items() if record is None],
            )

        expectations = (
            ("attempt.jobId === job.jobId", job.job_id, attempt.job_id),
            ("job.documentId === document.documentId", document.document_id, job.document_id),
        )
        mismatches = [
            {"rule": rule, "expected": expected, "actual": actual}
            for rule, expected, actual in expectations
            if expected != actual
        ]
        if mismatches:
            raise ContextIntegrityError(
                message, "relationship_mismatch", job, attempt, mismatches=[*mismatches]
            )
        return ProcessingContext(message, job, document, attempt)
