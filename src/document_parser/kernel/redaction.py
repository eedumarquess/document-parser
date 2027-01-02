"""Redaction of sensitive data in logs, audit events, dead letters and previews."""

import re
from collections.abc import Mapping
from typing import Any

from .records import Metadata

REDACTED = "[REDACTED]"
REDACTED_BINARY = "[REDACTED_BINARY]"

_HARD_REDACT_KEYS = (
    "payload rawText rawPayload promptText responseText buffer binary content original originalBuffer"
)
_OPERATIONAL_KEYS = (
    "traceId actorId role jobId documentId attemptId resultId dlqEventId sourceJobId sourceResultId "
    "reprocessOfJobId outboxId ownerService flowType dispatchKind queueName status eventType aggregateType "
    "aggregateId requestedMode priority pipelineVersion outputVersion promptVersion modelVersion "
    "normalizationVersion fallbackReason artifactType pageNumber retryCount retryDelayMs retryAttempt "
    "attemptNumber confidence latencyMs totalLatencyMs fileSizeBytes pageCount mimeType forceReprocess "
    "reusedResult retrySourceAttemptId reasonCode errorCode hash warnings missingResources contextIssue "
    "mismatches rule expected actual publishAttempts availableAt leaseOwner leaseExpiresAt publishedAt "
    "createdAt updatedAt retentionUntil acceptedAt queuedAt startedAt finishedAt "
    "template templateId templateVersion pointKey jobIds"
)
_FREE_TEXT_KEYS = (
    "reason errorMessage lastError message description details note notes comment comments input output "
    "query text"
)


def _key_set(names: str) -> frozenset[str]:
    return frozenset(name.lower() for name in names.split())


_HARD_REDACT = _key_set(_HARD_REDACT_KEYS)
_OPERATIONAL = _key_set(_OPERATIONAL_KEYS)
_FREE_TEXT = _key_set(_FREE_TEXT_KEYS)

# Word boundaries and digits are ASCII on purpose: "ã11999998888" must still be masked.
_SPACE = r"[\s\u00a0\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]"
EMAIL = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.ASCII | re.IGNORECASE)
PHONE = re.compile(
    rf"\b(?:\+?55{_SPACE}*)?(?:\(?\d{{2}}\)?{_SPACE}*)?\d{{4,5}}-?\d{{4}}\b",
    re.ASCII,
)
CPF = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b", re.ASCII)
_CNPJ = re.compile(r"\b\d{2}\.?\d{3}\.?\d{3}\/?\d{4}-?\d{2}\b", re.ASCII)
_CEP = re.compile(r"\b\d{5}-?\d{3}\b", re.ASCII)
_TOKEN = re.compile(rf"\b(?:bearer{_SPACE}+)?[A-Za-z0-9_\-.]{{20,}}\b", re.ASCII)

_SEMANTIC_REPLACEMENTS = (
    (EMAIL, "[email]"),
    (PHONE, "[phone]"),
    (CPF, "[cpf]"),
    (_CNPJ, "[cnpj]"),
    (_CEP, "[cep]"),
    (_TOKEN, "[token]"),
)


def _last_key(key: str) -> str:
    """Rules look only at the last segment, so a dotted key counts by its suffix."""
    return key.rsplit(".", 1)[-1].lower()


def _is_operational(key: str) -> bool:
    return _last_key(key) in _OPERATIONAL


def _keeps_text(key: str) -> bool:
    return _is_operational(key) and _last_key(key) not in _FREE_TEXT


def mask_text(value: str) -> str:
    """Replaces e-mails, phones, CPF/CNPJ, CEP and tokens found in free text."""
    for pattern, replacement in _SEMANTIC_REPLACEMENTS:
        value = pattern.sub(replacement, value)
    return value


def redact(value: Mapping[str, Any]) -> Metadata:
    """Copy safe for logs: raw content is dropped and free text has personal data masked."""
    return {key: _redact_entry(key, item) for key, item in value.items()}


def _redact_entry(key: str, value: Any) -> Any:
    if _last_key(key) in _HARD_REDACT:
        return _collapse(value)
    return _redact_value(value, key)


def _redact_value(value: Any, key: str) -> Any:
    if isinstance(value, (bytes, bytearray)):
        return REDACTED_BINARY
    if isinstance(value, Mapping):
        return redact(value)
    if isinstance(value, (list, tuple)):
        return [_redact_value(item, key) for item in value]
    if isinstance(value, str) and not _keeps_text(key):
        return mask_text(value)
    return value


def sanitize_metadata(value: Mapping[str, Any]) -> Metadata:
    """Copy safe to store: only known operational keys keep their value."""
    return {key: _sanitize_entry(key, item) for key, item in value.items()}


def _sanitize_entry(key: str, value: Any) -> Any:
    if _last_key(key) in _HARD_REDACT or not _is_operational(key):
        return _collapse(value)
    return _sanitize_value(value, key)


def _sanitize_value(value: Any, key: str) -> Any:
    if isinstance(value, (bytes, bytearray)):
        return REDACTED_BINARY
    if isinstance(value, Mapping):
        return sanitize_metadata(value)
    if isinstance(value, (list, tuple)):
        return [_sanitize_value(item, key) for item in value]
    if isinstance(value, str) and not _keeps_text(key):
        return mask_text(value)
    return value


def _collapse(value: Any) -> str:
    return REDACTED_BINARY if isinstance(value, (bytes, bytearray)) else REDACTED
