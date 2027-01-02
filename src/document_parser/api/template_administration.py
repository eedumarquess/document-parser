"""Connects the template context (ADR 0001) to the audit trail of the API."""

from dataclasses import dataclass

from ..kernel.audit import AuditRecorder
from ..kernel.serialization import without_none
from ..templates.ports import TemplateAuditEvent


@dataclass(frozen=True, slots=True)
class TemplateAuditTrail:
    recorder: AuditRecorder

    async def record(self, event: TemplateAuditEvent) -> None:
        await self.recorder.record(
            event.event_type,
            aggregate_type="TEMPLATE",
            aggregate_id=event.template_id,
            trace_id=event.trace_id,
            actor=event.actor,
            metadata=without_none({"templateId": event.template_id, "version": event.version}),
            created_at=event.occurred_at,
        )
