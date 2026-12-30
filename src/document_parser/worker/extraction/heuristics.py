"""Rules that decide what needs the LLM and how much the final text can be trusted."""

import re
from collections.abc import Sequence
from typing import Literal

from ...kernel.constants import ExtractionWarning, FallbackReason, JobStatus
from .model import FallbackTarget, Finding, FindingKind, LocatorType, PageExtraction, TargetLocator
from .text import ILLEGIBLE, readable_source_text

_PAGE_CONFIDENCE_THRESHOLD = 0.45
# A page is doubtful when more than this share of its words is below this confidence.
# Measured: clean pages and photos stay at 4% or less, blurred or small ones start at 15% (ADR 0003).
_LOW_WORD_CONFIDENCE = 0.6
_MAX_LOW_WORD_SHARE = 0.1

_FINDING_PATTERNS: tuple[tuple[FindingKind, str, str], ...] = (
    ("HANDWRITING", "handwriting", r"\[\[HANDWRITING:(?P<text>[^\]]+)\]\]"),
    ("CHECKBOX", "checkbox", r"\[\[AMBIGUOUS_CHECKBOX:(?P<label>[^:\]]+):(?P<text>checked|unchecked)\]\]"),
    ("FIELD", "field", r"\[\[CRITICAL_MISSING:(?P<label>[^:\]]+):(?P<text>[^\]]+)\]\]"),
)
_FINDING_LOCATORS: dict[FindingKind, LocatorType] = {
    "HANDWRITING": "TEXT_SEGMENT",
    "CHECKBOX": "CHECKBOX",
    "FIELD": "FIELD",
}
_FINDING_REASONS: dict[FindingKind, FallbackReason] = {
    "HANDWRITING": FallbackReason.HANDWRITING_DETECTED,
    "CHECKBOX": FallbackReason.CHECKBOX_AMBIGUOUS,
    "FIELD": FallbackReason.CRITICAL_TARGET_MISSING,
}

_PDF_BINARY = re.compile(r"%pdf-|flatedecode", re.IGNORECASE)
_PDF_STRUCTURE = [
    re.compile(pattern, re.IGNORECASE | re.ASCII)
    for pattern in (
        r"/type\s*/page\b",
        r"\b\d+\s+\d+\s+obj\b",
        r"\bendobj\b",
        r"(^|[\r\n])\s*xref(\s|$)",
        r"\bendstream\b",
        r"\bstream\b[\s\S]{0,200}\b(?:endobj|endstream)\b",
    )
]


def detect_findings(page_number: int, normalized_text: str) -> list[Finding]:
    return [
        Finding(
            kind=kind,
            key=f"{prefix}-{page_number}-{index}",
            marker=match[0],
            text=match["text"].strip(),
            label=(match.groupdict().get("label") or "").strip(),
        )
        for kind, prefix, pattern in _FINDING_PATTERNS
        for index, match in enumerate(re.finditer(pattern, normalized_text), start=1)
    ]


def select_fallback_targets(pages: Sequence[PageExtraction]) -> list[FallbackTarget]:
    """The whole document when no page is good enough; otherwise bad pages and each finding."""
    sources = {page.number: _readable_source(page.page.source_text) for page in pages}

    if pages and all(_needs_fallback(page) for page in pages) and any(sources.values()):
        all_blank = all(page.is_blank for page in pages)
        return [
            FallbackTarget(
                target_id="document-fallback",
                target_type="DOCUMENT",
                locator=TargetLocator(locator_type="DOCUMENT"),
                source_text="\n\n".join(source for source in sources.values() if source),
                reason=FallbackReason.OCR_EMPTY if all_blank else FallbackReason.LOW_GLOBAL_CONFIDENCE,
                is_critical=True,
            )
        ]

    targets: list[FallbackTarget] = []
    for page in pages:
        if sources[page.number] and _needs_fallback(page):
            targets.append(_page_target(page, sources[page.number]))
        targets.extend(_finding_target(page.number, finding) for finding in page.findings)
    return targets


def _needs_fallback(page: PageExtraction) -> bool:
    return page.is_blank or page.ocr.confidence < _PAGE_CONFIDENCE_THRESHOLD


def _page_target(page: PageExtraction, source_text: str) -> FallbackTarget:
    suffix = "ocr-empty" if page.is_blank else "low-confidence"
    return FallbackTarget(
        target_id=f"page-{page.number}-{suffix}",
        target_type="PAGE",
        locator=TargetLocator(locator_type="PAGE", page_number=page.number),
        source_text=source_text,
        reason=FallbackReason.OCR_EMPTY if page.is_blank else FallbackReason.LOW_GLOBAL_CONFIDENCE,
        is_critical=True,
    )


