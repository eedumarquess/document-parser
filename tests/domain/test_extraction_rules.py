import pytest

from document_parser.infrastructure.native_tools import RecognizedWord
from document_parser.kernel.constants import FallbackReason
from document_parser.worker.extraction.heuristics import (
    assess_quality,
    decide_outcome_status,
    detect_findings,
    select_fallback_targets,
)
from document_parser.worker.extraction.masking import mask_for_llm, restore_masked
from document_parser.worker.extraction.model import (
    FallbackTarget,
    OcrText,
    PageExtraction,
    RenderedPage,
    TargetLocator,
)
from document_parser.worker.extraction.text import (
    consolidate,
    has_usable_text,
    merge_findings,
    normalize_ocr_text,
    readable_source_text,
)

MARKED = (
    "[[HANDWRITING:Dor ha 2 dias]] [[AMBIGUOUS_CHECKBOX:febre:checked]] "
    "[[CRITICAL_MISSING:diagnostico:Dengue]]"
)


def page(
    text: str,
    confidence: float = 0.94,
    *,
    number: int = 1,
    source: str | None = None,
    words: tuple[float, ...] | None = None,
    unread_lines: int = 0,
) -> PageExtraction:
    return PageExtraction(
        page=RenderedPage(number, source_text=text if source is None else source),
        ocr=OcrText(
            text,
            confidence,
            {},
            None if words is None else tuple(RecognizedWord("x", word, (0, 0, 9, 9)) for word in words),
            unread_lines,
        ),
        normalized_text=text,
        findings=detect_findings(number, text),
    )


def target(target_type: str = "PAGE", *, page_number: int | None = 1, **changes: object) -> FallbackTarget:
    values: dict[str, object] = {
        "target_id": f"{target_type}-{page_number}",
        "target_type": target_type,
        "locator": TargetLocator(locator_type="PAGE", page_number=page_number),
        "source_text": "texto",
        "reason": FallbackReason.OCR_EMPTY,
        "is_critical": False,
    }
    return FallbackTarget(**(values | changes))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "%PDF-1.4\n/Type /Page\n[[CHECKED:febre]] [[UNCHECKED:tosse]]",
            "febre: [marcado] tosse: [desmarcado]",
        ),
        ("a\r\n\r\n\r\n\r\nb \t c", "a\n\nb c"),
        ("Checkbox:dor:CHECKED checkbox:tosse:unchecked", "dor: [marcado] tosse: [desmarcado]"),
        ("resultado [[ILLEGIBLE]] [[LOW_CONFIDENCE]]", "resultado [ilegivel]"),
        ("[[HANDWRITING:x]]", "[[HANDWRITING:x]]"),
    ],
)
def test_normalize_ocr_text(raw: str, expected: str) -> None:
    assert normalize_ocr_text(raw) == expected


def test_readable_source_removes_every_marker() -> None:
    assert readable_source_text(MARKED) == "Dor ha 2 dias checkbox:febre:checked diagnostico: Dengue"


def test_masking_is_reversible_and_keeps_other_numbers() -> None:
    masked = mask_for_llm(
        "cpf 123.456.789-00 telefone 11 99888-7766 email user@example.com dose 12 mg data 2026-03-25"
    )
    assert masked.text == "cpf [cpf_1] telefone [phone_1] email [email_1] dose 12 mg data 2026-03-25"
    assert masked.placeholders == {
        "[cpf_1]": "123.456.789-00",
        "[phone_1]": "11 99888-7766",
        "[email_1]": "user@example.com",
    }
    assert restore_masked("doc [cpf_1] tel [phone_1]", masked.placeholders) == (
        "doc 123.456.789-00 tel 11 99888-7766"
    )


