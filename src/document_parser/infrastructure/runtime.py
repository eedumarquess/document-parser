"""Environment parsing and the resources that must be closed on shutdown."""

import os
import sys
from collections.abc import Awaitable, Callable
from typing import Literal, cast

from ..kernel.observability import (
    JsonConsoleLogging,
    JsonConsoleMetrics,
    JsonConsoleTracing,
    Observability,
)
from ..kernel.otlp import OtlpExporter, create_otlp_observability, parse_otlp_headers

type RuntimeMode = Literal["memory", "real"]


class RuntimeResources:
    """Closes everything once, in the reverse order of registration."""

    def __init__(self) -> None:
        self._closers: list[Callable[[], Awaitable[None]]] = []

    def on_close(self, close: Callable[[], Awaitable[None]]) -> None:
        self._closers.append(close)

    async def close_all(self) -> None:
        while self._closers:
            await self._closers.pop()()


def resolve_runtime_mode(service_variable: str, context: str) -> RuntimeMode:
    value = os.environ.get(service_variable) or os.environ.get("DOCUMENT_PARSER_RUNTIME_MODE") or "memory"
    if value not in ("memory", "real"):
        raise ValueError(f"Unsupported {context} runtime mode: {value}")
    return cast(RuntimeMode, value)


def required_env(name: str) -> str:
    value = os.environ.get(name, "")
    if not value.strip():
        raise ValueError(f"Missing required environment variable: {name}")
    return value


def int_env(name: str, default: int | None = None) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw and default is not None:
        return default
    try:
        return int(raw or required_env(name))
    except ValueError as error:
        if not raw:
            raise
        raise ValueError(f"Environment variable {name} must be a number") from error


def bool_env(name: str) -> bool:
    value = required_env(name).lower()
    if value not in ("true", "false"):
        raise ValueError(f'Environment variable {name} must be "true" or "false"')
    return value == "true"


def service_name(default: str) -> str:
    return os.environ.get("OTEL_SERVICE_NAME", "").strip() or default


def console_observability() -> Observability:
    return Observability(JsonConsoleLogging(), JsonConsoleMetrics(), JsonConsoleTracing())


def build_observability(name: str, resources: RuntimeResources) -> Observability:
    """Console adapters, or OTLP when OBSERVABILITY_MODE=otlp and the endpoint is configured."""
    mode = os.environ.get("OBSERVABILITY_MODE", "local").strip().lower()
    if mode in ("", "local"):
        return console_observability()
    if mode != "otlp":
        _warn(f'Unsupported OBSERVABILITY_MODE "{mode}". Falling back to local adapters.')
        return console_observability()
    endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
    if not endpoint:
        _warn("Missing OTEL_EXPORTER_OTLP_ENDPOINT. Falling back to local adapters.")
        return console_observability()
    headers = parse_otlp_headers(os.environ.get("OTEL_EXPORTER_OTLP_HEADERS"))
    exporter = OtlpExporter(endpoint, name, headers)
    resources.on_close(exporter.close)
    return create_otlp_observability(exporter)


def _warn(message: str) -> None:
    print(message, file=sys.stderr, flush=True)
