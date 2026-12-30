"""How long each kind of record is kept (drives the MongoDB TTL indexes)."""

from datetime import datetime, timedelta

from .constants import ArtifactType

POINT_CROP_RETENTION_DAYS = 30
"""Also the expiration of the images in the storage."""


def original_retention_until(now: datetime) -> datetime:
    return now + timedelta(days=30)


def telemetry_retention_until(now: datetime) -> datetime:
    return now + timedelta(days=30)


def audit_retention_until(now: datetime) -> datetime:
    return now + timedelta(days=180)


def dead_letter_retention_until(now: datetime) -> datetime:
    return now + timedelta(days=180)


def result_retention_until(now: datetime) -> datetime:
    return now + timedelta(days=90)


def outbox_retention_until(now: datetime) -> datetime:
    return now + timedelta(days=7)


def artifact_retention_until(artifact_type: str, now: datetime) -> datetime:
    if artifact_type == ArtifactType.POINT_CROP:
        return now + timedelta(days=POINT_CROP_RETENTION_DAYS)
    return now + timedelta(days=90 if artifact_type == ArtifactType.OCR_JSON else 30)
