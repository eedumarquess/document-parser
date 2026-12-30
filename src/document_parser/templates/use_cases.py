"""Template administration (writes are OWNER only), classification and reading of documents."""

from dataclasses import dataclass

from ..kernel.audit import IdGenerator
from ..kernel.constants import Role
from ..kernel.errors import AuthorizationError, ConflictError, FatalFailureError, NotFoundError
from ..kernel.records import AuditActor, PointReading, TemplateChoice, TemplateMatchSnapshot
from ..kernel.serialization import iso
from ..processing.ports import Clock
from .classifier import Candidate, classify_document_text
from .field_extractor import extract_template_values
from .points import missing_required, summarize
from .ports import TemplateAudit, TemplateAuditEvent, TemplateAuditEventType, TemplateRepository
from .template import (
    TemplateRecord,
    TemplateStatus,
    TemplateVersion,
    archive_template,
    create_template,
    publish_template_version,
    save_draft_version,
)


def ensure_can_manage_templates(actor: AuditActor) -> None:
    if actor.role != Role.OWNER:
        raise AuthorizationError("Only OWNER can manage templates")


async def _load_template(templates: TemplateRepository, template_id: str) -> TemplateRecord:
    template = await templates.find_by_id(template_id)
    if template is None:
        raise NotFoundError("Template not found", {"templateId": template_id})
    return template


def ensure_can_read_templates(actor: AuditActor) -> None:
    if actor.role not in (Role.OWNER, Role.OPERATOR):
        raise AuthorizationError("Only OWNER or OPERATOR can read templates")


class TemplateAdministration:
    def __init__(
        self, templates: TemplateRepository, clock: Clock, ids: IdGenerator, audit: TemplateAudit
    ) -> None:
        self._templates = templates
        self._clock = clock
        self._ids = ids
        self._audit = audit

    async def create(
        self,
        actor: AuditActor,
        trace_id: str,
        *,
        name: object,
        description: object = None,
        document_type: object = None,
        draft: object = None,
    ) -> TemplateRecord:
        """Raw values come from the caller: the domain validates them."""
        ensure_can_manage_templates(actor)
        now = self._clock.now()
        template = create_template(
            template_id=self._ids.next("template"),
            name=name,
            description=description,
            document_type=document_type,
            now=now,
        )
        if draft is not None:
            template = save_draft_version(template, draft, now)
        saved = await self._templates.insert(template)
        await self._record("TEMPLATE_CREATED", saved, actor, trace_id)
        return saved

    async def save_draft(
        self, actor: AuditActor, trace_id: str, *, template_id: str, definition: object
    ) -> TemplateRecord:
        ensure_can_manage_templates(actor)
        template = await self._load(template_id)
        saved = await self._templates.update(save_draft_version(template, definition, self._clock.now()))
        version = None if saved.draft is None else saved.draft.version
        await self._record("TEMPLATE_DRAFT_SAVED", saved, actor, trace_id, version)
        return saved

    async def publish(
        self, actor: AuditActor, trace_id: str, *, template_id: str, version: int
    ) -> TemplateRecord:
        ensure_can_manage_templates(actor)
        template = await self._load(template_id)
        saved = await self._templates.update(publish_template_version(template, version, self._clock.now()))
        await self._record("TEMPLATE_VERSION_PUBLISHED", saved, actor, trace_id, version)
        return saved

    async def archive(self, actor: AuditActor, trace_id: str, *, template_id: str) -> TemplateRecord:
        ensure_can_manage_templates(actor)
        template = await self._load(template_id)
        if template.status == "ARCHIVED":
            return template
        saved = await self._templates.update(archive_template(template, self._clock.now()))
        await self._record("TEMPLATE_ARCHIVED", saved, actor, trace_id)
        return saved

    async def get(self, actor: AuditActor, *, template_id: str) -> TemplateRecord:
        ensure_can_read_templates(actor)
        return await self._load(template_id)

    async def list_templates(
        self, actor: AuditActor, *, status: TemplateStatus | None = None
    ) -> list[TemplateRecord]:
        ensure_can_read_templates(actor)
        return await self._templates.list_by_status(status)

    async def _load(self, template_id: str) -> TemplateRecord:
        return await _load_template(self._templates, template_id)

    async def _record(
        self,
        event_type: TemplateAuditEventType,
        template: TemplateRecord,
        actor: AuditActor,
        trace_id: str,
        version: int | None = None,
    ) -> None:
        await self._audit.record(
            TemplateAuditEvent(
                event_type=event_type,
                template_id=template.template_id,
                version=version,
                actor=actor,
                trace_id=trace_id,
                occurred_at=template.updated_at,
            )
        )


