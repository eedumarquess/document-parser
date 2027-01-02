"""Text grammar of the pipeline: OCR markers in, `[ilegivel]` out."""

import re
from collections.abc import Sequence

ILLEGIBLE = "[ilegivel]"

type _Rules = Sequence[tuple[str, str, int]]

_NORMALIZE: _Rules = [
    (r"\r\n", "\n", 0),
    (r"%PDF-[^\n]*\n?", "", 0),
    (r"/Type /Page\n?", "", 0),
    (r"\[\[(?:PAGE_BREAK|LOW_CONFIDENCE|OCR_EMPTY)\]\]", " ", 0),
    (r"\[\[ILLEGIBLE\]\]", ILLEGIBLE, 0),
    (r"[ \t]+", " ", 0),
    (r"\n{3,}", "\n\n", 0),
]


def _apply(text: str, rules: _Rules) -> str:
    for pattern, replacement, flags in rules:
        text = re.sub(pattern, replacement, text, flags=flags)
    return text.strip()


def normalize_ocr_text(raw_text: str) -> str:
    return _apply(raw_text, _NORMALIZE)


def consolidate(page_texts: Sequence[str]) -> str:
    return "\n\n".join(text for page_text in page_texts if (text := page_text.strip()))


def has_usable_text(payload: str) -> bool:
    """False when only [ilegivel] markers and punctuation are left."""
    return any(character.isalnum() for character in payload.replace(ILLEGIBLE, " "))
