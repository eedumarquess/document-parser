"""Deterministic stand-in for an LLM: the default when no provider is configured."""

import re

from ..extraction.fallback import unavailable_response
from ..extraction.model import LlmRequest, LlmResponse
from ..extraction.text import CHECKED, ILLEGIBLE, UNCHECKED
from .recovered_text import normalize_recovered_text

_UNAVAILABLE = "[[LLM_UNAVAILABLE]]"


class LocalHeuristicLlm:
    model_version = "local-heuristic-v1"

    async def extract_targets(self, requests: list[LlmRequest]) -> list[LlmResponse]:
        return [_resolve(request) for request in requests]


def _resolve(request: LlmRequest) -> LlmResponse:
    text = request.masked_text
    if _UNAVAILABLE in text or _UNAVAILABLE in request.prompt:
        return unavailable_response(request.target_id)
    if request.target_type == "FIELD":
        text = text.partition(":")[2] if ":" in text else text
    else:
        text = re.sub(r"\[\[(?:OCR_EMPTY|LOW_CONFIDENCE)\]\]", " ", text)
        text = re.sub(r"checkbox:([^:]+):checked", rf"\1: {CHECKED}", text, flags=re.IGNORECASE)
        text = re.sub(r"checkbox:([^:]+):unchecked", rf"\1: {UNCHECKED}", text, flags=re.IGNORECASE)
    resolved = normalize_recovered_text(text)
    return LlmResponse(request.target_id, resolved or ILLEGIBLE, resolved)
