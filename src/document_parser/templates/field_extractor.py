"""Reads the fields of a template from the document text, in the form "Label: value"."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from ..kernel.records import TemplateFieldValue
from .template import FieldDefinition, TemplateDefinition, TemplateFieldType
from .text_folding import FoldedText, fold_with_index, phrase_pattern

_ILLEGIBLE_MARKER = "[ilegivel]"
_HANDWRITTEN_MARKER = "[manuscrito]"


@dataclass(frozen=True, slots=True)
class ExtractedValues:
    fields: list[TemplateFieldValue]
    missing_required: list[str]
    """Keys of required fields that are missing, illegible or invalid."""


def _any_label(labels: Iterable[str]) -> str:
    return f"(?:{'|'.join(phrase_pattern(label) for label in labels)})"


def _label_regex(labels: Iterable[str]) -> re.Pattern[str]:
    """ "Label:" (or "Label -") followed by optional spaces, whole words, in folded text."""
    return re.compile(rf"{_any_label(labels)}[ \t]*[:\-][ \t]*")


def _parse_date(raw: str) -> str | None:
    if iso := re.fullmatch(r"([0-9]{4})-([0-9]{2})-([0-9]{2})", raw):
        year, month, day = (int(part) for part in iso.groups())
    elif br := re.fullmatch(r"([0-9]{1,2})[/.-]([0-9]{1,2})[/.-]([0-9]{4}|[0-9]{2})", raw):
        day, month, year = (int(part) for part in br.groups())
        if len(br[3]) == 2:
            year += 2000
    else:
        return None
    try:
        return date(year, month, day).isoformat() if year >= 100 else None
    except ValueError:
        return None


def _parse_number(raw: str) -> int | float | None:
    """Accepts pt-BR (1.072,50) and plain (72.5) numbers."""
    compact = re.sub(r"\s+", "", raw)
    if re.fullmatch(r"-?[0-9]{1,3}(\.[0-9]{3})+(,[0-9]+)?", compact):
        normalized = compact.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?[0-9]+([.,][0-9]+)?", compact):
        normalized = compact.replace(",", ".")
    else:
        return None
    return float(normalized) if "." in normalized else int(normalized)


def parse_field_value(field_type: TemplateFieldType, raw: str) -> str | int | float | None:
    """The value in the format of the type, or None when the text is not a date or a number."""
    if field_type == "DATE":
        return _parse_date(raw)
    if field_type == "NUMBER":
        return _parse_number(raw)
    return raw


def _extract_field(text: FoldedText, field: FieldDefinition, all_labels: list[str]) -> TemplateFieldValue:
    missing = TemplateFieldValue(
        key=field.key,
        label=field.label,
        type=field.type,
        required=field.required,
        status="MISSING",
        handwritten=False,
    )
    label = _label_regex(field.labels).search(text.folded)
    if label is None:
        return missing

    # The value ends at the line break or at the next label, whichever comes first.
    line_end = text.folded.find("\n", label.end())
    value_end = len(text.folded) if line_end == -1 else line_end
    others = [other for other in all_labels if other not in field.labels]
    if others and (next_label := _label_regex(others).search(text.folded, label.end())):
        value_end = min(value_end, next_label.start())

    raw = re.sub(r"[;,]+$", "", text.slice_original(label.end(), value_end).strip()).strip()
    if not raw:
        return missing
    if _ILLEGIBLE_MARKER in raw.lower():
        return missing.evolve(status="ILLEGIBLE", raw_value=raw)
    handwritten = raw.lower().startswith(_HANDWRITTEN_MARKER)
    if handwritten:
        raw = raw[len(_HANDWRITTEN_MARKER) :].strip()

    value = parse_field_value(field.type, raw)
    return missing.evolve(
        status="INVALID" if value is None else "FOUND", value=value, raw_value=raw, handwritten=handwritten
    )


def extract_template_values(text: str, definition: TemplateDefinition) -> ExtractedValues:
    folded = fold_with_index(text)
    all_labels = [label for field in definition.fields for label in field.labels]
    fields = [_extract_field(folded, field, all_labels) for field in definition.fields]
    return ExtractedValues(
        fields=fields,
        missing_required=[field.key for field in fields if field.required and field.status != "FOUND"],
    )
