"""Template aggregate: versions move DRAFT -> PUBLISHED -> DEPRECATED, one of each at most."""

import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Literal, cast, get_args

from pydantic import Field

from ..kernel.constants import MAX_PAGES
from ..kernel.errors import ConflictError, ValidationError
from ..kernel.serialization import Record, without_none
from .engine_calls import is_number as _is_number
from .engine_calls import parse_engine_calls
from .engines import AlignParams, AlignStage, AnchorDefinition, EngineCall, InkCall, StageCall, TesseractCall
from .stages import (
    MAX_STAGES,
    PagePreparation,
    assert_possible_order,
    check_stage_call,
    parse_simple_stage,
    prepare_pages,
)
from .text_folding import only_letters

type TemplateStatus = Literal["ACTIVE", "ARCHIVED"]
type TemplateVersionStatus = Literal["DRAFT", "PUBLISHED", "DEPRECATED"]
type TemplateFieldType = Literal["TEXT", "DATE", "NUMBER"]

TEMPLATE_STATUSES: tuple[str, ...] = get_args(TemplateStatus.__value__)
TEMPLATE_FIELD_TYPES: tuple[str, ...] = get_args(TemplateFieldType.__value__)

_MAX_NAME_LENGTH = 120
_MAX_TEXT_LENGTH = 500
_MAX_ITEMS = 100
_MIN_OPTIONS = 2  # every option marked is a doubt, so a single one could never be answered
_MIN_BOX_SIDE = 0.004  # a few pixels: anything smaller is a typing mistake
_MIN_ANCHOR_LETTERS = 3
_LOWEST_MIN_ANCHORS = 4  # two labels always fit perfectly, and three still fit by chance
_KEY_PATTERN = "^[a-z][a-z0-9_]{0,63}$"


class MatchingRules(Record):
    required_anchors: list[str]
    """Every anchor must appear in the document text."""
    optional_anchors: list[str]
    """Each anchor found adds to the score (found / total)."""
    min_score: float
    """Minimum score (0..1) for the template to be eligible."""


class Position(Record):
    page: int
    box: tuple[float, float, float, float]
    """Left, top, right and bottom, as a fraction of the page."""


class FieldDefinition(Record):
    key: str
    label: str
    aliases: list[str] = Field(default_factory=list)
    type: TemplateFieldType
    required: bool
    position: Position | None = None
    """Where the value is written. Without it, the value is found in the text, after the label."""
    read: list[EngineCall] | None = None
    """None for the default of the template."""

    @property
    def labels(self) -> list[str]:
        return [self.label, *self.aliases]

    @property
    def positions(self) -> list[tuple[str, Position]]:
        """Nothing when the value is found by the label."""
        return [] if self.position is None else [(self.key, self.position)]


class OptionDefinition(Record):
    value: str
    position: Position


class QuestionDefinition(Record):
    """Answered by marking options. The answer belongs to the question, not to each square."""

    key: str
    label: str
    required: bool
    multiple: bool = False
    """Accepts more than one option."""
    read: list[EngineCall] | None = None
    """None for the default of the template."""
    options: list[OptionDefinition]

    @property
    def positions(self) -> list[tuple[str, Position]]:
        """Each option, with its place."""
        return [(option.value, option.position) for option in self.options]


type PointDefinition = FieldDefinition | QuestionDefinition


class TemplateDefinition(Record):
    matching_rules: MatchingRules
    stages: list[StageCall] = Field(default_factory=list)
    default_read: list[EngineCall] = Field(default_factory=list)
    """For the points without an engine of their own, when it can read them."""
    fields: list[FieldDefinition]
    questions: list[QuestionDefinition] = Field(default_factory=list)

    @property
    def points(self) -> list[PointDefinition]:
        return [*self.fields, *self.questions]

    @property
    def has_points(self) -> bool:
        return bool(self.fields or self.questions)

    @property
    def preparation(self) -> PagePreparation:
        return prepare_pages(self.stages)

    @property
    def alignment(self) -> AlignParams | None:
        return self.preparation.alignment

    def engine_for(self, point: PointDefinition) -> EngineCall:
        """The engine of the point, the default of the template, or the usual one for that kind of point.

        An engine reads either text or marks, so a default never applies to the other kind.
        """
        usual = InkCall if isinstance(point, QuestionDefinition) else TesseractCall
        calls = point.read or [call for call in self.default_read if isinstance(call, usual)]
        return calls[0] if calls else usual()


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
    raw_questions = source.get("questions") or []
    if source.get("checkboxes"):
        raise ValidationError("checkboxes were replaced by questions", {"field": "checkboxes"})
    matching_rules = _parse_matching_rules(_mapping(source.get("matchingRules")))
    if (
        not isinstance(raw_fields, list)
        or not isinstance(raw_questions, list)
        or len(raw_fields) + len(raw_questions) > _MAX_ITEMS
    ):
        raise ValidationError(f"fields and questions must be lists with at most {_MAX_ITEMS} items in total")

    used_keys: set[str] = set()
    fields = [_parse_field(item, f"fields[{index}]", used_keys) for index, item in enumerate(raw_fields)]
    questions = [
        _parse_question(item, f"questions[{index}]", used_keys) for index, item in enumerate(raw_questions)
    ]
    stages = _parse_stages(source.get("stages") or [])
    definition = TemplateDefinition(
        matching_rules=matching_rules,
        stages=stages,
        default_read=_parse_read(source, "defaultRead", ("tesseract", "ink")) or [],
        fields=fields,
        questions=questions,
    )
    _assert_anchors_cover_the_pages(definition)
    return definition


