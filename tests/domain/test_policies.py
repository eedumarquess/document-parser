"""Retention, redaction, audit and serialization rules."""

from datetime import timedelta

import pytest

from document_parser.infrastructure.memory_repositories import InMemoryAuditRepository
from document_parser.kernel import retention
from document_parser.kernel.audit import AuditRecorder
from document_parser.kernel.constants import ArtifactType
from document_parser.kernel.redaction import mask_text, redact, sanitize_metadata
from document_parser.kernel.serialization import to_json

from ..support import NOW, OWNER, IncrementalIds, build_attempt


def test_retention_windows() -> None:
    assert retention.original_retention_until(NOW) == NOW + timedelta(days=30)
    assert retention.telemetry_retention_until(NOW) == NOW + timedelta(days=30)
    assert retention.result_retention_until(NOW) == NOW + timedelta(days=90)
    assert retention.audit_retention_until(NOW) == NOW + timedelta(days=180)
    assert retention.dead_letter_retention_until(NOW) == NOW + timedelta(days=180)
    assert retention.outbox_retention_until(NOW) == NOW + timedelta(days=7)
    assert retention.artifact_retention_until(ArtifactType.OCR_JSON, NOW) == NOW + timedelta(days=90)
    assert retention.artifact_retention_until(ArtifactType.RENDERED_IMAGE, NOW) == NOW + timedelta(days=30)


def test_redacts_raw_content_at_any_depth() -> None:
    value = {
        "traceId": "trace-1",
        "payload": "texto completo",
        "nested": {
            "rawPayload": {"content": "segredo"},
            "promptText": "prompt",
            "child": {"responseText": "response"},
        },
        "buffer": b"secret",
        "safe": "ok",
    }
    assert redact(value) == {
        "traceId": "trace-1",
        "payload": "[REDACTED]",
        "nested": {
            "rawPayload": "[REDACTED]",
            "promptText": "[REDACTED]",
            "child": {"responseText": "[REDACTED]"},
        },
        "buffer": "[REDACTED_BINARY]",
        "safe": "ok",
    }


def test_masks_personal_data_in_free_text() -> None:
    value = {"reason": "cpf 123.456.789-00 email user@example.com tel 11999998888", "jobId": "job-1"}
    assert redact(value) == {"reason": "cpf [cpf] email [email] tel [phone]", "jobId": "job-1"}


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        ("cep 01310-100", "cep [cep]"),
        ("cnpj 12.345.678/0001-90", "cnpj [cnpj]"),
        ("Bearer abcdefghijklmnopqrstuvwxyz", "Bearer [token]"),
        ("bearer abcdefghijklmnopqrstuvwxyz", "[token]"),
        ("ã11999998888", "ã[phone]"),
        ("texto comum", "texto comum"),
    ],
)
def test_mask_text(text: str, masked: str) -> None:
    assert mask_text(text) == masked


def test_metadata_keeps_only_operational_values() -> None:
    value = {
        "jobId": "job-1",
        "missingResources": ["document"],
        "reason": "model update",
        "errorMessage": "cpf 123.456.789-00",
        "nested": {"note": "segredo"},
    }
    assert sanitize_metadata(value) == {
        "jobId": "job-1",
        "missingResources": ["document"],
        "reason": "[REDACTED]",
        "errorMessage": "[REDACTED]",
        "nested": "[REDACTED]",
    }


async def test_audit_recorder_applies_redaction_and_retention() -> None:
    audit = InMemoryAuditRepository()
    await AuditRecorder(audit, IncrementalIds()).record(
        "DOCUMENT_ACCEPTED",
        trace_id="trace-1",
        created_at=NOW,
        actor=OWNER,
        aggregate_type="PROCESSING_JOB",
        aggregate_id="job-1",
        metadata={"jobId": "job-1", "note": "email paciente@example.com"},
    )
    [event] = await audit.list_all()
    assert event.to_document() == {
        "eventId": "audit-1",
        "eventType": "DOCUMENT_ACCEPTED",
        "aggregateType": "PROCESSING_JOB",
        "aggregateId": "job-1",
        "traceId": "trace-1",
        "actor": {"actorId": "owner-1", "role": "OWNER"},
        "metadata": {"jobId": "job-1", "note": "[REDACTED]"},
        "redactedPayload": {"jobId": "job-1", "note": "email [email]"},
        "createdAt": NOW,
        "retentionUntil": NOW + timedelta(days=180),
    }


async def test_audit_recorder_needs_an_actor() -> None:
    audit = InMemoryAuditRepository()
    with pytest.raises(ValueError, match="Audit actor is required"):
        await AuditRecorder(audit, IncrementalIds()).record("X", trace_id="t", created_at=NOW)
    await AuditRecorder(audit, IncrementalIds(), default_actor=OWNER).record(
        "X", trace_id="t", created_at=NOW
    )
    assert (await audit.list_all())[0].actor == OWNER


def test_records_serialize_in_camel_case_without_empty_fields() -> None:
    assert to_json(build_attempt(latency_ms=12)) == (
        '{"attemptId":"attempt-1","jobId":"job-1","attemptNumber":1,"pipelineVersion":"dev-sha",'
        '"status":"QUEUED","fallbackUsed":false,"latencyMs":12,"createdAt":"2026-03-25T12:00:00.000Z"}'
    )
    assert to_json({"score": 1.0, "ratio": 0.5, "text": "ção"}) == '{"score":1,"ratio":0.5,"text":"ção"}'
