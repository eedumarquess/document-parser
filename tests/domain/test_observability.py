import json

import httpx
import pytest

from document_parser.infrastructure.memory_repositories import InMemoryTelemetryRepository
from document_parser.kernel.observability import (
    InMemoryLogging,
    InMemoryMetrics,
    InMemoryTracing,
    LogRecord,
    Observability,
    TelemetryEvent,
    fan_out,
)
from document_parser.kernel.otlp import OtlpExporter, create_otlp_observability, parse_otlp_headers

from ..support import NOW

CORRELATION = {"jobId": "job-1", "documentId": "doc-1", "attemptId": "attempt-1", "operation": "test"}


async def use_all(observability: Observability) -> None:
    await observability.logging.log(
        LogRecord(
            level="info",
            message="hello",
            context="test",
            trace_id="trace-1",
            data=dict(CORRELATION),
            recorded_at=NOW,
        )
    )
    await observability.metrics.increment("test.counter", 2, trace_id="trace-1", tags=CORRELATION)
    await observability.metrics.record_histogram("test.duration", 1.5, tags={"provider": "openrouter"})
    async with observability.tracing.span("trace-1", "test.span", dict(CORRELATION)):
        pass


async def test_otlp_exports_logs_metrics_and_traces() -> None:
    received: list[tuple[str, dict[str, object]]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer x"
        received.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        exporter = OtlpExporter("http://otel/", "service", {"authorization": "Bearer x"}, client)
        await use_all(create_otlp_observability(exporter))

    assert [path for path, _ in received] == ["/v1/logs", "/v1/metrics", "/v1/metrics", "/v1/traces"]
    logs = received[0][1]["resourceLogs"][0]  # type: ignore[index]
    assert logs["resource"] == {"attributes": [{"key": "service.name", "value": {"stringValue": "service"}}]}
    assert logs["scopeLogs"][0]["logRecords"][0]["timeUnixNano"] == "1774440000000000000"
    span = received[3][1]["resourceSpans"][0]["scopeSpans"][0]["spans"][0]  # type: ignore[index]
    assert span["name"] == "test.span"
    assert len(span["traceId"]) == 32
    assert len(span["spanId"]) == 16
    assert {"key": "traceId", "value": {"stringValue": "trace-1"}} in span["attributes"]
    assert span["status"] == {"code": 1}


async def test_otlp_failures_do_not_break_the_work() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    async with httpx.AsyncClient(transport=httpx.MockTransport(refuse)) as client:
        observability = create_otlp_observability(OtlpExporter("http://otel", "service", {}, client))
        await use_all(observability)
        with pytest.raises(RuntimeError, match="boom"):
            async with observability.tracing.span("trace-1", "failing"):
                raise RuntimeError("boom")


def test_parses_otlp_headers() -> None:
    assert parse_otlp_headers(" a=1, b = x=y ,, c ,=z") == {"a": "1", "b": "x=y", "c": ""}
    assert parse_otlp_headers(None) == {}


async def test_fan_out_writes_to_the_primary_and_stores_telemetry() -> None:
    logging, metrics, tracing = InMemoryLogging(), InMemoryMetrics(), InMemoryTracing()
    telemetry = InMemoryTelemetryRepository()
    await use_all(fan_out("service", Observability(logging, metrics, tracing), telemetry))

    assert (len(logging.entries), len(metrics.records), len(tracing.spans)) == (1, 2, 1)
    events = await telemetry.list_by_job_id("job-1")
    assert [event.kind for event in events] == ["log", "metric", "span"]
    assert {event.service_name for event in events} == {"service"}
    assert {event.operation for event in events} == {"test"}
    assert len(await telemetry.list_by_attempt_id("attempt-1")) == 3


async def test_fan_out_registers_failed_spans_and_ignores_storage_errors() -> None:
    class BrokenSink:
        async def save(self, event: TelemetryEvent) -> None:
            raise RuntimeError("database offline")

    tracing = InMemoryTracing()
    primary = Observability(InMemoryLogging(), InMemoryMetrics(), tracing)
    with pytest.raises(ValueError, match="invalid"):
        async with fan_out("service", primary, BrokenSink()).tracing.span("trace-1", "work"):
            raise ValueError("invalid")
    [span] = tracing.spans
    assert (span.status, span.error_message) == ("error", "invalid")
