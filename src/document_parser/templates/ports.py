from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from ..kernel.records import AuditActor
from .template import TemplateRecord, TemplateStatus


class TemplateRepository(Protocol):
    async def find_by_id(self, template_id: str) -> TemplateRecord | None: ...

    async def list_by_status(self, status: TemplateStatus | None = None) -> list[TemplateRecord]: ...

    async def list_published(self) -> list[TemplateRecord]:
        """ACTIVE templates that have a PUBLISHED version (classification candidates)."""
        ...

    async def insert(self, template: TemplateRecord) -> TemplateRecord:
        """Stores a new template with revision 1. ConflictError on duplicate id or name."""
        ...

    async def update(self, template: TemplateRecord) -> TemplateRecord:
        """Replaces the template if the stored revision is the same; returns it with revision + 1."""
        ...


type TemplateAuditEventType = Literal[
    "TEMPLATE_CREATED", "TEMPLATE_DRAFT_SAVED", "TEMPLATE_VERSION_PUBLISHED", "TEMPLATE_ARCHIVED"
]


@dataclass(frozen=True, slots=True)
class TemplateAuditEvent:
    event_type: TemplateAuditEventType
    template_id: str
    actor: AuditActor
    trace_id: str
    occurred_at: datetime
    version: int | None = None


class TemplateAudit(Protocol):
    async def record(self, event: TemplateAuditEvent) -> None: ...
