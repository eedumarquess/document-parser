import re

from ..extraction.text import ILLEGIBLE


def normalize_recovered_text(text: str) -> str | None:
    """None when the LLM could not recover anything."""
    normalized = re.sub(r"[ \t]+", " ", text.replace("\r\n", "\n")).strip()
    return None if normalized in ("", ILLEGIBLE) else normalized
