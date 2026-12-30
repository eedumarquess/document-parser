"""What each document really says: the answer key, written by hand or by the generator of the documents."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..kernel.errors import ValidationError

_FILE_NAME = "arquivo"


@dataclass(frozen=True, slots=True)
class Answers:
    """Values of one document. Those inside a section are named "section.name"."""

    values: Mapping[str, Any]

    def find(self, name: str) -> list[Any]:
        """The answer called `name`, alone in a list, or nothing. The section is optional in the name."""
        if name in self.values:
            return [self.values[name]]
        found = [path for path in self.values if path.endswith(f".{name}")]
        if len(found) > 1:
            raise ValidationError(f"'{name}' aparece mais de uma vez no gabarito: {', '.join(found)}")
        return [self.values[path] for path in found]


def parse_answer_key(raw: object) -> dict[str, Answers]:
    """Reads a list with one object per document: `arquivo` and the answers, in sections or not."""
    if not isinstance(raw, list):
        raise ValidationError("O gabarito deve ser uma lista com um item por documento")
    answers: dict[str, Answers] = {}
    for index, item in enumerate(raw):
        name = item.get(_FILE_NAME) if isinstance(item, Mapping) else None
        if not isinstance(name, str) or not name:
            raise ValidationError(f"O item {index + 1} do gabarito não tem '{_FILE_NAME}'")
        if name in answers:
            raise ValidationError(f"'{name}' aparece mais de uma vez no gabarito")
        answers[name] = Answers(_flatten(item))
    return answers


def _flatten(section: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    values: dict[str, Any] = {}
    for name, value in section.items():
        if isinstance(value, Mapping):
            values |= _flatten(value, f"{prefix}{name}.")
        elif prefix or name != _FILE_NAME:
            values[f"{prefix}{name}"] = value
    return values


def as_texts(answer: object) -> Sequence[str]:
    """Nothing for an answer left blank on the paper: null, empty text or empty list."""
    items = answer if isinstance(answer, list) else [answer]
    return [text for item in items if item is not None and (text := str(item).strip())]
