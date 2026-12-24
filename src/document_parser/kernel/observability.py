"""Logs, metrics and spans: console and in-memory adapters, plus a fan-out that also stores telemetry."""

import time
from collections.abc import AsyncIterator, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol
from uuid import uuid4

from pydantic import TypeAdapter

from .errors import error_message
from .records import Metadata
from .redaction import redact
from .retention import telemetry_retention_until
from .serialization import Record, to_json, utc_now, without_none

type LogLevel = Literal["info", "warn", "error"]
type MetricKind = Literal["counter", "histogram"]
type Tags = Mapping[str, str]


class LogRecord(Record):
    level: LogLevel
    message: str
    context: str
    trace_id: str
    data: Metadata | None = None
    recorded_at: datetime


class MetricRecord(Record):
    kind: MetricKind
    name: str
    value: float
    trace_id: str | None = None
    tags: dict[str, str] | None = None
    recorded_at: datetime


class SpanRecord(Record):
    trace_id: str
    span_name: str
    attributes: Metadata | None = None
    started_at: datetime
    ended_at: datetime
    status: Literal["ok", "error"]
    error_message: str | None = None


class TelemetryEventBase(Record):
    telemetry_event_id: str
    service_name: str
    trace_id: str | None = None
    job_id: str | None = None
    document_id: str | None = None
    attempt_id: str | None = None
    operation: str | None = None
    occurred_at: datetime
    retention_until: datetime


class TelemetryLogEvent(TelemetryEventBase):
    kind: Literal["log"] = "log"
    level: LogLevel
    message: str
    context: str
    data: Metadata | None = None


class TelemetryMetricEvent(TelemetryEventBase):
    kind: Literal["metric"] = "metric"
    metric_kind: MetricKind
    name: str
    value: float
    tags: dict[str, str] | None = None


class TelemetrySpanEvent(TelemetryEventBase):
    kind: Literal["span"] = "span"
    span_name: str
    attributes: Metadata | None = None
    started_at: datetime
    ended_at: datetime
    status: Literal["ok", "error"]
    error_message: str | None = None


type TelemetryEvent = TelemetryLogEvent | TelemetryMetricEvent | TelemetrySpanEvent

telemetry_event_adapter: TypeAdapter[TelemetryEvent] = TypeAdapter(TelemetryEvent.__value__)


class LoggingPort(Protocol):
    async def log(self, entry: LogRecord) -> None: ...


class MetricsPort(Protocol):
    async def increment(
        self, name: str, value: float = 1, *, trace_id: str | None = None, tags: Tags | None = None
    ) -> None: ...

    async def record_histogram(
        self, name: str, value: float, *, trace_id: str | None = None, tags: Tags | None = None
    ) -> None: ...


class TracingPort(Protocol):
    def span(
        self, trace_id: str, name: str, attributes: Metadata | None = None
    ) -> AbstractAsyncContextManager[None]: ...


class TelemetrySink(Protocol):
    async def save(self, event: TelemetryEvent) -> None: ...


@dataclass(frozen=True, slots=True)
class Observability:
    """The three ports always travel together."""

    logging: LoggingPort
    metrics: MetricsPort
    tracing: TracingPort


def elapsed_ms(started: float) -> int:
    """Milliseconds since a time.monotonic() reading."""
    return int((time.monotonic() - started) * 1000)


@asynccontextmanager
async def record_span(
    trace_id: str, name: str, attributes: Metadata | None, finished: list[SpanRecord]
) -> AsyncIterator[None]:
    """Runs the block and appends the finished span to the list, on success or error."""
    started_at = utc_now()

    def finish(error: BaseException | None) -> None:
        finished.append(
            SpanRecord(
                trace_id=trace_id,
                span_name=name,
                attributes=attributes,
                started_at=started_at,
                ended_at=utc_now(),
                status="ok" if error is None else "error",
                error_message=None if error is None else error_message(error, "Unexpected tracing failure"),
            )
        )

    try:
        yield
    except BaseException as error:
        finish(error)
        raise
    finish(None)


class JsonConsoleLogging:
    async def log(self, entry: LogRecord) -> None:
        print(to_json({"type": "log", **entry.to_document()}), flush=True)


class JsonConsoleMetrics:
    async def increment(
        self, name: str, value: float = 1, *, trace_id: str | None = None, tags: Tags | None = None
    ) -> None:
        self._write("counter", name, value, trace_id, tags)

    async def record_histogram(
        self, name: str, value: float, *, trace_id: str | None = None, tags: Tags | None = None
    ) -> None:
        self._write("histogram", name, value, trace_id, tags)

    @staticmethod
    def _write(kind: MetricKind, name: str, value: float, trace_id: str | None, tags: Tags | None) -> None:
        entry = {
            "type": "metric",
            "kind": kind,
            "name": name,
            "value": value,
            "traceId": trace_id,
            "tags": tags,
            "recordedAt": utc_now(),
        }
        print(to_json(without_none(entry)), flush=True)


class JsonConsoleTracing:
    @asynccontextmanager
    async def span(self, trace_id: str, name: str, attributes: Metadata | None = None) -> AsyncIterator[None]:
        finished: list[SpanRecord] = []
        try:
            async with record_span(trace_id, name, attributes, finished):
                yield
        finally:
            for span in finished:
                print(to_json({"type": "trace", **span.to_document()}), flush=True)


