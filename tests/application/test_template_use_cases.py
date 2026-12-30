from datetime import timedelta
from typing import Any

import pytest

from document_parser.kernel.errors import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from document_parser.templates.ports import TemplateAuditEvent
from document_parser.templates.repositories import InMemoryTemplateRepository
from document_parser.templates.use_cases import ChosenTemplates, DocumentClassifier, TemplateAdministration

from ..support import NOW, OPERATOR, OWNER, FixedClock, IncrementalIds, published_template

DRAFT: dict[str, Any] = {
    "matchingRules": {"requiredAnchors": ["ficha clinica"], "optionalAnchors": ["paciente"], "minScore": 0},
    "fields": [{"key": "patient_name", "label": "Paciente", "type": "TEXT", "required": True}],
}


class RecordedAudit:
    def __init__(self) -> None:
        self.events: list[TemplateAuditEvent] = []

    async def record(self, event: TemplateAuditEvent) -> None:
        self.events.append(event)


class Context:
    def __init__(self) -> None:
        templates = InMemoryTemplateRepository()
        self.clock = FixedClock()
        self.audit = RecordedAudit()
        self.admin = TemplateAdministration(templates, self.clock, IncrementalIds(), self.audit)
        self.classifier = DocumentClassifier(templates, self.clock)


@pytest.fixture
def context() -> Context:
    return Context()


async def test_creates_with_an_optional_draft_and_audits(context: Context) -> None:
    template = await context.admin.create(OWNER, "trace-1", name="Ficha clinica", draft=DRAFT)
    assert (template.template_id, template.revision, len(template.versions)) == ("template-1", 1, 1)
    [event] = context.audit.events
    assert (event.event_type, event.template_id) == ("TEMPLATE_CREATED", "template-1")
    assert (event.actor, event.trace_id, event.version) == (OWNER, "trace-1", None)


async def test_names_are_unique_ignoring_case_and_accents(context: Context) -> None:
    await context.admin.create(OWNER, "t", name="Ficha Clínica")
    with pytest.raises(ConflictError):
        await context.admin.create(OWNER, "t", name="ficha clinica")


async def test_only_owner_writes_and_operator_reads(context: Context) -> None:
    with pytest.raises(AuthorizationError):
        await context.admin.create(OPERATOR, "t", name="X")
    template = await context.admin.create(OWNER, "t", name="X")
    assert await context.admin.get(OPERATOR, template_id=template.template_id) == template
    assert await context.admin.list_templates(OPERATOR) == [template]


async def test_draft_publish_and_archive_bump_the_revision(context: Context) -> None:
    admin = context.admin
    template_id = (await admin.create(OWNER, "t", name="Ficha")).template_id
    context.clock.advance(seconds=1)
    drafted = await admin.save_draft(OWNER, "t", template_id=template_id, definition=DRAFT)
    published = await admin.publish(OWNER, "t", template_id=template_id, version=1)
    archived = await admin.archive(OWNER, "t", template_id=template_id)
    again = await admin.archive(OWNER, "t", template_id=template_id)
    assert [item.revision for item in (drafted, published, archived, again)] == [2, 3, 4, 4]
    assert [(event.event_type, event.version) for event in context.audit.events] == [
        ("TEMPLATE_CREATED", None),
        ("TEMPLATE_DRAFT_SAVED", 1),
        ("TEMPLATE_VERSION_PUBLISHED", 1),
        ("TEMPLATE_ARCHIVED", None),
    ]
    assert context.audit.events[1].occurred_at == NOW + timedelta(seconds=1)


async def test_errors_reach_the_caller(context: Context) -> None:
    with pytest.raises(NotFoundError):
        await context.admin.get(OWNER, template_id="nope")
    template = await context.admin.create(OWNER, "t", name="Ficha")
    with pytest.raises(ValidationError):
        await context.admin.save_draft(
            OWNER, "t", template_id=template.template_id, definition={"fields": [{"key": "Bad Key"}]}
        )


async def test_lists_by_status(context: Context) -> None:
    first = await context.admin.create(OWNER, "t", name="b")
    await context.admin.create(OWNER, "t", name="A")
    assert [item.name for item in await context.admin.list_templates(OWNER)] == ["A", "b"]
    await context.admin.archive(OWNER, "t", template_id=first.template_id)
    assert [item.name for item in await context.admin.list_templates(OWNER, status="ACTIVE")] == ["A"]
    assert [item.name for item in await context.admin.list_templates(OWNER, status="ARCHIVED")] == ["b"]


async def test_classification_uses_only_published_versions(context: Context) -> None:
    admin, classify = context.admin, context.classifier.classify
    text = "FICHA CLINICA\nPaciente: Ana"

    template_id = (await admin.create(OWNER, "t", name="Ficha", draft=DRAFT)).template_id
    unknown = await classify(text)
    assert (unknown.status, unknown.reason) == ("UNKNOWN", "NO_PUBLISHED_TEMPLATES")
    assert unknown.classified_at == "2026-03-25T12:00:00.000Z"

    await admin.publish(OWNER, "t", template_id=template_id, version=1)
    newer = {**DRAFT, "matchingRules": {"requiredAnchors": ["outro"]}}
    await admin.save_draft(OWNER, "t", template_id=template_id, definition=newer)
    matched = await classify(text)
    assert (matched.status, matched.template_id, matched.template_version) == ("MATCHED", template_id, 1)
    assert (matched.template_name, matched.score, matched.missing_required) == ("Ficha", 1, [])
    assert matched.fields is not None
    assert matched.fields[0].value == "Ana"

    await admin.archive(OWNER, "t", template_id=template_id)
    assert (await classify(text)).reason == "NO_PUBLISHED_TEMPLATES"


async def test_template_that_only_had_checkboxes_cannot_be_chosen() -> None:
    """Checkboxes were removed: a version stored with nothing else has no points."""
    template = published_template("Ficha", DRAFT)
    document = template.to_document()
    document["versions"][0].update(fields=[], checkboxes=[{"key": "fever", "label": "febre"}])
    templates = InMemoryTemplateRepository()
    await templates.insert(type(template).model_validate(document))
    with pytest.raises(ConflictError, match="nothing to read"):
        await ChosenTemplates(templates, FixedClock()).choose(template.template_id)
