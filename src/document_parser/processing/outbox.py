"""Transactional outbox: jobs are saved together with the message, which is published afterwards."""

import asyncio
import os
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from uuid import uuid4

from ..kernel.audit import AuditRecorder
from ..kernel.constants import OutboxStatus
from ..kernel.errors import error_message
from ..kernel.observability import LogRecord, Observability
from ..kernel.records import (
    AuditActor,
    JobMessageBase,
    JobRequestedMessage,
    Metadata,
    OutboxDispatchKind,
    OutboxFlowType,
    OutboxRecord,
)
from ..kernel.retention import outbox_retention_until
from ..kernel.serialization import Record, iso
from .lifecycle import finalize_attempt_publication, finalize_job_publication
from .ports import (
    AttemptRepository,
    Clock,
    DeadLetterRepository,
    JobPublisher,
    JobRepository,
    OutboxRepository,
    UnitOfWork,
)


@dataclass(frozen=True, slots=True)
class DispatcherSettings:
    poll_interval_ms: int = 500
    batch_size: int = 20
    lease_ms: int = 30_000


class PublicationFinalization(Record):
    """What to register once the message is published. Stored with the outbox record."""

    actor: AuditActor | None = None
    audit_event_type: str
    audit_aggregate_type: str | None = None
    audit_aggregate_id: str | None = None
    audit_metadata: Metadata | None = None
    replay_dead_letter_id: str | None = None


def build_outbox_record(
    *,
    outbox_id: str,
    owner_service: str,
    flow_type: OutboxFlowType,
    dispatch_kind: OutboxDispatchKind,
    queue_name: str,
    message: JobMessageBase,
    finalization: PublicationFinalization,
    now: datetime,
    retry_attempt: int | None = None,
) -> OutboxRecord:
    return OutboxRecord(
        outbox_id=outbox_id,
        owner_service=owner_service,
        flow_type=flow_type,
        dispatch_kind=dispatch_kind,
        retry_attempt=retry_attempt,
        job_id=message.job_id,
        document_id=message.document_id,
        attempt_id=message.attempt_id,
        queue_name=queue_name,
        message_base=message,
        finalization_metadata=finalization.to_document(),
        status=OutboxStatus.PENDING,
        publish_attempts=0,
        available_at=now,
        created_at=now,
        updated_at=now,
    )


@dataclass(frozen=True, slots=True)
class DispatcherIdentity:
    owner_service: str
    metric_prefix: str
    display_name: str


type PublishFailureHandler = Callable[[OutboxRecord, str], Awaitable[None]]
"""Receives the current PENDING record and the error message."""


