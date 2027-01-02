"""Document submission: validation, deduplication and the transaction that accepts the job."""

import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from ..kernel.audit import AuditRecorder, IdGenerator
from ..kernel.constants import (
    DEFAULT_OUTPUT_VERSION,
    DEFAULT_PIPELINE_VERSION,
    DEFAULT_PROCESSING_QUEUE_NAME,
    MAX_FILE_SIZE_BYTES,
    MAX_PAGES,
)
from ..kernel.errors import ConflictError, ValidationError
from ..kernel.records import TemplateChoice
from ..kernel.retention import original_retention_until, result_retention_until
from ..processing.compatibility_key import build_compatibility_key
from ..processing.lifecycle import (
    create_deduplicated_job,
    create_pending_attempt,
    create_submission_job,
    mark_job_publish_pending,
    mark_job_stored,
    mark_job_validated,
)
from ..processing.models import DocumentRecord, JobRecord, ResultRecord
from ..processing.original_retention import record_original_deleted
from ..processing.ports import (
    BinaryStorage,
    Clock,
    DocumentRepository,
    JobRepository,
    ResultRepository,
    UnitOfWork,
)
from ..templates.use_cases import ChosenTemplates
from .authorization import ensure_can_submit
from .operations import Operation, OperationRecorder, RequestContext
from .publication import PublicationQueue, template_metadata
from .responses import JobResponse

_PDF = "application/pdf"
_SUPPORTED_MIME_TYPES = (_PDF, "image/jpeg", "image/png")

_OPERATION = Operation(
    name="submit_document",
    metric="orchestrator.submit_document",
    component="SubmitDocument",
    failure_message="Document submission failed",
)

_ATTEMPTS = 5
"""How many times a submission starts over when the document changes under it."""


class _DocumentChangedError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class _KeptOriginal:
    """The document as it will be saved, and as it was before this submission."""

    document: DocumentRecord
    previous: DocumentRecord | None

    @property
    def stored_now(self) -> bool:
        """This submission wrote the file, so a failure has to delete it."""
        return self.previous is None or self.previous.original_deleted_at is not None


type PdfPageCounter = Callable[[bytes], Awaitable[int]]


@dataclass(frozen=True, slots=True)
class UploadedFile:
    original_name: str
    mime_type: str
    content: bytes


@dataclass(frozen=True, slots=True)
class Submission:
    file: UploadedFile
    requested_mode: str
    force_reprocess: bool
    template_id: str | None = None


def ensure_acceptable(*, mime_type: str, file_size_bytes: int, page_count: int) -> None:
    if mime_type not in _SUPPORTED_MIME_TYPES:
        raise ValidationError("Unsupported MIME type", {"mimeType": mime_type})
    if file_size_bytes > MAX_FILE_SIZE_BYTES:
        raise ValidationError("File exceeds 50 MB limit", {"fileSizeBytes": file_size_bytes})
    if page_count > MAX_PAGES:
        raise ValidationError("Document exceeds 10 page limit", {"pageCount": page_count})


