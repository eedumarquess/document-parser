"""Span, logs and metrics around every use case, so that the use cases only hold their own rules."""

import time
import traceback
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from ..kernel.errors import error_message
from ..kernel.observability import LoggingPort, LogLevel, LogRecord, Observability, elapsed_ms
from ..kernel.records import AuditActor, Metadata
from ..kernel.redaction import mask_text, redact
from ..kernel.serialization import without_none
from ..processing.ports import Clock


@dataclass(frozen=True, slots=True)
class RequestContext:
    """Who is calling and the trace id that follows the request through the queue."""

    actor: AuditActor
    trace_id: str


@dataclass(frozen=True, slots=True)
class Operation:
    name: str
    """Also the span name, after the `orchestrator.` prefix."""
    metric: str
    component: str
    failure_message: str


@dataclass(frozen=True, slots=True)
class OperationRecorder:
    clock: Clock
    observability: Observability

    @asynccontextmanager
    async def track(
        self,
        operation: Operation,
        context: RequestContext,
        details: Metadata,
        *,
        job_id: str | None = None,
    ) -> AsyncIterator[None]:
        """Measures the block and registers its failure. `details` identifies what was requested."""
        started = time.monotonic()
        metrics = self.observability.metrics
        tags = {"operation": operation.name} | ({} if job_id is None else {"jobId": job_id})
        attributes = {"actorId": context.actor.actor_id, **details}
        async with self.observability.tracing.span(
            context.trace_id, f"orchestrator.{operation.name}", attributes
        ):
            try:
                yield
            except Exception as error:
                await metrics.increment(f"{operation.metric}.failed", trace_id=context.trace_id, tags=tags)
                await self._log(
                    "error",
                    operation,
                    context,
                    operation.failure_message,
                    {**attributes, "errorMessage": error_message(error)},
                )
                raise
            finally:
                await metrics.record_histogram(
                    f"{operation.metric}.duration_ms",
                    elapsed_ms(started),
                    trace_id=context.trace_id,
                    tags=tags,
                )

    async def succeeded(
        self,
        operation: Operation,
        context: RequestContext,
        *,
        outcome: str,
        message: str,
        job_id: str | None = None,
        document_id: str | None = None,
        attempt_id: str | None = None,
        details: Metadata | None = None,
    ) -> None:
        """`outcome` is the suffix of the counter: accepted, reused_result or queried.

        A query about many jobs has no id.
        """
        identity = without_none({"jobId": job_id, "documentId": document_id})
        await self._log("info", operation, context, message, {**identity, **(details or {})})
        attempt = {} if attempt_id is None else {"attemptId": attempt_id}
        await self.observability.metrics.increment(
            f"{operation.metric}.{outcome}",
            trace_id=context.trace_id,
            tags={**identity, **attempt, "operation": operation.name},
        )

    async def _log(
        self, level: LogLevel, operation: Operation, context: RequestContext, message: str, data: Metadata
    ) -> None:
        await self.observability.logging.log(
            LogRecord(
                level=level,
                message=message,
                context=operation.component,
                trace_id=context.trace_id,
                data=redact({**data, "operation": operation.name}),
                recorded_at=self.clock.now(),
            )
        )


@dataclass(frozen=True, slots=True)
class UnexpectedErrorLog:
    """Keeps for the developers what the client of a 500 does not see."""

    clock: Clock
    logging: LoggingPort

    async def record(self, error: Exception, trace_id: str, request: str) -> None:
        await self.logging.log(
            LogRecord(
                level="error",
                message="Unexpected request failure",
                context="HttpApi",
                trace_id=trace_id,
                data={
                    "request": request,
                    "errorType": type(error).__name__,
                    "errorMessage": mask_text(error_message(error)),
                    "stack": "".join(traceback.format_tb(error.__traceback__)),
                },
                recorded_at=self.clock.now(),
            )
        )
