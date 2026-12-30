"""LLM fallback: masks the target, asks the LLM and puts the recovered text back in the pages."""

from collections.abc import Sequence
from dataclasses import dataclass, replace

from ...kernel.constants import ExtractionWarning
from ...kernel.records import ArtifactReference
from ...kernel.serialization import to_json
from .artifacts import fallback_artifacts
from .heuristics import select_fallback_targets
from .masking import MaskedText, mask_for_llm, restore_masked
from .model import FallbackTarget, LlmExtraction, LlmRequest, LlmResponse, PageExtraction
from .text import ILLEGIBLE, merge_findings, normalize_ocr_text


@dataclass(frozen=True, slots=True)
class FallbackResult:
    page_texts: list[str]
    targets: list[FallbackTarget]
    artifacts: list[ArtifactReference]


def without_fallback(pages: Sequence[PageExtraction]) -> FallbackResult:
    """What the OCR could not read stays as [ilegivel]."""
    return FallbackResult([_page_text(page, []) for page in pages], [], [])


def unavailable_response(target_id: str) -> LlmResponse:
    return LlmResponse(
        target_id, "[llm_fallback_unavailable]", None, ExtractionWarning.LLM_FALLBACK_UNAVAILABLE
    )


async def resolve_fallbacks(
    job_id: str, pages: Sequence[PageExtraction], llm: LlmExtraction
) -> FallbackResult:
    targets = select_fallback_targets(pages)
    masked = [mask_for_llm(target.source_text) for target in targets]
    requests = [
        LlmRequest(target.target_id, target.target_type, mask.text, _prompt(target, mask.text))
        for target, mask in zip(targets, masked, strict=True)
    ]
    responses = {response.target_id: response for response in await _ask(llm, requests)}

    artifacts: list[ArtifactReference] = []
    resolved: list[FallbackTarget] = []
    for target, mask, request in zip(targets, masked, requests, strict=True):
        response = responses.get(target.target_id)
        resolved.append(_with_response(target, mask, response))
        artifacts += fallback_artifacts(
            job_id, target, masked_text=mask.text, prompt=request.prompt, response=response
        )
    return FallbackResult([_page_text(page, resolved) for page in pages], resolved, artifacts)


async def _ask(llm: LlmExtraction, requests: list[LlmRequest]) -> list[LlmResponse]:
    if not requests:
        return []
    try:
        return await llm.extract_targets(requests)
    except Exception:
        # The document is still useful without the LLM: the job finishes as PARTIAL.
        return [unavailable_response(request.target_id) for request in requests]


def _with_response(target: FallbackTarget, mask: MaskedText, response: LlmResponse | None) -> FallbackTarget:
    if response is None:
        return target
    text = response.resolved_text
    return replace(
        target,
        resolved_text=None if text is None else restore_masked(text, mask.placeholders),
        warning=response.warning,
    )


def _page_text(page: PageExtraction, targets: Sequence[FallbackTarget]) -> str:
    """The recovered document goes entirely into page 1; a recovered page replaces its OCR text."""
    for target in targets:
        if target.resolved_text is None:
            continue
        if target.target_type == "DOCUMENT":
            return normalize_ocr_text(target.resolved_text) if page.number == 1 else ""
        if target.target_type == "PAGE" and target.page_number == page.number:
            return normalize_ocr_text(target.resolved_text)
    if page.is_blank:
        return ILLEGIBLE
    return merge_findings(page, {target.target_id: target.resolved_text for target in targets})


def _prompt(target: FallbackTarget, masked_text: str) -> str:
    return "\n".join(
        [
            "Recover the best possible text for this OCR fallback target.",
            f"target_id={target.target_id}",
            f"target_type={target.target_type}",
            f"fallback_reason={target.reason}",
            f"page_number={target.page_number or 0}",
            f"locator={to_json(target.locator)}",
            "Preserve placeholders like [cpf_1], [phone_1] and [email_1] exactly as given.",
            "masked_source_text:",
            masked_text,
            "Return only the recovered text or [ilegivel].",
        ]
    )
