"""Template aggregate: versions move DRAFT -> PUBLISHED -> DEPRECATED, one of each at most."""

import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Literal, cast, get_args

from pydantic import Field

from ..kernel.errors import ConflictError, ValidationError
from ..kernel.serialization import Record, without_none

type TemplateStatus = Literal["ACTIVE", "ARCHIVED"]
type TemplateVersionStatus = Literal["DRAFT", "PUBLISHED", "DEPRECATED"]
type TemplateFieldType = Literal["TEXT", "DATE", "NUMBER"]

TEMPLATE_STATUSES: tuple[str, ...] = get_args(TemplateStatus.__value__)
TEMPLATE_FIELD_TYPES: tuple[str, ...] = get_args(TemplateFieldType.__value__)

_MAX_NAME_LENGTH = 120
_MAX_TEXT_LENGTH = 500
_MAX_ITEMS = 100
_KEY_PATTERN = "^[a-z][a-z0-9_]{0,63}$"


class MatchingRules(Record):
    required_anchors: list[str]
    """Every anchor must appear in the document text."""
    optional_anchors: list[str]
    """Each anchor found adds to the score (found / total)."""
    min_score: float
    """Minimum score (0..1) for the template to be eligible."""


class CheckboxDefinition(Record):
    key: str
    label: str
    aliases: list[str] = Field(default_factory=list)
    required: bool

    @property
    def labels(self) -> list[str]:
        return [self.label, *self.aliases]


class FieldDefinition(CheckboxDefinition):
    type: TemplateFieldType


class TemplateDefinition(Record):
    matching_rules: MatchingRules
    fields: list[FieldDefinition]
    checkboxes: list[CheckboxDefinition]


class TemplateVersion(TemplateDefinition):
    version: int
    status: TemplateVersionStatus
    created_at: datetime
    updated_at: datetime
    published_at: datetime | None = None
    deprecated_at: datetime | None = None


class TemplateRecord(Record):
    template_id: str
    name: str
    description: str | None = None
    document_type: str | None = None
    status: TemplateStatus
    versions: list[TemplateVersion]
    revision: int
    """Incremented by the repository on every save (optimistic concurrency)."""
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None = None

    @property
    def draft(self) -> TemplateVersion | None:
        return next((version for version in self.versions if version.status == "DRAFT"), None)

    @property
    def published(self) -> TemplateVersion | None:
        """Version used for classification; archived templates have none."""
        if self.status != "ACTIVE":
            return None
        return next((version for version in self.versions if version.status == "PUBLISHED"), None)


def _require_text(value: object, field: str, max_length: int = _MAX_TEXT_LENGTH) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not text or len(text) > max_length:
        raise ValidationError(
            f"{field} must be a non-empty string up to {max_length} characters", {"field": field}
        )
    return text


def _optional_text(value: object, field: str) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return _require_text(value, field)


def _text_list(value: object, field: str) -> list[str]:
    if not isinstance(value, list) or len(value) > _MAX_ITEMS:
        raise ValidationError(f"{field} must be a list with at most {_MAX_ITEMS} items", {"field": field})
    return [_require_text(item, f"{field}[{index}]") for index, item in enumerate(value)]


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def parse_template_definition(raw: object) -> TemplateDefinition:
    """Validates the JSON definition sent by the caller."""
    if not isinstance(raw, (Mapping, list)):
        raise ValidationError("Template version definition is required")
    source = _mapping(raw)
    raw_fields = source.get("fields") or []
    raw_checkboxes = source.get("checkboxes") or []
    matching_rules = _parse_matching_rules(_mapping(source.get("matchingRules")))
    if (
        not isinstance(raw_fields, list)
        or not isinstance(raw_checkboxes, list)
        or len(raw_fields) + len(raw_checkboxes) > _MAX_ITEMS
    ):
        raise ValidationError(f"fields and checkboxes must be lists with at most {_MAX_ITEMS} items in total")

    used_keys: set[str] = set()
    fields = [
        FieldDefinition(
            type=_parse_field_type(item, f"fields[{index}].type"),
            **_parse_item(item, f"fields[{index}]", used_keys),
        )
        for index, item in enumerate(raw_fields)
    ]
    checkboxes = [
        CheckboxDefinition(**_parse_item(item, f"checkboxes[{index}]", used_keys))
        for index, item in enumerate(raw_checkboxes)
    ]
    return TemplateDefinition(matching_rules=matching_rules, fields=fields, checkboxes=checkboxes)


