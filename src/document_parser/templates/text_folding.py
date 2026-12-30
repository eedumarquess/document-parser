"""Case and accent insensitive matching that can still slice values from the original text."""

import re
import unicodedata
from dataclasses import dataclass


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(char for char in decomposed if not unicodedata.category(char).startswith("M")).lower()


def fold_for_matching(text: str) -> str:
    return re.sub(r"\s+", " ", _fold(text)).strip()


def only_letters(text: str) -> str:
    """Letters and numbers, without case, accents or the punctuation that the OCR often misses."""
    return re.sub(r"[\W_]", "", _fold(text))


@dataclass(frozen=True, slots=True)
class FoldedText:
    original: str
    folded: str
    origin_index: list[int]
    """folded index -> original index"""

    def slice_original(self, start: int, end: int) -> str:
        """Original substring for the folded range [start, end)."""
        if end <= start:
            return ""
        return self.original[self.origin_index[start] : self.origin_index[end - 1] + 1]


def fold_with_index(original: str) -> FoldedText:
    pieces = [_fold(char) for char in original]
    origin_index = [index for index, piece in enumerate(pieces) for _ in piece]
    return FoldedText(original, "".join(pieces), origin_index)


# [^\W_] is "letter or digit" in any alphabet.
_WORD_START = r"(?<![^\W_])"
_WORD_END = r"(?![^\W_])"


def phrase_pattern(phrase: str) -> str:
    """Regex for a phrase in folded text: whole words separated by any whitespace."""
    words = (re.escape(word) for word in fold_for_matching(phrase).split())
    return _WORD_START + r"\s+".join(words) + _WORD_END


def contains_phrase(folded_text: str, phrase: str) -> bool:
    return re.search(phrase_pattern(phrase), folded_text) is not None