@dataclass(frozen=True, slots=True)
class SubmitDocument:
    clock: Clock
    ids: IdGenerator
    count_pdf_pages: PdfPageCounter
    storage: BinaryStorage
    documents: DocumentRepository
    jobs: JobRepository
    results: ResultRepository
    templates: ChosenTemplates
    queue: PublicationQueue
    unit_of_work: UnitOfWork
    audit: AuditRecorder
    operations: OperationRecorder

    async def execute(self, submission: Submission, context: RequestContext) -> JobResponse:
        details = {
            "requestedMode": submission.requested_mode,
            "forceReprocess": submission.force_reprocess,
        }
        async with self.operations.track(_OPERATION, context, details):
            ensure_can_submit(context.actor)
            file = submission.file
            if not file.content:
                raise ValidationError("Uploaded file cannot be empty")
            template_id = submission.template_id
            template = None if template_id is None else await self.templates.choose(template_id)
            page_count = max(1, await self.count_pdf_pages(file.content)) if file.mime_type == _PDF else 1
            ensure_acceptable(
                mime_type=file.mime_type, file_size_bytes=len(file.content), page_count=page_count
            )

            now = self.clock.now()
            document_hash = f"sha256:{hashlib.sha256(file.content).hexdigest()}"
            for _ in range(_ATTEMPTS):
                existing = await self.documents.find_by_hash(document_hash)
                compatible = await self._find_compatible_result(submission, document_hash, template)
                try:
                    if compatible is not None:
                        return await self._reuse(
                            submission.file, compatible, existing, template, context, now
                        )
                    return await self._accept(
                        submission, template, existing, document_hash, page_count, context, now
                    )
                except _DocumentChangedError:
                    continue
            raise ConflictError("Document changed during the request, try again")

    async def _find_compatible_result(
        self, submission: Submission, document_hash: str, template: TemplateChoice | None
    ) -> ResultRecord | None:
        if submission.force_reprocess:
            return None
        return await self.results.find_by_compatibility_key(
            build_compatibility_key(
                hash=document_hash,
                requested_mode=submission.requested_mode,
                pipeline_version=DEFAULT_PIPELINE_VERSION,
                output_version=DEFAULT_OUTPUT_VERSION,
                template=template,
            )
        )

    async def _reuse(
        self,
        file: UploadedFile,
        compatible: ResultRecord,
        existing: DocumentRecord | None,
        template: TemplateChoice | None,
        context: RequestContext,
        now: datetime,
    ) -> JobResponse:
        """The new job is born finished, with its own copy of the result."""
        kept = None
        if existing is not None:
            kept = await self._keep_original(file, existing, existing.hash, existing.page_count, now)
        document_id = compatible.document_id if existing is None else existing.document_id
        job = create_deduplicated_job(
            job_id=self.ids.next("job"),
            document_id=document_id,
            requested_mode=compatible.requested_mode,
            queue_name=DEFAULT_PROCESSING_QUEUE_NAME,
            pipeline_version=compatible.pipeline_version,
            output_version=compatible.output_version,
            requested_by=context.actor,
            template=template,
            compatible_result=compatible,
            now=now,
        )

        async def save() -> None:
            if kept is not None:
                await self._save_document(kept, context, now)
            await self.jobs.save(job)
            await self.results.save(
                compatible.evolve(
                    result_id=self.ids.next("result"),
                    job_id=job.job_id,
                    document_id=document_id,
                    source_job_id=job.source_job_id,
                    created_at=now,
                    updated_at=now,
                    retention_until=result_retention_until(now),
                )
            )
            await self.audit.record(
                "COMPATIBLE_RESULT_REUSED",
                aggregate_type="PROCESSING_JOB",
                aggregate_id=job.job_id,
                trace_id=context.trace_id,
                actor=context.actor,
                metadata={
                    "documentId": document_id,
                    "jobId": job.job_id,
                    "sourceJobId": job.source_job_id,
                    "sourceResultId": compatible.result_id,
                    **template_metadata(job),
                },
                created_at=now,
            )

        await self._commit(save, kept)
        await self.operations.succeeded(
            _OPERATION,
            context,
            outcome="reused_result",
            message="Document submission reused a compatible result",
            job_id=job.job_id,
            document_id=document_id,
            details={"reusedResult": True},
        )
        return JobResponse.of(job)

    async def _accept(
        self,
        submission: Submission,
        template: TemplateChoice | None,
        existing: DocumentRecord | None,
        document_hash: str,
        page_count: int,
        context: RequestContext,
        now: datetime,
    ) -> JobResponse:
        kept = await self._keep_original(submission.file, existing, document_hash, page_count, now)
        document = kept.document
        job = self._new_job(submission, template, document.document_id, context, now)
        attempt = create_pending_attempt(
            attempt_id=self.ids.next("attempt"),
            job_id=job.job_id,
            attempt_number=1,
            pipeline_version=job.pipeline_version,
            now=now,
        )

        async def save() -> None:
            await self._save_document(kept, context, now)
            await self.queue.enqueue(
                "submission",
                job,
                attempt,
                context,
                audit_metadata={
                    "documentId": document.document_id,
                    "requestedMode": submission.requested_mode,
                },
            )
            await self.audit.record(
                "DOCUMENT_ACCEPTED",
                aggregate_type="PROCESSING_JOB",
                aggregate_id=job.job_id,
                trace_id=context.trace_id,
                actor=context.actor,
                metadata={
                    "documentId": document.document_id,
                    "jobId": job.job_id,
                    "requestedMode": submission.requested_mode,
                    "forceReprocess": submission.force_reprocess,
                    **template_metadata(job),
                },
                created_at=now,
            )

        await self._commit(save, kept)
        await self.queue.count_enqueued("submission", context)
        await self.operations.succeeded(
            _OPERATION,
            context,
            outcome="accepted",
            message="Document submission accepted for asynchronous queue publication",
            job_id=job.job_id,
            document_id=job.document_id,
            details={"requestedMode": job.requested_mode, "status": job.status},
        )
        return JobResponse.of(job)

    async def _keep_original(
        self,
        file: UploadedFile,
        existing: DocumentRecord | None,
        document_hash: str,
        page_count: int,
        now: datetime,
    ) -> _KeptOriginal:
        """Stores the file unless it is still there. Either way the deadline starts over."""
        if existing is not None and existing.original_deleted_at is None:
            renewed = existing.evolve(
                retention_until=original_retention_until(now),
                revision=existing.revision + 1,
                updated_at=now,
            )
            return _KeptOriginal(renewed, existing)

        # A deletion that did not finish: after this the record forgets the old file.
        if existing is not None and existing.storage_reference is not None:
            await self.storage.delete(existing.storage_reference)
        document_id = self.ids.next("doc") if existing is None else existing.document_id
        reference = await self.storage.store_original(
            document_id=document_id, mime_type=file.mime_type, content=file.content
        )
        document = DocumentRecord(
            document_id=document_id,
            hash=document_hash,
            original_file_name=file.original_name,
            mime_type=file.mime_type,
            file_size_bytes=len(file.content),
            page_count=page_count,
            storage_reference=reference,
            retention_until=original_retention_until(now),
            revision=0 if existing is None else existing.revision + 1,
            created_at=now if existing is None else existing.created_at,
            updated_at=now,
        )
        return _KeptOriginal(document, existing)

    async def _save_document(self, kept: _KeptOriginal, context: RequestContext, now: datetime) -> None:
        """First write of the transaction: nothing else is saved if the document changed."""
        document, previous = kept.document, kept.previous
        if previous is None:
            await self.documents.save(document)
        elif not await self.documents.replace_if_revision(document, previous.revision):
            raise _DocumentChangedError
        if not kept.stored_now:
            return
        if previous is not None and previous.storage_reference is not None:
            await record_original_deleted(
                self.audit, previous, trace_id=context.trace_id, clock=self.clock, actor=context.actor
            )
        await self.audit.record(
            "DOCUMENT_STORED",
            aggregate_type="DOCUMENT",
            aggregate_id=document.document_id,
            trace_id=context.trace_id,
            actor=context.actor,
            metadata={"documentId": document.document_id, "hash": document.hash},
            created_at=now,
        )

    async def _commit(self, save: Callable[[], Awaitable[None]], kept: _KeptOriginal | None) -> None:
        try:
            await self.unit_of_work.run_in_transaction(save)
        except Exception:
            if kept is not None and kept.stored_now and kept.document.storage_reference is not None:
                await self.storage.delete(kept.document.storage_reference)
            raise

    def _new_job(
        self,
        submission: Submission,
        template: TemplateChoice | None,
        document_id: str,
        context: RequestContext,
        now: datetime,
    ) -> JobRecord:
        received = create_submission_job(
            job_id=self.ids.next("job"),
            document_id=document_id,
            requested_mode=submission.requested_mode,
            queue_name=DEFAULT_PROCESSING_QUEUE_NAME,
            pipeline_version=DEFAULT_PIPELINE_VERSION,
            output_version=DEFAULT_OUTPUT_VERSION,
            requested_by=context.actor,
            force_reprocess=submission.force_reprocess,
            template=template,
            now=now,
        )
        return mark_job_publish_pending(mark_job_stored(mark_job_validated(received, now), now), now)