def _parse_stages(raw: object) -> list[StageCall]:
    """The ones left out stay out of the template: the default order is not written in it."""
    if not isinstance(raw, list) or len(raw) > MAX_STAGES:
        raise ValidationError(f"stages must be a list with at most {MAX_STAGES} stages", {"field": "stages"})
    stages: list[StageCall] = []
    for index, item in enumerate(raw):
        stage, path = _mapping(item), f"stages[{index}]"
        name = check_stage_call(stage, path)
        if name == "align":
            stages.append(_parse_align_stage(stage.get("params"), f"{path}.params"))
        else:
            stages.append(parse_simple_stage(name, stage.get("params"), f"{path}.params"))
    assert_possible_order([stage.stage for stage in stages])
    return stages


def _parse_align_stage(params: object, path: str) -> AlignStage:
    if not isinstance(params, Mapping):
        raise ValidationError(f"{path} must be an object with the anchors", {"field": path})
    if unknown := [name for name in params if name not in ("minAnchors", "anchors")]:
        raise ValidationError(
            f"{path}.{unknown[0]} is not a parameter of anchor-alignment", {"field": f"{path}.{unknown[0]}"}
        )
    anchors = _parse_anchors(params.get("anchors"), f"{path}.anchors")
    if "minAnchors" not in params:
        return AlignStage(params=AlignParams(anchors=anchors))
    minimum = params["minAnchors"]
    if (
        isinstance(minimum, bool)
        or not isinstance(minimum, int)
        or not _LOWEST_MIN_ANCHORS <= minimum <= _MAX_ITEMS
    ):
        raise ValidationError(
            f"{path}.minAnchors must be between {_LOWEST_MIN_ANCHORS} and {_MAX_ITEMS}",
            {"field": f"{path}.minAnchors"},
        )
    return AlignStage(params=AlignParams(min_anchors=minimum, anchors=anchors))


def _parse_anchors(raw: object, path: str) -> list[AnchorDefinition]:
    if not isinstance(raw, list) or not 1 <= len(raw) <= _MAX_ITEMS * MAX_PAGES:
        raise ValidationError(f"{path} must be a list with up to {_MAX_ITEMS} labels a page", {"field": path})
    anchors: list[AnchorDefinition] = []
    for index, raw_anchor in enumerate(raw):
        item, item_path = _mapping(raw_anchor), f"{path}[{index}]"
        text = _require_text(item.get("text"), f"{item_path}.text")
        if len(only_letters(text)) < _MIN_ANCHOR_LETTERS:
            raise ValidationError(
                f"Anchor '{text}': {item_path}.text must have at least {_MIN_ANCHOR_LETTERS} "
                "letters or numbers",
                {"field": f"{item_path}.text"},
            )
        at = item.get("at")
        if (
            not isinstance(at, list)
            or len(at) != 2
            or not all(_is_number(value) and 0 <= value <= 1 for value in at)
        ):
            raise ValidationError(
                f"Anchor '{text}': {item_path}.at must have two numbers from 0 to 1: the center of the "
                "label, from the left and from the top",
                {"field": f"{item_path}.at"},
            )
        anchor = AnchorDefinition(
            text=text, page=_parse_page(item.get("page"), f"{item_path}.page"), at=(at[0], at[1])
        )
        if any((anchor.page, anchor.at) == (other.page, other.at) for other in anchors):
            raise ValidationError(
                f"Anchor '{text}': another anchor is in the same place", {"field": f"{item_path}.at"}
            )
        anchors.append(anchor)
    return anchors


