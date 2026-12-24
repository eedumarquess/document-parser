"""Builds audit events with redaction and retention already applied."""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from .records import AuditActor, AuditEventRecord, Metadata
from .redaction import redact, sanitize_metadata
from .retention import audit_retention_until


class AuditSink(Protocol):
    async def record(self, event: AuditEventRecord) -> None: ...


class IdGenerator(Protocol):
    def next(self, prefix: str) -> str: ...


@dataclass(frozen=True, slots=True)
class AuditRecorder:
    sink: AuditSink
    ids: IdGenerator
    default_actor: AuditActor | None = None

    async def record(
        self,
        event_type: str,
        *,
        trace_id: str,
        created_at: datetime,
        actor: AuditActor | None = None,
        aggregate_type: str | None = None,
        aggregate_id: str | None = None,
        metadata: Metadata | None = None,
        sensitive_payload: Metadata | None = None,
    ) -> None:
        """sensitive_payload only goes to redacted_payload, never to the metadata."""
        actor = actor or self.default_actor
        if actor is None:
            raise ValueError("Audit actor is required")
        payload = None if metadata is None else {**metadata, **(sensitive_payload or {})}
        await self.sink.record(
            AuditEventRecord(
                event_id=self.ids.next("audit"),
                event_type=event_type,
                aggregate_type=aggregate_type,
                aggregate_id=aggregate_id,
                trace_id=trace_id,
                actor=actor,
                metadata=None if metadata is None else sanitize_metadata(metadata),
                redacted_payload=None if payload is None else redact(payload),
                created_at=created_at,
                retention_until=audit_retention_until(created_at),
            )
        )
