"""Connects the template context (ADR 0001) to the audit trail of the API."""

from dataclasses import dataclass

from ..kernel.audit import AuditRecorder
from ..kernel.errors import ValidationError
from ..kernel.records import AuditActor, TemplateMatchSnapshot
from ..kernel.serialization import without_none
from ..templates.ports import TemplateAuditEvent
from ..templates.use_cases import DocumentClassifier, ensure_can_read_templates

MAX_CLASSIFICATION_TEXT_LENGTH = 200_000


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


@dataclass(frozen=True, slots=True)
class ClassifyText:
    """Dry run against the published templates: no job is created and nothing is stored."""

    classifier: DocumentClassifier

    async def execute(self, text: object, actor: AuditActor) -> TemplateMatchSnapshot:
        ensure_can_read_templates(actor)
        if not isinstance(text, str) or not text.strip():
            raise ValidationError("text is required", {"field": "text"})
        if len(text) > MAX_CLASSIFICATION_TEXT_LENGTH:
            raise ValidationError(
                "text is too long", {"field": "text", "maxLength": MAX_CLASSIFICATION_TEXT_LENGTH}
            )
        return await self.classifier.classify(text)
