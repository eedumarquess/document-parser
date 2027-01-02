"""How much the text read can be trusted."""

from collections.abc import Sequence
from typing import Literal

from ...kernel.constants import ExtractionWarning, JobStatus
from .model import PageExtraction
from .text import ILLEGIBLE

# A page is doubtful when more than this share of its words is below this confidence.
# Measured: clean pages and photos stay at 4% or less, blurred or small ones start at 15% (ADR 0003).
_LOW_WORD_CONFIDENCE = 0.6
_MAX_LOW_WORD_SHARE = 0.1


def assess_quality(pages: Sequence[PageExtraction], payload: str) -> tuple[float, list[str]]:
    """Confidence and warnings of the final text."""
    conditions = {
        ExtractionWarning.ILLEGIBLE_CONTENT: ILLEGIBLE in payload,
        ExtractionWarning.OCR_LOW_CONFIDENCE: any(has_doubtful_words(page) for page in pages),
        ExtractionWarning.OCR_UNREAD_CONTENT: any(page.ocr.unread_lines > 0 for page in pages),
    }
    warnings: list[str] = [warning.value for warning, applies in conditions.items() if applies]

    confidence = 0.97
    for page in pages:
        confidence -= (1 - page.ocr.confidence) * 0.18
    confidence -= len(warnings) * 0.05
    measured = [page.ocr.confidence for page in pages if page.ocr.words is not None]
    if measured:
        confidence = min(confidence, sum(measured) / len(measured))
    return max(0.1, round(confidence, 2)), warnings


def has_doubtful_words(page: PageExtraction) -> bool:
    words = page.ocr.words
    if not words:
        return False
    return sum(word.confidence < _LOW_WORD_CONFIDENCE for word in words) / len(words) > _MAX_LOW_WORD_SHARE


def decide_outcome_status(
    payload: str, warnings: Sequence[str]
) -> Literal[JobStatus.COMPLETED, JobStatus.PARTIAL]:
    return JobStatus.PARTIAL if ILLEGIBLE in payload or warnings else JobStatus.COMPLETED
