"""Structured logs: one JSON object per line."""

import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol

from .records import Metadata
from .serialization import Record, to_json

type LogLevel = Literal["info", "warn", "error"]


class LogRecord(Record):
    level: LogLevel
    message: str
    context: str
    trace_id: str
    data: Metadata | None = None
    recorded_at: datetime


class LoggingPort(Protocol):
    async def log(self, entry: LogRecord) -> None: ...


def elapsed_ms(started: float) -> int:
    """Milliseconds since a time.monotonic() reading."""
    return int((time.monotonic() - started) * 1000)


class JsonConsoleLogging:
    async def log(self, entry: LogRecord) -> None:
        print(to_json({"type": "log", **entry.to_document()}), flush=True)


@dataclass(slots=True)
class InMemoryLogging:
    entries: list[LogRecord] = field(default_factory=list)

    async def log(self, entry: LogRecord) -> None:
        self.entries.append(entry)
