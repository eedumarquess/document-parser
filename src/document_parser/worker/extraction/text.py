"""Text grammar of the pipeline: OCR markers in, `[marcado]`/`[manuscrito]`/`[ilegivel]` out."""

import re
from collections.abc import Mapping, Sequence

from .model import Finding, PageExtraction

ILLEGIBLE = "[ilegivel]"
HANDWRITTEN = "[manuscrito]"
CHECKED = "[marcado]"
UNCHECKED = "[desmarcado]"

type _Rules = Sequence[tuple[str, str, int]]

_PDF_HEADER: _Rules = [(r"%PDF-[^\n]*\n?", "", 0), (r"/Type /Page\n?", "", 0)]
_CHECKBOXES: _Rules = [
    (r"\[\[CHECKED:([^\]]+)\]\]", rf"\1: {CHECKED}", 0),
    (r"\[\[UNCHECKED:([^\]]+)\]\]", rf"\1: {UNCHECKED}", 0),
]
_CLEANUP: _Rules = [(r"[ \t]+", " ", 0), (r"\n{3,}", "\n\n", 0)]

_NORMALIZE: _Rules = [
    (r"\r\n", "\n", 0),
    *_PDF_HEADER,
    (r"\[\[(?:PAGE_BREAK|LOW_CONFIDENCE|OCR_EMPTY|LLM_UNAVAILABLE)\]\]", " ", 0),
    *_CHECKBOXES,
    (r"(^|\s)checkbox:([^:\s]+):checked", rf"\1\2: {CHECKED}", re.IGNORECASE),
    (r"(^|\s)checkbox:([^:\s]+):unchecked", rf"\1\2: {UNCHECKED}", re.IGNORECASE),
    (r"\[\[ILLEGIBLE\]\]", ILLEGIBLE, 0),
    *_CLEANUP,
]
_READABLE_SOURCE: _Rules = [
    *_PDF_HEADER,
    (r"\[\[(?:PAGE_BREAK|LOW_CONFIDENCE|OCR_EMPTY)\]\]", " ", 0),
    *_CHECKBOXES,
    (r"\[\[AMBIGUOUS_CHECKBOX:([^:\]]+):(checked|unchecked)\]\]", r"checkbox:\1:\2", 0),
    (r"\[\[HANDWRITING:([^\]]+)\]\]", r"\1", 0),
    (r"\[\[CRITICAL_MISSING:([^:\]]+):([^\]]+)\]\]", r"\1: \2", 0),
    (r"\[\[ILLEGIBLE\]\]", ILLEGIBLE, 0),
    *_CLEANUP,
]


def _apply(text: str, rules: _Rules) -> str:
    for pattern, replacement, flags in rules:
        text = re.sub(pattern, replacement, text, flags=flags)
    return text.strip()


def normalize_ocr_text(raw_text: str) -> str:
    """Keeps the uncertain markers, which become findings."""
    return _apply(raw_text, _NORMALIZE)


def readable_source_text(source_text: str) -> str:
    """Source text as sent to the LLM: every marker becomes plain text."""
    return _apply(source_text, _READABLE_SOURCE)


def merge_findings(page: PageExtraction, resolved: Mapping[str, str | None]) -> str:
    """Page text with each marker replaced by the recovered text, or by [ilegivel]."""
    text = page.normalized_text
    for finding in page.findings:
        text = text.replace(finding.marker, _replacement(finding, resolved.get(finding.key)), 1)
    return _apply(text, _CLEANUP)


def _replacement(finding: Finding, resolved: str | None) -> str:
    if finding.kind == "HANDWRITING":
        return f"{HANDWRITTEN} {resolved or ILLEGIBLE}"
    if finding.kind == "CHECKBOX" and resolved:
        return resolved  # already "label: [marcado]"
    return f"{finding.label}: {resolved or ILLEGIBLE}"


def consolidate(page_texts: Sequence[str]) -> str:
    return "\n\n".join(text for page_text in page_texts if (text := page_text.strip()))


def has_usable_text(payload: str) -> bool:
    """False when only [ilegivel]/[manuscrito] markers and punctuation are left."""
    if CHECKED in payload or UNCHECKED in payload:
        return True
    remaining = payload.replace(ILLEGIBLE, " ").replace(HANDWRITTEN, " ")
    return any(character.isalnum() for character in remaining)
