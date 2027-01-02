"""Checks the engines a template asks for. Names and parameters are a closed list.

The parameters of Tesseract reach an external program, so nothing free-form goes through here.
"""

import unicodedata
from collections.abc import Collection, Mapping
from typing import Any, get_args

from ..kernel.errors import ValidationError
from .engines import EngineCall, InkCall, InkParams, TesseractCall, TesseractLanguage, TesseractParams

_INK_RANGES = {"threshold": (0.01, 0.5), "around": (0, 0.5)}
_TESSERACT_PARAMS = ("language", "singleLine", "allowedCharacters")
_LANGUAGES: tuple[str, ...] = get_args(TesseractLanguage.__value__)
_MAX_CHARACTERS = 200


def is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def parse_engine_calls(raw: object, path: str, engines: Collection[str]) -> list[EngineCall]:
    """One engine, of the ones that can read this kind of point."""
    if not isinstance(raw, list) or len(raw) != 1:
        raise ValidationError(f"{path} must be a list with one engine", {"field": path})
    path = f"{path}[0]"
    call: Mapping[str, Any] = raw[0] if isinstance(raw[0], Mapping) else {}
    engine = call.get("engine")
    if engine not in engines:
        raise ValidationError(f"{path}.engine must be {' or '.join(engines)}", {"field": f"{path}.engine"})
    params = call.get("params")
    if params is None:
        params = {}
    path = f"{path}.params"
    if not isinstance(params, Mapping):
        raise ValidationError(f"{path} must be an object", {"field": path})
    if engine == "ink":
        return [InkCall(params=_parse_ink_params(params, path))]
    return [TesseractCall(params=_parse_tesseract_params(params, path))]


def _parse_ink_params(raw: Mapping[str, Any], path: str) -> InkParams:
    _refuse_unknown(raw, _INK_RANGES, "ink", path)
    for name, value in raw.items():
        lowest, highest = _INK_RANGES[name]
        if not is_number(value) or not lowest <= value <= highest:
            raise ValidationError(
                f"{path}.{name} must be a number between {lowest} and {highest}", {"field": f"{path}.{name}"}
            )
    return InkParams(**raw)


def _parse_tesseract_params(raw: Mapping[str, Any], path: str) -> TesseractParams:
    _refuse_unknown(raw, _TESSERACT_PARAMS, "tesseract", path)
    params: dict[str, Any] = {}
    if "language" in raw:
        if raw["language"] not in _LANGUAGES:
            raise ValidationError(
                f"{path}.language must be {' or '.join(_LANGUAGES)}", {"field": f"{path}.language"}
            )
        params["language"] = raw["language"]
    if "singleLine" in raw:
        if not isinstance(raw["singleLine"], bool):
            raise ValidationError(f"{path}.singleLine must be true or false", {"field": f"{path}.singleLine"})
        params["single_line"] = raw["singleLine"]
    if "allowedCharacters" in raw:
        params["allowed_characters"] = _parse_characters(
            raw["allowedCharacters"], f"{path}.allowedCharacters"
        )
    return TesseractParams(**params)


def _parse_characters(raw: object, path: str) -> str:
    """Visible characters only: a line break would add another setting to the file Tesseract reads."""
    characters = unicodedata.normalize("NFC", raw) if isinstance(raw, str) else ""
    if not 1 <= len(characters) <= _MAX_CHARACTERS or not all(
        character.isprintable() and not character.isspace() for character in characters
    ):
        raise ValidationError(
            f"{path} must have from 1 to {_MAX_CHARACTERS} visible characters, without spaces",
            {"field": path},
        )
    return characters


def _refuse_unknown(raw: Mapping[str, Any], known: Collection[str], engine: str, path: str) -> None:
    if unknown := [name for name in raw if name not in known]:
        raise ValidationError(
            f"{path}.{unknown[0]} is not a parameter of {engine}", {"field": f"{path}.{unknown[0]}"}
        )
