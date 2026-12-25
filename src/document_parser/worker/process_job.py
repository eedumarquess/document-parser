"""Use case of the worker: processes one queue message from start to finish."""

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from ..kernel.errors import TransientFailureError, error_message
from ..kernel.observability import LogLevel, LogRecord, Observability, elapsed_ms
from ..kernel.records import JobRequestedMessage, Metadata
from ..kernel.redaction import redact
from ..processing.ports import Clock
from .attempt import AttemptExecutor, AttemptStarter, DuplicateMessageError, SuccessPersister
from .context import ContextIntegrityError, ContextLoader, ProcessingContext, message_tags
from .failure_recovery import WORKER_OWNER_SERVICE, FailureRecovery

_OPERATION = "process_job_message"


@dataclass(frozen=True, slots=True)
class ProcessJobMessage:
    clock: Clock
    observability: Observability
    loader: ContextLoader
    starter: AttemptStarter
    executor: AttemptExecutor
    persister: SuccessPersister
    recovery: FailureRecovery

    async def execute(self, message: JobRequestedMessage, redelivered: bool = False) -> None:
        """Returns when the message is done with; raises when it went to the dead letters.

        `redelivered`: the queue had already delivered it, to a consumer that never acknowledged it.
        """
        started = time.monotonic()
        attributes = {"jobId": message.job_id, "attemptId": message.attempt_id}
        async with self.observability.tracing.span(
            message.trace_id, "worker.process_job_message", attributes
        ):
            try:
                await self._process(message, redelivered)
            except DuplicateMessageError as duplicate:
                await self._count(message, "queue_publication_outbox.duplicate_skipped")
                await self._log(
                    message,
                    "warn",
                    "Processing message ignored because the job or attempt already advanced",
                    _OPERATION,
                    duplicate.metadata,
                )
            finally:
                await self.observability.metrics.record_histogram(
                    "worker.process_job_message.duration_ms",
                    elapsed_ms(started),
                    trace_id=message.trace_id,
                    tags=message_tags(message, _OPERATION),
                )

    async def _process(self, message: JobRequestedMessage, redelivered: bool) -> None:
        context: ProcessingContext | None = None
        try:
            async with self._stage(message, "context_load"):
                context = await self.loader.load(message)
            if redelivered and context.in_progress:
                # Counts as a failed attempt, so a document that kills the worker does not loop forever.
                raise TransientFailureError("The worker stopped before finishing the attempt")
            async with self._stage(message, "attempt_start"):
                context = await self.starter.start(context, self.clock.now())
            async with self._stage(message, "extraction"):
                outcome = await self.executor.execute(context)
            async with self._stage(message, "success_persist"):
                await self.persister.persist(context, outcome, self.clock.now())
            await self._log(
                message, "info", "Processing completed successfully", _OPERATION, {"status": outcome.status}
            )
            await self._count(message, "process_job_message.succeeded")
        except DuplicateMessageError:
            raise
        except Exception as error:
            await self._recover(message, context, error)

    async def _recover(
        self, message: JobRequestedMessage, context: ProcessingContext | None, error: Exception
    ) -> None:
        try:
            async with self._stage(message, "failure_recovery"):
                await self.recovery.recover(error, context, self.clock.now())
        except DuplicateMessageError:
            raise
        except Exception as final:
            await self._count(message, "process_job_message.failed")
            broken_context = isinstance(final, ContextIntegrityError)
            details = final.details if isinstance(final, ContextIntegrityError) else {}
            await self._log(
                message,
                "error",
                "Processing moved to dead letter"
                + (" due to invalid worker context" if broken_context else ""),
                _OPERATION,
                {**details, "errorMessage": error_message(final)},
            )
            raise

        await self._log(message, "warn", "Processing failed and retry was scheduled", "failure_recovery")
        await self.observability.metrics.increment(
            "worker.queue_publication_outbox.enqueued",
            trace_id=message.trace_id,
            tags={
                "ownerService": WORKER_OWNER_SERVICE,
                "flowType": "retry",
                "dispatchKind": "publish_retry",
            },
        )
        await self._count(message, "process_job_message.retry_scheduled", "failure_recovery")

    @asynccontextmanager
    async def _stage(self, message: JobRequestedMessage, operation: str) -> AsyncIterator[None]:
        tags = message_tags(message, operation)
        async with self.observability.tracing.span(message.trace_id, f"worker.{operation}", {**tags}):
            yield

    async def _count(self, message: JobRequestedMessage, name: str, operation: str = _OPERATION) -> None:
        await self.observability.metrics.increment(
            f"worker.{name}", trace_id=message.trace_id, tags=message_tags(message, operation)
        )

    async def _log(
        self,
        message: JobRequestedMessage,
        level: LogLevel,
        text: str,
        operation: str,
        data: Metadata | None = None,
    ) -> None:
        await self.observability.logging.log(
            LogRecord(
                level=level,
                message=text,
                context="ProcessJobMessage",
                trace_id=message.trace_id,
                data=redact({**message_tags(message, operation), **(data or {})}),
                recorded_at=self.clock.now(),
            )
        )