@dataclass(slots=True)
class InMemoryLogging:
    entries: list[LogRecord] = field(default_factory=list)

    async def log(self, entry: LogRecord) -> None:
        self.entries.append(entry)


@dataclass(slots=True)
class InMemoryMetrics:
    records: list[MetricRecord] = field(default_factory=list)

    async def increment(
        self, name: str, value: float = 1, *, trace_id: str | None = None, tags: Tags | None = None
    ) -> None:
        self._append("counter", name, value, trace_id, tags)

    async def record_histogram(
        self, name: str, value: float, *, trace_id: str | None = None, tags: Tags | None = None
    ) -> None:
        self._append("histogram", name, value, trace_id, tags)

    def _append(
        self, kind: MetricKind, name: str, value: float, trace_id: str | None, tags: Tags | None
    ) -> None:
        self.records.append(
            MetricRecord(
                kind=kind,
                name=name,
                value=value,
                trace_id=trace_id,
                tags=None if tags is None else dict(tags),
                recorded_at=utc_now(),
            )
        )


@dataclass(slots=True)
class InMemoryTracing:
    spans: list[SpanRecord] = field(default_factory=list)

    @asynccontextmanager
    async def span(self, trace_id: str, name: str, attributes: Metadata | None = None) -> AsyncIterator[None]:
        async with record_span(trace_id, name, attributes, self.spans):
            yield


def fan_out(service_name: str, primary: Observability, sink: TelemetrySink) -> Observability:
    """Sends everything to the primary adapters and stores a copy for the operational context.

    Failing to store telemetry never breaks the work being observed.
    """
    return Observability(
        logging=_FanOutLogging(service_name, primary.logging, sink),
        metrics=_FanOutMetrics(service_name, primary.metrics, sink),
        tracing=_FanOutTracing(service_name, primary.tracing, sink),
    )


@dataclass(frozen=True, slots=True)
class _FanOutLogging:
    service_name: str
    primary: LoggingPort
    sink: TelemetrySink

    async def log(self, entry: LogRecord) -> None:
        await self.primary.log(entry)
        with suppress(Exception):
            data = None if entry.data is None else redact(entry.data)
            await self.sink.save(
                TelemetryLogEvent(
                    **_event_base(self.service_name, entry.trace_id, data, entry.context, entry.recorded_at),
                    level=entry.level,
                    message=entry.message,
                    context=entry.context,
                    data=data,
                )
            )


@dataclass(frozen=True, slots=True)
class _FanOutMetrics:
    service_name: str
    primary: MetricsPort
    sink: TelemetrySink

    async def increment(
        self, name: str, value: float = 1, *, trace_id: str | None = None, tags: Tags | None = None
    ) -> None:
        await self.primary.increment(name, value, trace_id=trace_id, tags=tags)
        await self._store("counter", name, value, trace_id, tags)

    async def record_histogram(
        self, name: str, value: float, *, trace_id: str | None = None, tags: Tags | None = None
    ) -> None:
        await self.primary.record_histogram(name, value, trace_id=trace_id, tags=tags)
        await self._store("histogram", name, value, trace_id, tags)

    async def _store(
        self, metric_kind: MetricKind, name: str, value: float, trace_id: str | None, tags: Tags | None
    ) -> None:
        with suppress(Exception):
            await self.sink.save(
                TelemetryMetricEvent(
                    **_event_base(self.service_name, trace_id, tags, name, utc_now()),
                    metric_kind=metric_kind,
                    name=name,
                    value=value,
                    tags=None if tags is None else dict(tags),
                )
            )


@dataclass(frozen=True, slots=True)
class _FanOutTracing:
    service_name: str
    primary: TracingPort
    sink: TelemetrySink

    @asynccontextmanager
    async def span(self, trace_id: str, name: str, attributes: Metadata | None = None) -> AsyncIterator[None]:
        async with self.primary.span(trace_id, name, attributes):
            finished: list[SpanRecord] = []
            try:
                async with record_span(trace_id, name, attributes, finished):
                    yield
            finally:
                for span in finished:
                    await self._store(span)

    async def _store(self, span: SpanRecord) -> None:
        with suppress(Exception):
            attributes = None if span.attributes is None else redact(span.attributes)
            await self.sink.save(
                TelemetrySpanEvent(
                    **_event_base(
                        self.service_name, span.trace_id, attributes, span.span_name, span.ended_at
                    ),
                    span_name=span.span_name,
                    attributes=attributes,
                    started_at=span.started_at,
                    ended_at=span.ended_at,
                    status=span.status,
                    error_message=span.error_message,
                )
            )


def _event_base(
    service_name: str,
    trace_id: str | None,
    correlation: Mapping[str, Any] | None,
    default_operation: str,
    occurred_at: datetime,
) -> dict[str, Any]:
    values = correlation or {}
    return {
        "telemetry_event_id": str(uuid4()),
        "service_name": service_name,
        "trace_id": trace_id,
        "job_id": _read_text(values, "jobId"),
        "document_id": _read_text(values, "documentId"),
        "attempt_id": _read_text(values, "attemptId"),
        "operation": _read_text(values, "operation") or default_operation,
        "occurred_at": occurred_at,
        "retention_until": telemetry_retention_until(occurred_at),
    }


def _read_text(values: Mapping[str, Any], key: str) -> str | None:
    value = values.get(key)
    if isinstance(value, str):
        return value if value.strip() else None
    return to_json(value) if isinstance(value, (bool, int, float)) else None
