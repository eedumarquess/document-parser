import pytest

from document_parser.infrastructure.native_tools import RecognizedWord
from document_parser.worker.extraction.heuristics import assess_quality, decide_outcome_status
from document_parser.worker.extraction.model import OcrText, PageExtraction, RenderedPage
from document_parser.worker.extraction.text import consolidate, has_usable_text, normalize_ocr_text


def page(
    text: str,
    confidence: float = 0.94,
    *,
    number: int = 1,
    words: tuple[float, ...] | None = None,
    unread_lines: int = 0,
) -> PageExtraction:
    return PageExtraction(
        page=RenderedPage(number, source_text=text),
        ocr=OcrText(
            text,
            confidence,
            {},
            None if words is None else tuple(RecognizedWord("x", word, (0, 0, 9, 9)) for word in words),
            unread_lines,
        ),
        normalized_text=text,
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("%PDF-1.4\n/Type /Page\nfebre", "febre"),
        ("a\r\n\r\n\r\n\r\nb \t c", "a\n\nb c"),
        ("resultado [[ILLEGIBLE]] [[LOW_CONFIDENCE]]", "resultado [ilegivel]"),
    ],
)
def test_normalize_ocr_text(raw: str, expected: str) -> None:
    assert normalize_ocr_text(raw) == expected


def test_page_without_text_is_illegible() -> None:
    assert page("").text == "[ilegivel]"
    assert page("texto").text == "texto"


class TestQuality:
    def test_illegible_content(self) -> None:
        assert assess_quality([], "texto [ilegivel]") == (0.92, ["ILLEGIBLE_CONTENT"])

    @pytest.mark.parametrize(
        ("words", "warnings"),
        [
            ((0.95,) * 9 + (0.59,), []),
            ((0.95,) * 8 + (0.59,) * 2, ["OCR_LOW_CONFIDENCE"]),
            ((0.6,) * 10, []),
        ],
    )
    def test_too_many_doubtful_words(self, words: tuple[float, ...], warnings: list[str]) -> None:
        assert assess_quality([page("texto", words=words)], "texto")[1] == warnings

    def test_ink_that_was_not_read(self) -> None:
        pages = [page("texto", words=(0.95,)), page("texto", number=2, words=(0.95,), unread_lines=1)]
        assert assess_quality(pages, "texto")[1] == ["OCR_UNREAD_CONTENT"]

    def test_confidence_is_never_above_what_the_ocr_measured(self) -> None:
        pages = [page("texto", 0.4, words=(0.4,)), page("texto", 0.6, number=2, words=(0.6,))]
        assert assess_quality(pages, "texto") == (0.5, ["OCR_LOW_CONFIDENCE"])

    def test_confidence_has_a_floor(self) -> None:
        pages = [page("", 0.0, number=number) for number in range(1, 11)]
        assert assess_quality(pages, "texto")[0] == 0.1

    def test_status(self) -> None:
        assert decide_outcome_status("texto", []) == "COMPLETED"
        assert decide_outcome_status("texto [ilegivel]", []) == "PARTIAL"
        assert decide_outcome_status("texto", ["OCR_LOW_CONFIDENCE"]) == "PARTIAL"


def test_consolidated_document() -> None:
    assert consolidate([" a ", "", "b"]) == "a\n\nb"
    assert not has_usable_text("[ilegivel] --- .")
    assert has_usable_text("é")
