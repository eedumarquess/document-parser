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
    expected: str
    read: str


def planned_engine(point: Point) -> str:
    """Fields are found in the text of the OCR."""
    return point.read[0].engine if isinstance(point, QuestionDefinition) else "tesseract"


def compare(document: str, point: Point, answer: object, reading: PointReading | None) -> ComparedPoint:
    """Without a reading, the document failed before any point was read."""
    engine = None if reading is None else reading.engine
    return ComparedPoint(
        document=document,
        key=point.key,
        engine=engine or planned_engine(point),
        outcome=_outcome(point, answer, reading),
        expected=_show(as_texts(answer)),
        read=_show(as_texts(None if reading is None else reading.value)),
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
    texts = as_texts(value)
    if isinstance(point, QuestionDefinition):
        return frozenset(fold_for_matching(text) for text in texts)
    if isinstance(value, (int, float)) and point.type == "NUMBER":
        return value
    text = unicodedata.normalize("NFC", " ".join(" ".join(texts).split()))
    parsed = parse_field_value(point.type, text)
    return text if parsed is None else parsed


def unexpected_answer(point: Point, answer: object) -> str | None:
    """Why the reading can never match this answer, which is a mistake in the key or in the template."""
    texts = as_texts(answer)
    if isinstance(point, QuestionDefinition):
        options = {fold_for_matching(option.value) for option in point.options}
        unknown = [text for text in texts if fold_for_matching(text) not in options]
        return f"{_show(unknown)} não é opção da pergunta no template" if unknown else None
    if not texts or isinstance(answer, (int, float)) or parse_field_value(point.type, texts[0]) is not None:
        return None
    return f"{_show(texts)} não é {'uma data' if point.type == 'DATE' else 'um número'}"


def _show(texts: Iterable[str]) -> str:
    return ", ".join(texts) or "em branco"
