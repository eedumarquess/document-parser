"""Template administration. Bodies reach the domain as they came: it validates them."""

from collections.abc import Mapping
from typing import Annotated, Any, cast

from fastapi import APIRouter, Body, Query
from pydantic import Field, SkipValidation

from ...kernel.errors import ValidationError
from ...kernel.records import TemplateMatchSnapshot
from ...kernel.serialization import Record
from ...templates.template import TEMPLATE_STATUSES, TemplateDefinition, TemplateRecord, TemplateStatus
from ..bootstrap import Api
from .rendering import JsonResponse
from .request_context import Context


class CreateTemplateRequest(Record):
    name: str
    description: str | None = None
    document_type: str | None = None
    draft: TemplateDefinition | None = None


class ClassifyTextRequest(Record):
    text: str = Field(description="Consolidated document text (max 200000 characters).")


# SkipValidation keeps the schema in the documentation and hands over the raw JSON.
CreateTemplateBody = Annotated[CreateTemplateRequest, SkipValidation, Body()]
TemplateDefinitionBody = Annotated[TemplateDefinition, SkipValidation, Body()]
ClassifyTextBody = Annotated[ClassifyTextRequest, SkipValidation, Body()]


def _as_object(body: object) -> Mapping[str, Any]:
    return body if isinstance(body, Mapping) else {}


def _parse_status(raw: str | None) -> TemplateStatus | None:
    if not raw:
        return None
    if raw not in TEMPLATE_STATUSES:
        raise ValidationError(
            "Invalid template status filter",
            {"field": "status", "acceptedValues": list(TEMPLATE_STATUSES), "receivedValue": raw},
        )
    return cast(TemplateStatus, raw)


def _parse_version(raw: str) -> int:
    if not raw.isascii() or not raw.isdigit() or int(raw) < 1:
        raise ValidationError(
            "Template version must be a positive integer", {"field": "version", "receivedValue": raw}
        )
    return int(raw)


def templates_router(api: Api) -> APIRouter:
    router = APIRouter(prefix="/v1/templates", tags=["Templates"])

    @router.post(
        "",
        summary="Create a template, optionally with its first DRAFT version (OWNER only)",
        status_code=201,
        response_model=TemplateRecord,
    )
    async def create(context: Context, body: CreateTemplateBody) -> JsonResponse:
        values = _as_object(body)
        template = await api.templates.create(
            context.actor,
            context.trace_id,
            name=values.get("name"),
            description=values.get("description"),
            document_type=values.get("documentType"),
            draft=values.get("draft"),
        )
        return JsonResponse(template, 201)

    @router.get("", summary="List templates (OWNER or OPERATOR)", response_model=list[TemplateRecord])
    async def list_templates(
        context: Context, status: Annotated[str | None, Query(description="ACTIVE or ARCHIVED")] = None
    ) -> JsonResponse:
        templates = await api.templates.list_templates(context.actor, status=_parse_status(status))
        return JsonResponse(templates)

    @router.post(
        "/classify",
        summary="Dry-run: classify a text against published templates without creating a job",
        response_model=TemplateMatchSnapshot,
    )
    async def classify(context: Context, body: ClassifyTextBody) -> JsonResponse:
        return JsonResponse(await api.classify_text.execute(_as_object(body).get("text"), context.actor))

    @router.get(
        "/{templateId}",
        summary="Get a template with all its versions (OWNER or OPERATOR)",
        response_model=TemplateRecord,
    )
    async def get(templateId: str, context: Context) -> JsonResponse:
        return JsonResponse(await api.templates.get(context.actor, template_id=templateId))

    @router.put(
        "/{templateId}/draft",
        summary="Create or replace the DRAFT version of a template (OWNER only)",
        response_model=TemplateRecord,
    )
    async def save_draft(templateId: str, context: Context, body: TemplateDefinitionBody) -> JsonResponse:
        template = await api.templates.save_draft(
            context.actor, context.trace_id, template_id=templateId, definition=body
        )
        return JsonResponse(template)

    @router.post(
        "/{templateId}/versions/{version}/publish",
        summary="Publish a DRAFT version; the previous PUBLISHED version becomes DEPRECATED (OWNER only)",
        response_model=TemplateRecord,
    )
    async def publish(templateId: str, version: str, context: Context) -> JsonResponse:
        template = await api.templates.publish(
            context.actor, context.trace_id, template_id=templateId, version=_parse_version(version)
        )
        return JsonResponse(template)

    @router.post(
        "/{templateId}/archive",
        summary="Archive a template; it stops being used for classification (OWNER only)",
        response_model=TemplateRecord,
    )
    async def archive(templateId: str, context: Context) -> JsonResponse:
        template = await api.templates.archive(context.actor, context.trace_id, template_id=templateId)
        return JsonResponse(template)

    return router