class TestFallbackTargets:
    def test_one_target_per_finding(self) -> None:
        targets = select_fallback_targets([page(MARKED, 0.62)])
        assert [(item.target_id, item.reason, item.source_text, item.is_critical) for item in targets] == [
            ("handwriting-1-1", "HANDWRITING_DETECTED", "Dor ha 2 dias", False),
            ("checkbox-1-1", "CHECKBOX_AMBIGUOUS", "checkbox:febre:checked", False),
            ("field-1-1", "CRITICAL_TARGET_MISSING", "diagnostico:Dengue", True),
        ]

    def test_only_the_bad_page_is_sent(self) -> None:
        targets = select_fallback_targets([page("texto ruim", 0.3), page("texto bom", number=2)])
        assert [(item.target_id, item.reason) for item in targets] == [
            ("page-1-low-confidence", "LOW_GLOBAL_CONFIDENCE")
        ]

    def test_whole_document_when_every_page_is_bad(self) -> None:
        pages = [page("", 0.12, source="um"), page("", 0.12, number=2, source="dois")]
        [document] = select_fallback_targets(pages)
        assert (document.target_type, document.reason) == ("DOCUMENT", "OCR_EMPTY")
        assert document.source_text == "um\n\ndois"
        assert document.page_number is None

    @pytest.mark.parametrize(
        "source",
        ["", "%PDF-1.7\nendstream", "<< /Filter /FlateDecode >>", "1 0 obj\nendobj", "xref\n0 1\nendstream"],
    )
    def test_never_sends_the_inside_of_a_pdf(self, source: str) -> None:
        assert select_fallback_targets([page("", 0.12, source=source)]) == []

    @pytest.mark.parametrize("words", ["stream de sinais vitais", "termo endstream isolado"])
    def test_ordinary_text_that_looks_technical_is_kept(self, words: str) -> None:
        [document] = select_fallback_targets([page("", 0.12, source=f"Paciente com {words}.")])
        assert document.source_text == f"Paciente com {words}."


class TestQuality:
    def test_warnings_of_unresolved_targets(self) -> None:
        targets = [target("CHECKBOX"), target("HANDWRITING", warning="LLM_FALLBACK_UNAVAILABLE")]
        confidence, warnings = assess_quality([], targets, "texto [ilegivel]")
        assert warnings == [
            "ILLEGIBLE_CONTENT",
            "HANDWRITING_LOW_CONFIDENCE",
            "AMBIGUOUS_CHECKBOX",
            "LLM_FALLBACK_UNAVAILABLE",
        ]
        assert confidence == 0.77

    def test_partial_recovery_and_critical_penalty(self) -> None:
        targets = [target("CHECKBOX", resolved_text="ok"), target("FIELD", is_critical=True)]
        assert assess_quality([page("texto")], targets, "texto") == (0.83, ["PARTIAL_TARGET_RECOVERY"])

    def test_recovered_page_or_document_hides_smaller_targets(self) -> None:
        inside = target("FIELD", is_critical=True)
        for recovered in (
            target(resolved_text="ok"),
            target("DOCUMENT", page_number=None, resolved_text="ok"),
        ):
            assert assess_quality([], [recovered, inside], "ok") == (0.97, [])

    @pytest.mark.parametrize(
        ("words", "warnings"),
        [
            ((0.95,) * 9 + (0.59,), []),
            ((0.95,) * 8 + (0.59,) * 2, ["OCR_LOW_CONFIDENCE"]),
            ((0.6,) * 10, []),
        ],
    )
    def test_too_many_doubtful_words(self, words: tuple[float, ...], warnings: list[str]) -> None:
        assert assess_quality([page("texto", words=words)], [], "texto")[1] == warnings

    def test_ink_that_was_not_read(self) -> None:
        pages = [page("texto", words=(0.95,)), page("texto", number=2, words=(0.95,), unread_lines=1)]
        assert assess_quality(pages, [], "texto")[1] == ["OCR_UNREAD_CONTENT"]

    def test_confidence_is_never_above_what_the_ocr_measured(self) -> None:
        pages = [page("texto", 0.4, words=(0.4,)), page("texto", 0.6, number=2, words=(0.6,))]
        assert assess_quality(pages, [], "texto") == (0.5, ["OCR_LOW_CONFIDENCE"])

    def test_confidence_has_a_floor(self) -> None:
        pages = [page("", 0.0, number=number) for number in range(1, 11)]
        assert assess_quality(pages, [], "texto")[0] == 0.1

    def test_status(self) -> None:
        assert decide_outcome_status("texto", []) == "COMPLETED"
        assert decide_outcome_status("texto [ilegivel]", []) == "PARTIAL"
        assert decide_outcome_status("texto", ["AMBIGUOUS_CHECKBOX"]) == "PARTIAL"


def test_merge_findings_uses_recovered_text_or_illegible() -> None:
    resolved = {"handwriting-1-1": "Dor ha 2 dias", "checkbox-1-1": "febre: [marcado]"}
    assert merge_findings(page(MARKED), resolved) == (
        "[manuscrito] Dor ha 2 dias febre: [marcado] diagnostico: [ilegivel]"
    )
    assert merge_findings(page(MARKED), {}) == (
        "[manuscrito] [ilegivel] febre: [ilegivel] diagnostico: [ilegivel]"
    )


def test_consolidated_document() -> None:
    assert consolidate([" a ", "", "b"]) == "a\n\nb"
    assert not has_usable_text("[ilegivel] [manuscrito] --- .")
    assert has_usable_text("dor: [marcado]")
    assert has_usable_text("é")
