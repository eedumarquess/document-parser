"""Values that travel through the extraction pipeline, and the ports it needs."""

from dataclasses import dataclass
from typing import Literal, Protocol

from ...infrastructure.native_tools import RecognizedWord
from ...kernel.constants import DEFAULT_PAGE_DPI, ExtractionWarning, FallbackReason
from ...kernel.records import Metadata
from ...kernel.serialization import Record

type FindingKind = Literal["HANDWRITING", "CHECKBOX", "FIELD"]
type TargetType = Literal["DOCUMENT", "PAGE", "HANDWRITING", "CHECKBOX", "FIELD"]
type LocatorType = Literal["DOCUMENT", "PAGE", "TEXT_SEGMENT", "CHECKBOX", "FIELD"]


@dataclass(frozen=True, slots=True)
class RenderedPage:
    page_number: int
    source_text: str = ""
    image: bytes | None = None
    """PNG of the page; text sources have none."""
    mime_type: str = "image/png"
    rendered_from: str = "default-page-renderer"


@dataclass(frozen=True, slots=True)
class OcrText:
    text: str
    confidence: float
    raw_payload: Metadata
    words: tuple[RecognizedWord, ...] | None = None
    """None for text sources, where nothing is measured."""
    unread_lines: int = 0


@dataclass(frozen=True, slots=True)
class Finding:
    """Marker left in the text by the OCR for something it could not read with certainty.

    Findings only drive the fallback of one attempt: they are not template definitions.
    """

    kind: FindingKind
    key: str
    marker: str
    text: str
    label: str = ""


@dataclass(frozen=True, slots=True)
class PageExtraction:
    page: RenderedPage
    ocr: OcrText
    normalized_text: str
    findings: list[Finding]
    cleaned: bytes | None = None
    """What the OCR read, when the template cleans the page before it. The page stays as it came."""

    @property
    def image_read(self) -> bytes | None:
        return self.cleaned or self.page.image

    @property
    def number(self) -> int:
        return self.page.page_number

    @property
    def is_blank(self) -> bool:
        return not self.ocr.text.strip()


class TargetLocator(Record):
    locator_type: LocatorType
    page_number: int | None = None
    segment_key: str | None = None
    label: str | None = None


@dataclass(frozen=True, slots=True)
class FallbackTarget:
    """Piece of the document sent to the LLM. resolved_text stays None when it was not recovered."""

    target_id: str
    target_type: TargetType
    locator: TargetLocator
    source_text: str
    reason: FallbackReason
    is_critical: bool
    resolved_text: str | None = None
    warning: ExtractionWarning | None = None

    @property
    def page_number(self) -> int | None:
        return self.locator.page_number


@dataclass(frozen=True, slots=True)
class LlmRequest:
    target_id: str
    target_type: TargetType
    masked_text: str
    prompt: str


@dataclass(frozen=True, slots=True)
class LlmResponse:
    target_id: str
    response_text: str
    resolved_text: str | None
    warning: ExtractionWarning | None = None


class PageRenderer(Protocol):
    async def render(
        self, mime_type: str, original: bytes, page_count: int, dpi: int = DEFAULT_PAGE_DPI
    ) -> list[RenderedPage]:
        """dpi is for the formats without a resolution of their own."""
        ...


class OcrEngine(Protocol):
    async def extract(self, page: RenderedPage) -> OcrText: ...


class LlmExtraction(Protocol):
    @property
    def model_version(self) -> str: ...

    async def extract_targets(self, requests: list[LlmRequest]) -> list[LlmResponse]: ...