def _assert_anchors_cover_the_pages(definition: TemplateDefinition) -> None:
    """A page that can never fit would never be read, and the template would look right."""
    alignment = definition.alignment
    if alignment is None:
        return
    index = next(index for index, stage in enumerate(definition.stages) if stage.stage == "align")
    path = f"stages[{index}].params.anchors"
    anchored = [anchor.page for anchor in alignment.anchors]
    read = [position.page for point in definition.points for _, position in point.positions]
    for page in sorted({*anchored, *read}):
        if anchored.count(page) > _MAX_ITEMS:
            raise ValidationError(
                f"Page {page} has more than {_MAX_ITEMS} anchors",
                {"field": path, "page": page},
            )
        if anchored.count(page) < alignment.min_anchors:
            raise ValidationError(
                f"Page {page} has {anchored.count(page)} anchors and needs at least {alignment.min_anchors}",
                {"field": path, "page": page},
            )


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
        "required": item.get("required") is True,
    }


def _parse_field(raw: object, path: str, used_keys: set[str]) -> FieldDefinition:
    item = _mapping(raw)
    field_type = _parse_field_type(item, f"{path}.type")
    aliases = _text_list(item.get("aliases", []), f"{path}.aliases")
    field = FieldDefinition(type=field_type, aliases=aliases, **_parse_item(item, path, used_keys))
    try:
        if item.get("position") is not None:
            field = field.evolve(position=_parse_position(item["position"], f"{path}.position"))
        elif item.get("read") is not None:
            raise ValidationError(
                f"{path}.read needs a position: without one, the value is found by its label",
                {"field": f"{path}.read"},
            )
        return field.evolve(read=_parse_read(item, f"{path}.read", ("tesseract",)))
    except ValidationError as error:
        raise ValidationError(
            f"Field '{field.key}': {error}", {**(error.metadata or {}), "key": field.key}
        ) from error


def _parse_read(item: Mapping[str, Any], path: str, engines: tuple[str, ...]) -> list[EngineCall] | None:
    raw = item.get(path.rpartition(".")[2])
    return None if raw is None else parse_engine_calls(raw, path, engines)


def _parse_question(raw: object, path: str, used_keys: set[str]) -> QuestionDefinition:
    item = _mapping(raw)
    identity = _parse_item(item, path, used_keys)
    try:
        return QuestionDefinition(
            **identity,
            multiple=_parse_flag(item.get("multiple", False), f"{path}.multiple"),
            read=_parse_read(item, f"{path}.read", ("ink",)),
            options=_parse_options(item.get("options"), f"{path}.options"),
        )
    except ValidationError as error:
        # A form has dozens of questions: the key is easier to find than the index.
        key = identity["key"]
        raise ValidationError(f"Question '{key}': {error}", {**(error.metadata or {}), "key": key}) from error


def _parse_flag(raw: object, path: str) -> bool:
    if not isinstance(raw, bool):
        raise ValidationError(f"{path} must be true or false", {"field": path})
    return raw


def _parse_options(raw: object, path: str) -> list[OptionDefinition]:
    if not isinstance(raw, list) or not _MIN_OPTIONS <= len(raw) <= _MAX_ITEMS:
        raise ValidationError(
            f"{path} must be a list with {_MIN_OPTIONS} to {_MAX_ITEMS} options", {"field": path}
        )
    options = [
        OptionDefinition(
            value=_require_text(_mapping(item).get("value"), f"{path}[{index}].value"),
            position=_parse_position(_mapping(item).get("position"), f"{path}[{index}].position"),
        )
        for index, item in enumerate(raw)
    ]
    values = [option.value for option in options]
    for index, value in enumerate(values):
        if value in values[:index]:
            raise ValidationError(f"Duplicate option '{value}'", {"field": f"{path}[{index}].value"})
    return options


def _parse_position(raw: object, path: str) -> Position:
    position = _mapping(raw)
    page = _parse_page(position.get("page"), f"{path}.page")
    box = position.get("box")
    if not isinstance(box, list) or len(box) != 4 or not all(_is_number(side) for side in box):
        raise ValidationError(
            f"{path}.box must have four numbers: left, top, right and bottom", {"field": f"{path}.box"}
        )
    left, top, right, bottom = box
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        raise ValidationError(
            f"{path}.box must be a fraction of the page, from 0 to 1, with left before right "
            "and top before bottom",
            {"field": f"{path}.box"},
        )
    if min(right - left, bottom - top) < _MIN_BOX_SIDE:
        raise ValidationError(f"{path}.box is too small to be read", {"field": f"{path}.box"})
    return Position(page=page, box=(left, top, right, bottom))


def _parse_page(raw: object, path: str) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= MAX_PAGES:
        raise ValidationError(f"{path} must be between 1 and {MAX_PAGES}", {"field": path})
    return raw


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
    content = {name: getattr(definition, name) for name in TemplateDefinition.model_fields}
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
    if not target.has_points:
        raise ValidationError(
            "A published version needs at least one field or question", {"version": version_number}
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