def _parse_matching_rules(raw: Mapping[str, Any]) -> MatchingRules:
    min_score = raw.get("minScore")
    if min_score is None:
        min_score = 0
    if isinstance(min_score, bool) or not isinstance(min_score, (int, float)) or not 0 <= min_score <= 1:
        raise ValidationError(
            "matchingRules.minScore must be a number between 0 and 1", {"field": "matchingRules.minScore"}
        )
    return MatchingRules(
        required_anchors=_text_list(raw.get("requiredAnchors", []), "matchingRules.requiredAnchors"),
        optional_anchors=_text_list(raw.get("optionalAnchors", []), "matchingRules.optionalAnchors"),
        min_score=min_score,
    )


def _parse_field_type(raw: object, path: str) -> TemplateFieldType:
    value = _mapping(raw).get("type")
    if value not in TEMPLATE_FIELD_TYPES:
        raise ValidationError(f"{path} must be one of {', '.join(TEMPLATE_FIELD_TYPES)}", {"field": path})
    return cast(TemplateFieldType, value)


def _parse_item(raw: object, path: str, used_keys: set[str]) -> dict[str, Any]:
    item = _mapping(raw)
    key = item.get("key")
    if not isinstance(key, str) or re.fullmatch(_KEY_PATTERN, key) is None or key.endswith("\n"):
        raise ValidationError(f"{path}.key must match {_KEY_PATTERN}", {"field": f"{path}.key"})
    if key in used_keys:
        raise ValidationError(f"Duplicate key '{key}' in template version", {"field": f"{path}.key"})
    used_keys.add(key)
    return {
        "key": key,
        "label": _require_text(item.get("label"), f"{path}.label"),
        "aliases": _text_list(item.get("aliases", []), f"{path}.aliases"),
        "required": item.get("required") is True,
    }


def _assert_active(template: TemplateRecord) -> None:
    if template.status == "ARCHIVED":
        raise ConflictError("Template is archived", {"templateId": template.template_id})


def create_template(
    *,
    template_id: str,
    name: object,
    now: datetime,
    description: object = None,
    document_type: object = None,
) -> TemplateRecord:
    return TemplateRecord(
        template_id=template_id,
        name=_require_text(name, "name", _MAX_NAME_LENGTH),
        description=_optional_text(description, "description"),
        document_type=_optional_text(document_type, "documentType"),
        status="ACTIVE",
        versions=[],
        revision=0,
        created_at=now,
        updated_at=now,
    )


def save_draft_version(template: TemplateRecord, raw_definition: object, now: datetime) -> TemplateRecord:
    """Creates the next draft version, or replaces the definition of the current draft."""
    _assert_active(template)
    definition = parse_template_definition(raw_definition)
    content = {
        "matching_rules": definition.matching_rules,
        "fields": definition.fields,
        "checkboxes": definition.checkboxes,
    }
    draft = template.draft
    if draft is None:
        last_version = max((version.version for version in template.versions), default=0)
        versions = [
            *template.versions,
            TemplateVersion(
                **content, version=last_version + 1, status="DRAFT", created_at=now, updated_at=now
            ),
        ]
    else:
        versions = [
            version.evolve(**content, updated_at=now) if version is draft else version
            for version in template.versions
        ]
    return template.evolve(versions=versions, updated_at=now)


def publish_template_version(template: TemplateRecord, version_number: int, now: datetime) -> TemplateRecord:
    _assert_active(template)
    target = next((version for version in template.versions if version.version == version_number), None)
    if target is None or target.status != "DRAFT":
        raise ConflictError(
            "Only an existing DRAFT version can be published",
            without_none(
                {
                    "templateId": template.template_id,
                    "version": version_number,
                    "currentStatus": None if target is None else target.status,
                }
            ),
        )
    if not target.matching_rules.required_anchors:
        raise ValidationError(
            "A published version needs at least one required anchor", {"version": version_number}
        )
    if not target.fields and not target.checkboxes:
        raise ValidationError(
            "A published version needs at least one field or checkbox", {"version": version_number}
        )

    def advance(version: TemplateVersion) -> TemplateVersion:
        if version is target:
            return version.evolve(status="PUBLISHED", published_at=now, updated_at=now)
        if version.status == "PUBLISHED":
            return version.evolve(status="DEPRECATED", deprecated_at=now, updated_at=now)
        return version

    return template.evolve(versions=[advance(version) for version in template.versions], updated_at=now)


def archive_template(template: TemplateRecord, now: datetime) -> TemplateRecord:
    if template.status == "ARCHIVED":
        return template
    return template.evolve(status="ARCHIVED", archived_at=now, updated_at=now)
