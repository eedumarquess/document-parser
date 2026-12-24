"""Safe view of an artifact: a short masked preview, never the raw OCR, prompt or response."""

import re

from ..kernel.constants import ArtifactType
from ..kernel.records import Metadata
from ..kernel.redaction import mask_text, sanitize_metadata
from ..kernel.serialization import to_json
from ..processing.models import ArtifactRecord
from .responses import Artifact

_MAX_LENGTH = 240
_PREVIEW_KEYS: dict[str, tuple[str, ...]] = {
    ArtifactType.OCR_JSON: ("rawText", "rawPayload"),
    ArtifactType.MASKED_TEXT: ("maskedText",),
    ArtifactType.LLM_PROMPT: ("promptText",),
    ArtifactType.LLM_RESPONSE: ("resolvedText", "responseText"),
}
"""Metadata keys with the content of each artifact type, in order of preference."""
_RAW_KEYS = {key for keys in _PREVIEW_KEYS.values() for key in keys}

_CONTROL_CHARACTERS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_PDF_BINARY = re.compile(r"%pdf-|flatedecode", re.IGNORECASE)
_PDF_STRUCTURE = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"/type\s*/page\b",
        r"\b\d+\s+\d+\s+obj\b",
        r"\bendobj\b",
        r"(^|[\r\n])\s*xref(\s|$)",
        r"\bendstream\b",
        r"\bstream\b[\s\S]{0,200}\b(?:endobj|endstream)\b",
    )
]


def describe_artifact(artifact: ArtifactRecord) -> Artifact:
    stored = artifact.metadata or {}
    metadata = {key: value for key, value in stored.items() if key not in _RAW_KEYS}
    safe = artifact.evolve(metadata=sanitize_metadata(metadata) if metadata else None)
    return Artifact.of(safe).evolve(preview_text=_preview(artifact.artifact_type, stored))


def _preview(artifact_type: str, metadata: Metadata) -> str | None:
    keys = _PREVIEW_KEYS.get(artifact_type, ())
    content = next((metadata[key] for key in keys if metadata.get(key) is not None), None)
    if content is None:
        return None
    text = content if isinstance(content, str) else to_json(content)
    if artifact_type == ArtifactType.OCR_JSON and not _is_readable(text):
        return None
    preview = " ".join(mask_text(text).split())
    if len(preview) > _MAX_LENGTH:
        return f"{preview[: _MAX_LENGTH - 3]}..."
    return preview or None


def _is_readable(text: str) -> bool:
    """OCR of a broken PDF can bring back its bytes instead of the text of the page."""
    if _CONTROL_CHARACTERS.search(text) or _PDF_BINARY.search(text):
        return False
    return sum(pattern.search(text) is not None for pattern in _PDF_STRUCTURE) < 2
