"""Deletes the original documents after their deadline. The record and the results stay."""

import asyncio
from contextlib import suppress

from ..kernel.audit import AuditRecorder, IdGenerator
from ..kernel.observability import LoggingPort, LogRecord
from ..kernel.records import AuditActor
from .models import DocumentRecord
from .ports import BinaryStorage, Clock, DocumentRepository, JobRepository, UnitOfWork


async def record_original_deleted(
    audit: AuditRecorder,
    document: DocumentRecord,
    *,
    trace_id: str,
    clock: Clock,
    actor: AuditActor | None = None,
) -> None:
    """Only the id: name, bucket and key never go to the audit."""
    await audit.record(
        "ORIGINAL_DELETED",
        aggregate_type="DOCUMENT",
        aggregate_id=document.document_id,
        trace_id=trace_id,
        actor=actor,
        metadata={"documentId": document.document_id},
        created_at=clock.now(),
    )


class OriginalCleanup:
    """Safe to interrupt and to run in more than one process.

    The record is marked first, and only if nothing changed since it was read: every new job of
    a document changes its revision. Then the file is deleted and the record forgets where it was.
    A run that stops in the middle leaves the mark, and the next one finishes.
    """

    def __init__(
        self,
        *,
        interval_ms: int,
        clock: Clock,
        ids: IdGenerator,
        storage: BinaryStorage,
        documents: DocumentRepository,
        jobs: JobRepository,
        unit_of_work: UnitOfWork,
        audit: AuditRecorder,
        logging: LoggingPort,
    ) -> None:
        self._interval_ms = interval_ms
        self._clock = clock
        self._ids = ids
        self._storage = storage
        self._documents = documents
        self._jobs = jobs
        self._unit_of_work = unit_of_work
        self._audit = audit
        self._logging = logging
        self._stopping = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None:
            self._stopping.clear()
            self._task = asyncio.create_task(self._poll())

    async def stop(self) -> None:
        """Waits for the document in progress before returning."""
        if self._task is not None:
            self._stopping.set()
            await self._task
            self._task = None

    async def run_once(self) -> None:
        trace_id = self._ids.next("retention")
        for document in await self._documents.list_due_for_deletion(self._clock.now()):
            if self._stopping.is_set():
                return
            try:
                await self._delete(document, trace_id)
            except Exception as error:
                await self._log_error(trace_id, error, document.document_id)

    async def _delete(self, document: DocumentRecord, trace_id: str) -> None:
        if document.original_deleted_at is None:
            if await self._jobs.has_unfinished(document.document_id):
                return
            now = self._clock.now()
            marked = document.evolve(
                original_deleted_at=now,
                original_file_name=None,
                revision=document.revision + 1,
                updated_at=now,
            )
            if not await self._documents.replace_if_revision(marked, document.revision):
                return
            document = marked

        if document.storage_reference is None:
            return
        await self._storage.delete(document.storage_reference)
        forgotten = document.evolve(
            storage_reference=None, revision=document.revision + 1, updated_at=self._clock.now()
        )

        async def save() -> None:
            # Another run, or a new submission of the same file, may have got here first.
            if await self._documents.replace_if_revision(forgotten, document.revision):
                await record_original_deleted(self._audit, document, trace_id=trace_id, clock=self._clock)

        await self._unit_of_work.run_in_transaction(save)

    async def _poll(self) -> None:
        while not self._stopping.is_set():
            try:
                await self.run_once()
            except Exception as error:
                # An unavailable database must not stop the cleanup.
                await self._log_error(self._ids.next("retention"), error)
            with suppress(TimeoutError):
                await asyncio.wait_for(self._stopping.wait(), self._interval_ms / 1000)

    async def _log_error(self, trace_id: str, error: Exception, document_id: str | None = None) -> None:
        # Only the type: the message of a storage error carries the bucket and the key.
        data = {"errorType": type(error).__name__}
        if document_id is not None:
            data["documentId"] = document_id
        await self._logging.log(
            LogRecord(
                level="error",
                message="Original document cleanup failed",
                context="OriginalCleanup",
                trace_id=trace_id,
                data=data,
                recorded_at=self._clock.now(),
            )
        )
