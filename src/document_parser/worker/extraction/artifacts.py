"""References of what each attempt produced: rendered pages, OCR output, prompts and responses."""

from ...kernel.constants import ArtifactType
from ...kernel.records import ArtifactReference, Metadata
from ...kernel.serialization import without_none
from .model import FallbackTarget, LlmResponse, PageExtraction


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
    image = page.page.image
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
            "renderedFrom": "default-page-renderer" if image is None else "native-pdf-page-renderer",
            "pageSourceLength": len(page.page.source_text),
            "imageByteLength": len(image or b""),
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


def fallback_artifacts(
    job_id: str, target: FallbackTarget, *, masked_text: str, prompt: str, response: LlmResponse | None
) -> list[ArtifactReference]:
    """What was sent to the LLM and what came back, always with the personal data masked."""

    def text_artifact(
        artifact_type: ArtifactType, kind: str, path: str, metadata: Metadata
    ) -> ArtifactReference:
        return _reference(
            artifact_type,
            kind=kind,
            path=path,
            job_id=job_id,
            item=target.target_id,
            extension="txt",
            mime_type="text/plain",
            page_number=target.page_number,
            metadata={"targetId": target.target_id, **metadata},
        )

    received = {
        "responseText": "[pending]" if response is None else response.response_text,
        "resolvedText": None if response is None else response.resolved_text,
    }
    return [
        text_artifact(
            ArtifactType.MASKED_TEXT,
            "masked",
            "masked",
            {"maskedText": masked_text, "fallbackReason": target.reason.value},
        ),
        text_artifact(ArtifactType.LLM_PROMPT, "prompt", "prompts", {"promptText": prompt}),
        text_artifact(ArtifactType.LLM_RESPONSE, "response", "responses", without_none(received)),
    ]