def _finding_target(page_number: int, finding: Finding) -> FallbackTarget:
    source_text = {
        "HANDWRITING": finding.text,
        "CHECKBOX": f"checkbox:{finding.label}:{finding.text}",
        "FIELD": f"{finding.label}:{finding.text}",
    }[finding.kind]
    return FallbackTarget(
        target_id=finding.key,
        target_type=finding.kind,
        locator=TargetLocator(
            locator_type=_FINDING_LOCATORS[finding.kind],
            page_number=page_number,
            segment_key=finding.key,
            label=finding.label or None,
        ),
        source_text=source_text,
        reason=_FINDING_REASONS[finding.kind],
        is_critical=finding.kind == "FIELD",
    )


def _readable_source(source_text: str) -> str:
    """Empty when the source is the inside of a PDF file, which must never go to the LLM."""
    if _looks_like_pdf_structure(source_text):
        return ""
    readable = readable_source_text(source_text)
    return "" if _looks_like_pdf_structure(readable) else readable


def _looks_like_pdf_structure(text: str) -> bool:
    if _PDF_BINARY.search(text):
        return True
    return sum(pattern.search(text) is not None for pattern in _PDF_STRUCTURE) >= 2


def assess_quality(
    pages: Sequence[PageExtraction], targets: Sequence[FallbackTarget], payload: str
) -> tuple[float, list[str]]:
    """Confidence and warnings of the final text."""
    relevant = _relevant_targets(targets)
    unresolved = [target for target in relevant if target.resolved_text is None]
    unresolved_types = {target.target_type for target in unresolved}

    conditions = {
        ExtractionWarning.ILLEGIBLE_CONTENT: ILLEGIBLE in payload,
        ExtractionWarning.HANDWRITING_LOW_CONFIDENCE: "HANDWRITING" in unresolved_types,
        ExtractionWarning.AMBIGUOUS_CHECKBOX: "CHECKBOX" in unresolved_types,
        ExtractionWarning.LLM_FALLBACK_UNAVAILABLE: any(
            target.warning == ExtractionWarning.LLM_FALLBACK_UNAVAILABLE for target in relevant
        ),
        ExtractionWarning.PARTIAL_TARGET_RECOVERY: 0 < len(unresolved) < len(relevant),
        ExtractionWarning.OCR_LOW_CONFIDENCE: any(_has_doubtful_words(page) for page in pages),
        ExtractionWarning.OCR_UNREAD_CONTENT: any(page.ocr.unread_lines > 0 for page in pages),
    }
    warnings: list[str] = [warning.value for warning, applies in conditions.items() if applies]

    confidence = 0.97
    for page in pages:
        confidence -= (1 - page.ocr.confidence) * 0.18
    confidence -= len(warnings) * 0.05
    if any(target.is_critical for target in unresolved):
        confidence -= 0.08
    measured = [page.ocr.confidence for page in pages if page.ocr.word_confidences is not None]
    if measured:
        confidence = min(confidence, sum(measured) / len(measured))
    return max(0.1, round(confidence, 2)), warnings


def _has_doubtful_words(page: PageExtraction) -> bool:
    words = page.ocr.word_confidences
    if not words:
        return False
    return sum(word < _LOW_WORD_CONFIDENCE for word in words) / len(words) > _MAX_LOW_WORD_SHARE


def _relevant_targets(targets: Sequence[FallbackTarget]) -> list[FallbackTarget]:
    """Once the document (or a page) was recovered, the smaller targets inside it do not matter."""
    recovered = [target for target in targets if target.resolved_text is not None]
    if any(target.target_type == "DOCUMENT" for target in recovered):
        return [target for target in targets if target.target_type == "DOCUMENT"]
    recovered_pages = {target.page_number for target in recovered if target.target_type == "PAGE"}
    return [
        target
        for target in targets
        if target.target_type == "PAGE" or target.page_number not in recovered_pages
    ]


def decide_outcome_status(
    payload: str, warnings: Sequence[str]
) -> Literal[JobStatus.COMPLETED, JobStatus.PARTIAL]:
    return JobStatus.PARTIAL if ILLEGIBLE in payload or warnings else JobStatus.COMPLETED
