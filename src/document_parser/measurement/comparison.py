"""Compares what was read in each point of interest with the answer key."""

import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from ..kernel.records import PointReading
from ..templates.field_extractor import parse_field_value
from ..templates.template import FieldDefinition, QuestionDefinition
from ..templates.text_folding import fold_for_matching
from .answer_key import as_texts

type Point = FieldDefinition | QuestionDefinition


class Outcome(StrEnum):
    RIGHT = "RIGHT"
    DOUBTFUL = "DOUBTFUL"
    UNREAD = "UNREAD"
    WRONG_WITHOUT_WARNING = "WRONG_WITHOUT_WARNING"
    """The system vouched for a wrong value: the only error nobody would check."""


@dataclass(frozen=True, slots=True)
class ComparedPoint:
    document: str
    key: str
    engine: str
    outcome: Outcome
    answer: str
    read: str
    warnings: tuple[str, ...] = ()


def planned_engine(point: Point) -> str:
    """Of a point that was not read. Until a point has more than one engine, its kind tells which."""
    return "ink" if isinstance(point, QuestionDefinition) else "tesseract"


def compare(document: str, point: Point, answer: object, reading: PointReading | None) -> ComparedPoint:
    """Without a reading, the document failed before any point was read."""
    engine = None if reading is None else reading.engine
    return ComparedPoint(
        document=document,
        key=point.key,
        engine=engine or planned_engine(point),
        outcome=_outcome(point, answer, reading),
        answer=_show(as_texts(answer)),
        read=_show(as_texts(None if reading is None else reading.value)),
        warnings=() if reading is None else tuple(reading.warnings),
    )


def _outcome(point: Point, answer: object, reading: PointReading | None) -> Outcome:
    if reading is None or reading.status == "UNREAD":
        return Outcome.UNREAD
    if reading.status == "DOUBTFUL":
        return Outcome.DOUBTFUL
    if _comparable(point, answer) == _comparable(point, reading.value):
        return Outcome.RIGHT
    return Outcome.WRONG_WITHOUT_WARNING


def _comparable(point: Point, value: object) -> object:
    if isinstance(point, QuestionDefinition):
        return frozenset(fold_for_matching(text) for text in as_texts(value))
    parsed = _field_value(point, value)
    return _one_text(value) if parsed is None else parsed


def _field_value(field: FieldDefinition, value: object) -> str | int | float | None:
    """None when the value is not of the type of the field."""
    if isinstance(value, (int, float)) and field.type == "NUMBER":
        return value
    return parse_field_value(field.type, _one_text(value))


def _one_text(value: object) -> str:
    return unicodedata.normalize("NFC", " ".join(" ".join(as_texts(value)).split()))


def unexpected_answer(point: Point, answer: object) -> str | None:
    """Why the reading can never match this answer, which is a mistake in the key or in the template."""
    texts = as_texts(answer)
    if isinstance(point, QuestionDefinition):
        options = {fold_for_matching(option.value) for option in point.options}
        unknown = [text for text in texts if fold_for_matching(text) not in options]
        return f"{_show(unknown)} não é opção da pergunta no template" if unknown else None
    if not texts or _field_value(point, answer) is not None:
        return None
    return f"{_show(texts)} não é {'uma data' if point.type == 'DATE' else 'um número'}"


def _show(texts: Iterable[str]) -> str:
    return ", ".join(texts) or "em branco"