class OutboxDispatcher:
    """Polls the outbox, publishes the claimed records and registers the result.

    The API and the worker differ only in what happens when publishing fails.
    """

    def __init__(
        self,
        *,
        identity: DispatcherIdentity,
        settings: DispatcherSettings,
        clock: Clock,
        jobs: JobRepository,
        attempts: AttemptRepository,
        dead_letters: DeadLetterRepository,
        outbox: OutboxRepository,
        publisher: JobPublisher,
        unit_of_work: UnitOfWork,
        audit: AuditRecorder,
        observability: Observability,
        on_publish_failed: PublishFailureHandler,
    ) -> None:
        self._identity = identity
        self._settings = settings
        self._clock = clock
        self._jobs = jobs
        self._attempts = attempts
        self._dead_letters = dead_letters
        self._outbox = outbox
        self._publisher = publisher
        self._unit_of_work = unit_of_work
        self._audit = audit
        self._observability = observability
        self._on_publish_failed = on_publish_failed
        self._lease_owner = f"{identity.metric_prefix}-outbox-dispatcher:{os.getpid()}:{uuid4()}"
        self._dispatching = asyncio.Lock()
        self._stopping = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None:
            self._stopping.clear()
            self._task = asyncio.create_task(self._poll())

    async def stop(self) -> None:
        """Waits for the batch in progress before returning."""
        if self._task is not None:
            self._stopping.set()
            await self._task
            self._task = None

    async def dispatch_available(self) -> None:
        if self._dispatching.locked():
            return
        async with self._dispatching:
            claimed = await self._outbox.claim_available(
                owner_service=self._identity.owner_service,
                now=self._clock.now(),
                limit=self._settings.batch_size,
                lease_ms=self._settings.lease_ms,
                lease_owner=self._lease_owner,
            )
            for record in claimed:
                await self._dispatch(record)

    async def _poll(self) -> None:
        while not self._stopping.is_set():
            try:
                await self.dispatch_available()
            except Exception as error:
                # An unavailable database must not stop the polling.
                await self._log_error(
                    f"{self._identity.display_name} outbox polling failed", "outbox-dispatcher", error, {}
                )
            with suppress(TimeoutError):
                await asyncio.wait_for(self._stopping.wait(), self._settings.poll_interval_ms / 1000)

    async def _dispatch(self, record: OutboxRecord) -> None:
        published_at = self._clock.now()
        metrics = self._observability.metrics
        prefix = f"{self._identity.metric_prefix}.queue_publication_outbox"
        tags = {
            "ownerService": record.owner_service,
            "flowType": record.flow_type,
            "dispatchKind": record.dispatch_kind,
        }
        try:
            await self._publish(record, published_at)
            await self._finalize(record, published_at)
            await metrics.increment(f"{prefix}.published", tags=tags)
        except Exception as error:
            message = error_message(error, "Unexpected outbox dispatch failure")
            current = await self._outbox.find_by_id(record.outbox_id)
            if current is not None and current.status == OutboxStatus.PENDING:
                await self._on_publish_failed(current, message)
            await metrics.increment(f"{prefix}.publish_failed", tags=tags)
            await self._log_error(
                f"{self._identity.display_name} outbox publication failed",
                record.message_base.trace_id,
                error,
                {
                    "outboxId": record.outbox_id,
                    "flowType": record.flow_type,
                    "dispatchKind": record.dispatch_kind,
                },
            )

    async def _publish(self, record: OutboxRecord, published_at: datetime) -> None:
        message = JobRequestedMessage(**dict(record.message_base), published_at=iso(published_at))
        if record.dispatch_kind == "publish_retry":
            await self._publisher.publish_retry(message, record.retry_attempt or 1)
        else:
            await self._publisher.publish_requested(message)

    async def _finalize(self, record: OutboxRecord, published_at: datetime) -> None:
        now = self._clock.now()

        async def save() -> None:
            current = await self._outbox.find_by_id(record.outbox_id)
            if current is None or current.status != OutboxStatus.PENDING:
                return
            job = await self._jobs.find_by_id(record.job_id)
            if job is None:
                raise RuntimeError(f"Missing job {record.job_id} during outbox finalization")
            attempt = await self._attempts.find_by_id(record.attempt_id)
            if attempt is None:
                raise RuntimeError(f"Missing attempt {record.attempt_id} during outbox finalization")

            await self._jobs.save(finalize_job_publication(job, published_at, now))
            await self._attempts.save(finalize_attempt_publication(attempt))
            await self._register(record, published_at)
            await self._outbox.save(
                current.evolve(
                    status=OutboxStatus.PUBLISHED,
                    published_at=published_at,
                    lease_owner=None,
                    lease_expires_at=None,
                    last_error=None,
                    updated_at=now,
                    retention_until=outbox_retention_until(now),
                )
            )

        await self._unit_of_work.run_in_transaction(save)

    async def _register(self, record: OutboxRecord, published_at: datetime) -> None:
        if record.finalization_metadata is None:
            return
        finalization = PublicationFinalization.model_validate(record.finalization_metadata)
        if finalization.replay_dead_letter_id is not None:
            dead_letter = await self._dead_letters.find_by_id(finalization.replay_dead_letter_id)
            if dead_letter is not None and dead_letter.replayed_at is None:
                await self._dead_letters.save(dead_letter.evolve(replayed_at=published_at))
        await self._audit.record(
            finalization.audit_event_type,
            trace_id=record.message_base.trace_id,
            created_at=published_at,
            actor=finalization.actor,
            aggregate_type=finalization.audit_aggregate_type,
            aggregate_id=finalization.audit_aggregate_id,
            metadata=finalization.audit_metadata,
        )

    async def _log_error(self, message: str, trace_id: str, error: Exception, data: Metadata) -> None:
        await self._observability.logging.log(
            LogRecord(
                level="error",
                message=message,
                context="OutboxDispatcher",
                trace_id=trace_id,
                data={**data, "errorMessage": error_message(error, "Unexpected outbox dispatch failure")},
                recorded_at=self._clock.now(),
            )
        )