class DocumentClassifier:
    """Classifies a text against the published catalog and extracts the matched template's fields.

    Pure read: no authorization (the worker calls it) and no audit (the snapshot itself is stored
    with the processing result).
    """

    def __init__(self, templates: TemplateRepository, clock: Clock) -> None:
        self._templates = templates
        self._clock = clock

    async def classify(self, text: str) -> TemplateMatchSnapshot:
        published = {
            template.template_id: (template, version)
            for template in await self._templates.list_published()
            if (version := template.published) is not None
        }
        classified_at = iso(self._clock.now())
        result = classify_document_text(
            text,
            [
                Candidate(template.template_id, template.name, version.version, version.matching_rules)
                for template, version in published.values()
            ],
        )
        if result.match is None:
            return TemplateMatchSnapshot(
                status=result.status,
                reason=result.reason,
                fields=[],
                missing_required=[],
                classified_at=classified_at,
            )

        candidate = result.match.candidate
        values = extract_template_values(text, published[candidate.template_id][1])
        return TemplateMatchSnapshot(
            status="MATCHED",
            template_id=candidate.template_id,
            template_name=candidate.template_name,
            template_version=candidate.template_version,
            score=result.match.score,
            matched_anchors=result.match.matched_anchors,
            fields=values.fields,
            missing_required=values.missing_required,
            classified_at=classified_at,
        )


class ChosenTemplates:
    """Templates chosen in the submission: the text is not classified (ADR 0004)."""

    def __init__(self, templates: TemplateRepository, clock: Clock) -> None:
        self._templates = templates
        self._clock = clock

    async def choose(self, template_id: str) -> TemplateChoice:
        """Fixes the version published now. Raises when the template cannot be used."""
        template = await _load_template(self._templates, template_id)
        if template.status == "ARCHIVED":
            raise ConflictError("Template is archived", {"templateId": template_id})
        if template.published is None:
            raise ConflictError("Template has no published version", {"templateId": template_id})
        if not template.published.has_points:  # saved when templates had checkboxes
            raise ConflictError(
                "Published version of the template has nothing to read", {"templateId": template_id}
            )
        return TemplateChoice(template_id=template_id, template_version=template.published.version)

    async def load(self, choice: TemplateChoice) -> "ChosenTemplate":
        """The chosen version, even if it was deprecated or archived after the submission."""
        template = await self._templates.find_by_id(choice.template_id)
        versions = [] if template is None else template.versions
        version = next((item for item in versions if item.version == choice.template_version), None)
        if template is None or version is None:
            raise FatalFailureError("Chosen template version no longer exists", choice.to_document())
        return ChosenTemplate(template, version, self._clock)


@dataclass(frozen=True, slots=True)
class ChosenTemplate:
    template: TemplateRecord
    definition: TemplateVersion
    clock: Clock

    def snapshot(self, points: list[PointReading]) -> TemplateMatchSnapshot:
        return TemplateMatchSnapshot(
            status="SELECTED",
            template_id=self.template.template_id,
            template_name=self.template.name,
            template_version=self.definition.version,
            points=points,
            summary=summarize(points),
            missing_required=missing_required(points),
            classified_at=iso(self.clock.now()),
        )
