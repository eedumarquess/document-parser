"""OTLP/HTTP JSON exporter. Export failures are ignored: telemetry never breaks the work."""

import hashlib
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from .observability import LogRecord, Observability, SpanRecord, Tags, record_span
from .records import Metadata
from .serialization import iso, to_json, to_jsonable, utc_now

_SCOPE = {"name": "document-parser.observability"}
_CUMULATIVE = 2
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def parse_otlp_headers(value: str | None) -> dict[str, str]:
    """Parses the "key=value,key2=value2" format of OTEL_EXPORTER_OTLP_HEADERS."""
    headers: dict[str, str] = {}
    for segment in (value or "").split(","):
        key, _, content = segment.partition("=")
        if key.strip():
            headers[key.strip()] = content.strip()
    return headers


@dataclass(slots=True)
class OtlpExporter:
    endpoint: str
    service_name: str
    headers: Mapping[str, str] = field(default_factory=dict)
    client: httpx.AsyncClient = field(default_factory=httpx.AsyncClient)

    async def send(self, path: str, body: Metadata) -> None:
        with suppress(Exception):
            await self.client.post(
                f"{self.endpoint.rstrip('/')}{path}",
                content=to_json(body).encode(),
                headers={"Content-Type": "application/json", **self.headers},
            )

    async def close(self) -> None:
        await self.client.aclose()

    def resource(self) -> Metadata:
        return {"attributes": [_attribute("service.name", self.service_name)]}


def create_otlp_observability(exporter: OtlpExporter) -> Observability:
    return Observability(
        logging=OtlpLogging(exporter), metrics=OtlpMetrics(exporter), tracing=OtlpTracing(exporter)
    )


@dataclass(frozen=True, slots=True)
class OtlpLogging:
    exporter: OtlpExporter

    async def log(self, entry: LogRecord) -> None:
        record = {
            "timeUnixNano": _unix_nano(entry.recorded_at),
            "severityText": entry.level.upper(),
            "body": {"stringValue": entry.message},
            "attributes": [
                _attribute("traceId", entry.trace_id),
                _attribute("context", entry.context),
                _attribute("level", entry.level),
                *_attributes(entry.data),
            ],
        }
        scope_logs = [{"scope": _SCOPE, "logRecords": [record]}]
        await self.exporter.send(
            "/v1/logs", {"resourceLogs": [{"resource": self.exporter.resource(), "scopeLogs": scope_logs}]}
        )


@dataclass(frozen=True, slots=True)
class OtlpMetrics:
    exporter: OtlpExporter

    async def increment(
        self, name: str, value: float = 1, *, trace_id: str | None = None, tags: Tags | None = None
    ) -> None:
        point = {
            "timeUnixNano": _unix_nano(utc_now()),
            "asDouble": value,
            "attributes": _tag_attributes(tags, trace_id),
        }
        data = {"aggregationTemporality": _CUMULATIVE, "isMonotonic": True, "dataPoints": [point]}
        await self._send({"name": name, "sum": data})

    async def record_histogram(
        self, name: str, value: float, *, trace_id: str | None = None, tags: Tags | None = None
    ) -> None:
        point = {
            "timeUnixNano": _unix_nano(utc_now()),
            "count": "1",
            "sum": value,
            "min": value,
            "max": value,
            "bucketCounts": ["1"],
            "explicitBounds": [],
            "attributes": _tag_attributes(tags, trace_id),
        }
        await self._send(
            {"name": name, "histogram": {"aggregationTemporality": _CUMULATIVE, "dataPoints": [point]}}
        )

    async def _send(self, metric: Metadata) -> None:
        scope_metrics = [{"scope": _SCOPE, "metrics": [metric]}]
        await self.exporter.send(
            "/v1/metrics",
            {"resourceMetrics": [{"resource": self.exporter.resource(), "scopeMetrics": scope_metrics}]},
        )


@dataclass(frozen=True, slots=True)
class OtlpTracing:
    exporter: OtlpExporter

    @asynccontextmanager
    async def span(self, trace_id: str, name: str, attributes: Metadata | None = None) -> AsyncIterator[None]:
        finished: list[SpanRecord] = []
        try:
            async with record_span(trace_id, name, attributes, finished):
                yield
        finally:
            for span in finished:
                await self._send(span)

    async def _send(self, span: SpanRecord) -> None:
        failed = span.status == "error"
        span_key = f"{span.trace_id}:{span.span_name}:{iso(span.started_at)}"
        payload = {
            "traceId": hashlib.sha256(span.trace_id.encode()).hexdigest()[:32],
            "spanId": hashlib.sha256(span_key.encode()).hexdigest()[:16],
            "name": span.span_name,
            "startTimeUnixNano": _unix_nano(span.started_at),
            "endTimeUnixNano": _unix_nano(span.ended_at),
            "attributes": [
                _attribute("traceId", span.trace_id),
                *_attributes(span.attributes),
                *([_attribute("errorMessage", span.error_message)] if failed else []),
            ],
            "status": {"code": 2, "message": span.error_message or "error"} if failed else {"code": 1},
        }
        scope_spans = [{"scope": _SCOPE, "spans": [payload]}]
        await self.exporter.send(
            "/v1/traces",
            {"resourceSpans": [{"resource": self.exporter.resource(), "scopeSpans": scope_spans}]},
        )


def _attribute(key: str, value: Any) -> Metadata:
    return {"key": key, "value": _any_value(to_jsonable(value))}


def _attributes(values: Mapping[str, Any] | None) -> list[Metadata]:
    return [_attribute(key, value) for key, value in (values or {}).items()]


def _tag_attributes(tags: Tags | None, trace_id: str | None) -> list[Metadata]:
    return [*([] if trace_id is None else [_attribute("traceId", trace_id)]), *_attributes(tags)]


def _any_value(value: Any) -> Metadata:
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    if value is None:
        return {"stringValue": ""}
    return {"stringValue": value if isinstance(value, str) else to_json(value)}


def _unix_nano(value: datetime) -> str:
    return str((value - _EPOCH) // timedelta(microseconds=1) * 1000)
