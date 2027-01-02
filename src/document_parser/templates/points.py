"""Turns what the engines read into one answer per point of interest (ADR 0004).

A reading is CERTAIN only when nothing speaks against it. A doubt always says why.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from ..kernel.constants import PointReason
from ..kernel.records import PointReading, PointSummary, TemplateFieldValue
from .engines import EngineReading
from .field_extractor import extract_template_values, parse_field_value
from .template import FieldDefinition, QuestionDefinition, TemplateDefinition

REQUIRED_BLANK = "REQUIRED_BLANK"

# A year without the century, or digits with a space between them, may be another value.
_GUESSED = {"DATE": r"([0-9]{1,2}[/.-]){2}[0-9]{2}", "NUMBER": r".*\s.*"}


@dataclass(frozen=True, slots=True)
class PageText:
    number: int
    text: str
    confidence: float
    doubtful: bool
    """The OCR was unsure of many words of the page."""
    fits: bool = True
    """False when the page did not fit the template: nothing in it is read."""


def read_labelled_fields(
    pages: Sequence[PageText], definition: TemplateDefinition
) -> list[tuple[PointReading, PageText | None]]:
    """Fields without a position, in the form "Label: value", with the page of each one.

    The first page that has the label with a value wins.
    """
    found: dict[str, tuple[TemplateFieldValue, PageText]] = {}
    for page in sorted(pages, key=lambda page: not page.fits):  # a page that fits goes first
        for value in extract_template_values(page.text, definition).fields:
            if value.status != "MISSING":
                found.setdefault(value.key, (value, page))
    return [
        (_field_point(*found[field.key]), found[field.key][1])
        if field.key in found
        else (unread_point(field, PointReason.VALUE_NOT_FOUND), None)
        for field in definition.fields
        if field.position is None
    ]


def _field_point(field: TemplateFieldValue, page: PageText) -> PointReading:
    if not page.fits:
        return unread_point(field, PointReason.PAGE_NOT_ALIGNED)
    reason = None
    if field.status == "ILLEGIBLE":
        reason = PointReason.ILLEGIBLE
    elif field.status == "INVALID":
        reason = PointReason.INVALID_VALUE
    elif page.doubtful:
        reason = PointReason.LOW_CONFIDENCE
    return PointReading(
        key=field.key,
        label=field.label,
        kind="FIELD",
        required=field.required,
        status="CERTAIN" if reason is None else "UNREAD" if field.status == "ILLEGIBLE" else "DOUBTFUL",
        value=field.value,
        raw_value=field.raw_value,
        confidence=round(page.confidence, 2),
        engine="tesseract",
        warnings=[],
        reason=reason,
    )


def answer_field(field: FieldDefinition, engine: str, reading: EngineReading) -> PointReading:
    """Field read at its position. The type may refuse a text the engine was sure of."""
    text = " ".join(reading.value)
    if not text and reading.warnings:
        return unread_point(field, reading.warnings[0]).evolve(engine=engine)
    value = parse_field_value(field.type, text) if text else None
    reason = reading.warnings[0] if reading.warnings else None
    if text and value is None:
        reason = PointReason.INVALID_VALUE
    elif reason is None and field.type in _GUESSED and re.fullmatch(_GUESSED[field.type], text):
        reason = PointReason.LOW_CONFIDENCE
    return PointReading(
        key=field.key,
        label=field.label,
        kind="FIELD",
        required=field.required,
        status="CERTAIN" if reason is None else "DOUBTFUL",
        blank=not text,
        value=value,
        raw_value=text or None,
        confidence=reading.confidence,
        engine=engine,
        warnings=[*reading.warnings, *([REQUIRED_BLANK] if not text and field.required else [])],
        reason=reason,
    )


def answer_question(question: QuestionDefinition, engine: str, reading: EngineReading) -> PointReading:
    marked = reading.value
    reason = reading.warnings[0] if reading.warnings else None
    if reason is None and len(marked) > 1 and not question.multiple:
        reason = PointReason.MULTIPLE_MARKS
    blank = reason is None and not marked
    point = PointReading(
        key=question.key,
        label=question.label,
        kind="QUESTION",
        required=question.required,
        status="CERTAIN" if reason is None else "DOUBTFUL",
        blank=blank,
        confidence=reading.confidence,
        engine=engine,
        warnings=[*reading.warnings, *([REQUIRED_BLANK] if blank and question.required else [])],
        reason=reason,
    )
    if reason is not None:
        return point.evolve(candidates=marked or None)
    if blank:
        return point
    return point.evolve(value=marked if question.multiple else marked[0])


def unread_point(
    point: FieldDefinition | TemplateFieldValue | QuestionDefinition, reason: PointReason
) -> PointReading:
    return PointReading(
        key=point.key,
        label=point.label,
        kind="QUESTION" if isinstance(point, QuestionDefinition) else "FIELD",
        required=point.required,
        status="UNREAD",
        warnings=[],
        reason=reason,
    )


def summarize(points: Sequence[PointReading]) -> PointSummary:
    statuses = [point.status for point in points]
    return PointSummary(
        total=len(points),
        certain=statuses.count("CERTAIN"),
        doubtful=statuses.count("DOUBTFUL"),
        unread=statuses.count("UNREAD"),
    )


def missing_required(points: Sequence[PointReading]) -> list[str]:
    """Required points without any answer, not even a doubtful one."""
    return [point.key for point in points if point.required and point.value is None and not point.candidates]
