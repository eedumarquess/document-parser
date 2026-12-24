"""Reversible masking: personal data is replaced before the text goes to an external LLM."""

import re
from collections.abc import Mapping
from dataclasses import dataclass

from ...kernel.redaction import CPF, EMAIL, PHONE

_CATEGORIES = (("email", EMAIL), ("cpf", CPF), ("phone", PHONE))


@dataclass(frozen=True, slots=True)
class MaskedText:
    text: str
    placeholders: dict[str, str]


def mask_for_llm(text: str) -> MaskedText:
    """Replaces each e-mail, CPF and phone by [email_1], [cpf_1], [phone_1]..."""
    placeholders: dict[str, str] = {}
    for category, pattern in _CATEGORIES:
        text = _mask(text, category, pattern, placeholders)
    return MaskedText(text, placeholders)


def _mask(text: str, category: str, pattern: re.Pattern[str], placeholders: dict[str, str]) -> str:
    count = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        placeholder = f"[{category}_{count}]"
        placeholders[placeholder] = match[0]
        return placeholder

    return pattern.sub(replace, text)


def restore_masked(text: str, placeholders: Mapping[str, str]) -> str:
    for placeholder, original in placeholders.items():
        text = text.replace(placeholder, original)
    return text
