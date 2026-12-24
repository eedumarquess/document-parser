"""Conversions between records, MongoDB documents and JSON.

Attributes are snake_case in Python and camelCase outside the process (HTTP, queue and
MongoDB). Optional fields without a value are left out instead of being written as null.
"""

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from enum import Enum
from typing import Any, Self

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class Record(BaseModel):
    """Immutable value stored in MongoDB or sent over HTTP/queue with camelCase keys."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        frozen=True,
        extra="ignore",
        protected_namespaces=(),
    )

    def evolve(self, **changes: Any) -> Self:
        return self.model_copy(update=changes)

    def to_document(self) -> dict[str, Any]:
        """camelCase dict for MongoDB: datetimes stay as datetimes, empty optionals are left out."""
        fields = type(self).model_fields
        return {
            field.alias or name: _to_plain(value)
            for name, field in fields.items()
            if (value := getattr(self, name)) is not None
        }


def _to_plain(value: Any) -> Any:
    if isinstance(value, Record):
        return value.to_document()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(key): _to_plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_plain(item) for item in value]
    return value


def utc_now() -> datetime:
    """Current time with millisecond precision, which is what MongoDB can store."""
    now = datetime.now(UTC)
    return now.replace(microsecond=now.microsecond // 1000 * 1000)


def iso(value: datetime) -> str:
    """ISO-8601 in UTC with milliseconds and a Z suffix, e.g. 2026-03-25T12:00:00.000Z."""
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def to_jsonable(value: Any) -> Any:
    plain = _to_plain(value)
    if isinstance(plain, datetime):
        return iso(plain)
    if isinstance(plain, float) and plain.is_integer():
        return int(plain)
    if isinstance(plain, dict):
        return {key: to_jsonable(item) for key, item in plain.items()}
    if isinstance(plain, list):
        return [to_jsonable(item) for item in plain]
    return plain


def to_json(value: Any, indent: int | None = None) -> str:
    separators = (",", ":") if indent is None else (",", ": ")
    return json.dumps(to_jsonable(value), ensure_ascii=False, separators=separators, indent=indent)


def without_none(values: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value is not None}
