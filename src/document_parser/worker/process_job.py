"""Use case of the worker: processes one queue message from start to finish."""

import time
from dataclasses import dataclass

from ..kernel.errors import TransientFailureError, error_message
from ..kernel.observability import LoggingPort, LogLevel, LogRecord, elapsed_ms
from ..kernel.records import JobRequestedMessage, Metadata
from ..kernel.redaction import redact
from ..processing.ports import Clock
from .attempt import AttemptExecutor, AttemptStarter, DuplicateMessageError, SuccessPersister
from .context import ContextIntegrityError, ContextLoader, ProcessingContext, message_tags
from .failure_recovery import FailureRecovery

_OPERATION = "process_job_message"


@dataclass(frozen=True, slots=True)
class ProcessJobMessage:
    clock: Clock
    logging: LoggingPort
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
        try:
            await self._process(message, redelivered, started)
        except DuplicateMessageError as duplicate:
            await self._log(
                message,
                "warn",
                "Processing message ignored because the job or attempt already advanced",
                _OPERATION,
                duplicate.metadata,
            )

    async def _process(self, message: JobRequestedMessage, redelivered: bool, started: float) -> None:
        context: ProcessingContext | None = None
        try:
            context = await self.loader.load(message)
            if redelivered and context.in_progress:
                # Counts as a failed attempt, so a document that kills the worker does not loop forever.
                raise TransientFailureError("The worker stopped before finishing the attempt")
            context = await self.starter.start(context, self.clock.now())
            outcome = await self.executor.execute(context)
            await self.persister.persist(context, outcome, self.clock.now())
            await self._log(
                message,
                "info",
                "Processing completed successfully",
                _OPERATION,
                {"status": outcome.status, "durationMs": elapsed_ms(started)},
            )
        except DuplicateMessageError:
            raise
        except Exception as error:
            await self._recover(message, context, error)

    async def _recover(
        self, message: JobRequestedMessage, context: ProcessingContext | None, error: Exception
    ) -> None:
        try:
            await self.recovery.recover(error, context, self.clock.now())
        except DuplicateMessageError:
            raise
        except Exception as final:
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

    async def _log(
        self,
        message: JobRequestedMessage,
        level: LogLevel,
        text: str,
        operation: str,
        data: Metadata | None = None,
    ) -> None:
        await self.logging.log(
            LogRecord(
                level=level,
                message=text,
                context="ProcessJobMessage",
                trace_id=message.trace_id,
                data=redact({**message_tags(message, operation), **(data or {})}),
                recorded_at=self.clock.now(),
            )
        )
