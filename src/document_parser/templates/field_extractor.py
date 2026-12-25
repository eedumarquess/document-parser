"""Reads the fields and checkboxes of a matched template from the consolidated document text."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Literal

from ..kernel.records import TemplateCheckboxValue, TemplateFieldValue
from .template import CheckboxDefinition, FieldDefinition, TemplateDefinition
from .text_folding import FoldedText, fold_with_index, phrase_pattern

_ILLEGIBLE_MARKER = "[ilegivel]"
_HANDWRITTEN_MARKER = "[manuscrito]"
_CHECKBOX_STATUS: dict[str, Literal["CHECKED", "UNCHECKED", "ILLEGIBLE"]] = {
    "marcado": "CHECKED",
    "desmarcado": "UNCHECKED",
    "ilegivel": "ILLEGIBLE",
}


@dataclass(frozen=True, slots=True)
class ExtractedValues:
    fields: list[TemplateFieldValue]
    checkboxes: list[TemplateCheckboxValue]
    missing_required: list[str]
    """Keys of required fields/checkboxes that are missing, illegible or invalid."""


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

    value: str | int | float | None = raw
    if field.type == "DATE":
        value = _parse_date(raw)
    elif field.type == "NUMBER":
        value = _parse_number(raw)
    return missing.evolve(
        status="INVALID" if value is None else "FOUND", value=value, raw_value=raw, handwritten=handwritten
    )


def _extract_checkbox(text: FoldedText, checkbox: CheckboxDefinition) -> TemplateCheckboxValue:
    match = re.search(
        rf"{_any_label(checkbox.labels)}[ \t]*:[ \t]*\[(marcado|desmarcado|ilegivel)\]", text.folded
    )
    return TemplateCheckboxValue(
        key=checkbox.key,
        label=checkbox.label,
        required=checkbox.required,
        status="MISSING" if match is None else _CHECKBOX_STATUS[match[1]],
    )


def extract_template_values(text: str, definition: TemplateDefinition) -> ExtractedValues:
    folded = fold_with_index(text)
    all_labels = [label for item in (*definition.fields, *definition.checkboxes) for label in item.labels]
    fields = [_extract_field(folded, field, all_labels) for field in definition.fields]
    checkboxes = [_extract_checkbox(folded, checkbox) for checkbox in definition.checkboxes]
    return ExtractedValues(
        fields=fields,
        checkboxes=checkboxes,
        missing_required=[
            *(field.key for field in fields if field.required and field.status != "FOUND"),
            *(box.key for box in checkboxes if box.required and box.status in ("MISSING", "ILLEGIBLE")),
        ],
    )
