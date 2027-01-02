"""References of what each attempt produced: rendered pages and OCR output."""

from ...kernel.constants import ArtifactType
from ...kernel.records import ArtifactReference, Metadata
from .model import PageExtraction


def _reference(
    artifact_type: ArtifactType,
    *,
    kind: str,
    path: str,
    job_id: str,
    item: str,
    extension: str,
    mime_type: str,
    page_number: int | None,
    metadata: Metadata,
) -> ArtifactReference:
    return ArtifactReference(
        artifact_id=f"artifact-{kind}-{job_id}-{item}",
        artifact_type=artifact_type,
        storage_bucket="artifacts",
        storage_object_key=f"{path}/{job_id}/{item}.{extension}",
        mime_type=mime_type,
        page_number=page_number,
        metadata=metadata,
    )


def render_artifact(job_id: str, page: PageExtraction) -> ArtifactReference:
    return _reference(
        ArtifactType.RENDERED_IMAGE,
        kind="render",
        path="render",
        job_id=job_id,
        item=f"page-{page.number}",
        extension="png",
        mime_type=page.page.mime_type,
        page_number=page.number,
        metadata={
            "renderedFrom": page.page.rendered_from,
            "pageSourceLength": len(page.page.source_text),
            "imageByteLength": len(page.page.image or b""),
        },
    )


def ocr_artifact(job_id: str, page: PageExtraction) -> ArtifactReference:
    return _reference(
        ArtifactType.OCR_JSON,
        kind="ocr",
        path="ocr",
        job_id=job_id,
        item=f"page-{page.number}",
        extension="json",
        mime_type="application/json",
        page_number=page.number,
        metadata={"rawText": page.ocr.text, "rawPayload": page.ocr.raw_payload},
    )
