"""Page rendering, OCR, LLM adapters and the worker configuration."""

import asyncio
import io
import json
from collections.abc import Callable, Sequence
from pathlib import Path

import httpx
import pytest
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from document_parser.infrastructure.native_tools import (
    CommandOutput,
    PopplerPdfTools,
    RecognizedWord,
    TesseractOcrTools,
    TesseractPointOcr,
)
from document_parser.kernel.errors import FatalFailureError
from document_parser.templates.engines import TesseractParams
from document_parser.worker.bootstrap import template_mode_from_env, worker_from_env
from document_parser.worker.extraction.fallback import resolve_fallbacks
from document_parser.worker.extraction.heuristics import assess_quality
from document_parser.worker.extraction.model import (
    LlmRequest,
    LlmResponse,
    OcrText,
    PageExtraction,
    RenderedPage,
    TargetType,
)
from document_parser.worker.extraction.pages import DocumentOcrEngine, DocumentPageRenderer, read_marked_text
from document_parser.worker.llm.local import LocalHeuristicLlm
from document_parser.worker.llm.remote import (
    HUGGINGFACE_URL,
    ChatProvider,
    ExecutionLimits,
    RemoteLlm,
    provider_from_env,
)

PDF_FIXTURE = Path(__file__).parents[1] / "fixtures" / "clinical-one-page.pdf"
ORIENTATION_TAG = 0x0112


class FakeTools:
    """Stands in for pdftoppm (two pages) and tesseract."""

    def __call__(self, command: str, args: Sequence[str]) -> CommandOutput:
        if command == "pdftoppm":
            for number in (10, 2):
                Path(f"{args[-1]}-{number}.png").write_bytes(f"page {number}".encode())
            return CommandOutput("", "")
        result = Path(args[1])
        result.with_suffix(".txt").write_text(" texto lido \n\f", encoding="utf-8")
        rows = ["level\tleft\ttop\twidth\theight\tconf\ttext", "4\t0\t0\t9\t9\t-1\t", "5\t0\t0\t9\t9\t95\t "]
        rows += ["5\t1\t1\t4\t4\t96.4\ttexto", "5\t6\t1\t3\t4\t40\tlido"]
        result.with_suffix(".tsv").write_text("\n".join(rows) + "\n", encoding="utf-8")
        return CommandOutput("", "aviso")


async def test_resolution_goes_to_poppler() -> None:
    calls: list[Sequence[str]] = []

    def run(command: str, args: Sequence[str]) -> CommandOutput:
        calls.append(args[:3])
        return CommandOutput("", "")

    renderer = DocumentPageRenderer(PopplerPdfTools(run))
    await renderer.render("application/pdf", b"%PDF", 1)
    await renderer.render("application/pdf", b"%PDF", 1, 300)
    assert calls == [["-png", "-r", "150"], ["-png", "-r", "300"]]


async def test_pdf_pages_are_rendered_and_read_by_the_native_tools() -> None:
    tools = FakeTools()
    pages = await DocumentPageRenderer(PopplerPdfTools(tools)).render("application/pdf", b"%PDF", 99)
    assert [(page.page_number, page.image, page.source_text) for page in pages] == [
        (1, b"page 2", ""),
        (2, b"page 10", ""),
    ]
    page = RenderedPage(1, image=encoded(Image.new("L", (40, 40), 255), "PNG"))
    ocr = await DocumentOcrEngine(TesseractOcrTools(tools)).extract(page)
    assert (ocr.text, ocr.confidence) == ("texto lido", 0.68)
    assert ocr.words == (
        RecognizedWord("texto", 0.96, (1, 1, 4, 4)),
        RecognizedWord("lido", 0.4, (6, 1, 3, 4)),
    )
    assert ocr.unread_lines == 0
    assert ocr.raw_payload == {
        "provider": "tesseract",
        "language": "por",
        "stderr": "aviso",
        "wordCount": 2,
        "unreadLines": 0,
    }


@pytest.mark.parametrize(
    ("params", "layout", "settings"),
    [
        (TesseractParams(), "6", ["tessedit_create_tsv 1"]),
        (
            TesseractParams(language="eng", single_line=True, allowed_characters="09/ção#"),
            "7",
            ["tessedit_create_tsv 1", "tessedit_char_whitelist 09/ção#"],
        ),
    ],
)
async def test_parameters_of_a_field_reach_tesseract(
    params: TesseractParams, layout: str, settings: list[str]
) -> None:
    """The characters go in a file: nothing the template says becomes an argument of the command."""
    calls: list[tuple[str, list[str], list[str]]] = []

    def run(command: str, args: Sequence[str]) -> CommandOutput:
        calls.append((command, list(args[2:-1]), Path(args[-1]).read_text(encoding="utf-8").splitlines()))
        return FakeTools()(command, args)

    words = await TesseractPointOcr(run).recognize(b"png", params)
    assert [word.text for word in words] == ["texto", "lido"]
    assert calls == [("tesseract", ["-l", params.language, "--psm", layout], settings)]


@pytest.mark.native_pdf
async def test_real_tesseract_only_returns_the_allowed_characters() -> None:
    image = Image.new("L", (700, 120), 255)
    ImageDraw.Draw(image).text((20, 30), "total 2024", fill=0, font=ImageFont.load_default(50))

    async def read(characters: str | None) -> str:
        params = TesseractParams(single_line=True, allowed_characters=characters)
        words = await TesseractPointOcr().recognize(encoded(image, "PNG"), params)
        return " ".join(word.text for word in words)

    assert await read(None) == "total 2024"
    digits = await read("0123456789ç")
    assert digits.endswith("2024")
    assert set(digits) <= set("0123456789ç ")


def encoded(image: Image.Image, image_format: str, *, orientation: int | None = None) -> bytes:
    exif = Image.Exif()
    if orientation is not None:
        exif[ORIENTATION_TAG] = orientation
    output = io.BytesIO()
    image.save(output, image_format, exif=exif)
    return output.getvalue()


async def rendered_image(mime_type: str, content: bytes) -> Image.Image:
    [page] = await DocumentPageRenderer().render(mime_type, content, 1)
    assert (page.page_number, page.source_text, page.rendered_from) == (1, "", "image-page-renderer")
    assert page.image is not None
    image = Image.open(io.BytesIO(page.image))
    assert image.format == "PNG"
    return image


@pytest.mark.parametrize(
    ("mime_type", "image_format", "mode"),
    [
        ("image/png", "PNG", "RGB"),
        ("image/png", "PNG", "RGBA"),
        ("image/png", "PNG", "1"),
        ("image/jpeg", "JPEG", "L"),
        ("image/jpeg", "JPEG", "CMYK"),
        ("image/jpeg", "PNG", "RGB"),
    ],
)
async def test_an_image_is_one_page(mime_type: str, image_format: str, mode: str) -> None:
    image = await rendered_image(mime_type, encoded(Image.new(mode, (30, 20)), image_format))
    assert image.size == (30, 20)


async def test_a_phone_photo_is_turned_upright() -> None:
    """Phones store the photo lying down and only note the rotation, which Tesseract ignores."""
    lying = Image.new("L", (30, 20), 255)
    lying.paste(0, (0, 0, 10, 20))
    image = await rendered_image("image/jpeg", encoded(lying, "JPEG", orientation=6))
    assert image.size == (20, 30)
    top, bottom = image.getpixel((10, 2)), image.getpixel((10, 27))
    assert isinstance(top, int) and isinstance(bottom, int)
    assert top < 50 and bottom > 200


@pytest.mark.parametrize(
    "content",
    [
        b"/app/other-document.png\n",
        b"\x89PNG\r\n\x1a\nlixo",
        encoded(Image.effect_noise((200, 200), 50), "JPEG")[:2000],
        encoded(Image.effect_noise((200, 200), 50), "PNG")[:2000],
        encoded(Image.new("L", (30, 20)), "TIFF"),
    ],
    ids=["list of files", "broken", "truncated jpeg", "truncated png", "other format"],
)
async def test_only_real_images_reach_tesseract(content: bytes) -> None:
    """Tesseract would open the files listed in anything that is not an image."""
    with pytest.raises(FatalFailureError, match="not a valid PNG or JPEG"):
        await DocumentPageRenderer().render("image/png", content, 1)


async def test_an_image_too_large_to_decode_is_a_fatal_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    content = encoded(Image.new("1", (100, 100)), "PNG")
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)
    with pytest.raises(FatalFailureError, match="not a valid PNG or JPEG"):
        await DocumentPageRenderer().render("image/png", content, 1)


async def test_text_is_split_into_pages() -> None:
    pages = await DocumentPageRenderer().render("text/plain", b" a [[PAGE_BREAK]]b\fc", 5)
    assert [page.source_text for page in pages] == ["a", "b", "c", "", ""]
    assert all(page.image is None for page in pages)


@pytest.mark.parametrize(
    ("source", "text", "confidence"),
    [
        ("texto", "texto", 0.94),
        ("", "", 0.12),
        ("x [[OCR_EMPTY]]", "", 0.12),
        ("x [[LOW_CONFIDENCE]]", "x [[LOW_CONFIDENCE]]", 0.34),
        ("[[HANDWRITING:x]]", "[[HANDWRITING:x]]", 0.58),
        ("x [[ILLEGIBLE]]", "x [[ILLEGIBLE]]", 0.62),
    ],
)
def test_marked_text_simulates_each_reading_problem(source: str, text: str, confidence: float) -> None:
    ocr = read_marked_text(source)
    assert (ocr.text, ocr.confidence) == (text, confidence)


def request(target_type: TargetType, masked_text: str, target_id: str = "target-1") -> LlmRequest:
    return LlmRequest(target_id, target_type, masked_text, f"recover {target_id}")


@pytest.mark.parametrize(
    ("target_type", "masked_text", "resolved"),
    [
        ("CHECKBOX", "checkbox:febre:checked", "febre: [marcado]"),
        ("CHECKBOX", "checkbox:tosse:unchecked", "tosse: [desmarcado]"),
        ("FIELD", "cpf:[cpf_1]", "[cpf_1]"),
        ("FIELD", "hora: 10:30", "10:30"),
        ("PAGE", "[[OCR_EMPTY]]  texto   livre", "texto livre"),
        ("PAGE", "[ilegivel]", None),
    ],
)
async def test_local_llm(target_type: TargetType, masked_text: str, resolved: str | None) -> None:
    [response] = await LocalHeuristicLlm().extract_targets([request(target_type, masked_text)])
    assert (response.resolved_text, response.warning) == (resolved, None)
    assert response.response_text == (resolved or "[ilegivel]")


async def test_local_llm_can_simulate_an_outage() -> None:
    [response] = await LocalHeuristicLlm().extract_targets([request("PAGE", "x [[LLM_UNAVAILABLE]]")])
    assert (response.resolved_text, response.warning) == (None, "LLM_FALLBACK_UNAVAILABLE")


def blank_page(number: int, source_text: str) -> PageExtraction:
    return PageExtraction(RenderedPage(number, source_text), OcrText("", 0.12, {}), "", [])


class BrokenLlm:
    model_version = "broken"

    async def extract_targets(self, requests: list[LlmRequest]) -> list[LlmResponse]:
        raise RuntimeError("bug")


async def test_llm_that_breaks_does_not_break_the_document() -> None:
    result = await resolve_fallbacks("job-1", [blank_page(1, "pagina sem OCR")], BrokenLlm())
    assert result.page_texts == ["[ilegivel]"]
    assert [target.warning for target in result.targets] == ["LLM_FALLBACK_UNAVAILABLE"]
    assert len(result.artifacts) == 3


async def test_recovered_document_goes_to_the_first_page() -> None:
    pages = [blank_page(1, "um"), blank_page(2, "dois")]
    result = await resolve_fallbacks("job-1", pages, LocalHeuristicLlm())
    assert result.page_texts == ["um\n\ndois", ""]


def completion(content: object) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def remote(handler: object, **limits: int) -> RemoteLlm:
    provider = ChatProvider("openrouter", "secret", "gpt", "https://llm.test/chat", {"X-Title": "app"})
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=None)  # type: ignore[arg-type]
    return RemoteLlm(provider, client, ExecutionLimits(**({"retry_base_delay_ms": 1} | limits)))


async def test_remote_llm_request_and_response() -> None:
    sent: list[httpx.Request] = []

    def handler(http_request: httpx.Request) -> httpx.Response:
        sent.append(http_request)
        return completion(" texto  recuperado ")

    llm = remote(handler)
    [response] = await llm.extract_targets([request("PAGE", "x")])
    assert (response.resolved_text, llm.model_version) == ("texto recuperado", "openrouter:gpt")
    assert (sent[0].headers["authorization"], sent[0].headers["x-title"]) == ("Bearer secret", "app")
    body = json.loads(sent[0].content)
    assert (body["model"], body["temperature"]) == ("gpt", 0)
    assert body["messages"][1] == {"role": "user", "content": "recover target-1"}


async def test_remote_llm_limits_concurrency_and_keeps_the_order() -> None:
    running = peak = 0

    async def handler(http_request: httpx.Request) -> httpx.Response:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        return completion(json.loads(http_request.content)["messages"][1]["content"])

    requests = [request("PAGE", "x", f"t{index}") for index in range(5)]
    responses = await remote(handler, max_concurrency=2).extract_targets(requests)
    assert peak == 2
    assert [response.resolved_text for response in responses] == [f"recover t{index}" for index in range(5)]


@pytest.mark.parametrize(
    ("failures", "calls", "resolved"),
    [
        ([429], 2, "ok"),
        ([500, None], 3, "ok"),
        ([503, 503, 503], 3, None),
        ([401], 1, None),
    ],
)
async def test_remote_llm_retries_only_what_may_recover(
    failures: list[int | None], calls: int, resolved: str | None
) -> None:
    """None is a connection error."""
    made = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal made
        made += 1
        if made > len(failures):
            return completion("ok")
        status = failures[made - 1]
        if status is None:
            raise httpx.ConnectError("down")
        return httpx.Response(status)

    [response] = await remote(handler).extract_targets([request("PAGE", "x")])
    assert (made, response.resolved_text) == (calls, resolved)
    assert (response.warning is None) == (resolved is not None)


async def test_remote_llm_gives_up_on_slow_answers() -> None:
    async def handler(_: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return completion("tarde demais")

    llm = remote(handler, request_timeout_ms=5, max_retries=0)
    [response] = await llm.extract_targets([request("PAGE", "x")])
    assert response.warning == "LLM_FALLBACK_UNAVAILABLE"


@pytest.mark.parametrize(
    ("body", "warning"),
    [
        ('{"choices": [{"message": {"content": null}}]}', None),
        ('{"choices": []}', None),
        ("<html>", "LLM_FALLBACK_UNAVAILABLE"),
    ],
)
async def test_answers_without_text(body: str, warning: str | None) -> None:
    llm = remote(lambda _: httpx.Response(200, text=body))
    [response] = await llm.extract_targets([request("PAGE", "x")])
    assert (response.resolved_text, response.warning) == (None, warning)


def test_provider_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HUGGINGFACE_API_KEY", "HUGGINGFACE_MODEL", "HUGGINGFACE_BASE_URL", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert provider_from_env() is None

    monkeypatch.setenv("OPENROUTER_API_KEY", "or-key")
    monkeypatch.setenv("OPENROUTER_SITE_URL", "https://site.test")
    provider = provider_from_env()
    assert provider is not None
    assert (provider.name, provider.model) == ("openrouter", "openai/gpt-4o-mini")
    assert provider.headers == {"X-Title": "document-parser", "HTTP-Referer": "https://site.test"}
    assert "or-key" not in repr(provider)

    monkeypatch.setenv("HUGGINGFACE_API_KEY", "hf-key")
    provider = provider_from_env()
    assert provider is not None
    assert (provider.name, provider.model, provider.url) == ("huggingface", "tgi", HUGGINGFACE_URL)


def test_execution_limits_ignore_invalid_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_MAX_RETRIES", "0")
    monkeypatch.setenv("LLM_MAX_CONCURRENCY", "0")
    monkeypatch.setenv("LLM_REQUEST_TIMEOUT_MS", "abc")
    limits = ExecutionLimits.from_env()
    assert (limits.max_retries, limits.max_concurrency, limits.request_timeout_ms) == (0, 3, 8000)


def test_template_mode_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TEMPLATE_CLASSIFICATION_MODE", raising=False)
    assert template_mode_from_env() == "disabled"
    monkeypatch.setenv("TEMPLATE_CLASSIFICATION_MODE", " Optional ")
    assert template_mode_from_env() == "optional"
    monkeypatch.setenv("TEMPLATE_CLASSIFICATION_MODE", "always")
    with pytest.raises(ValueError, match="Invalid TEMPLATE_CLASSIFICATION_MODE"):
        template_mode_from_env()


async def test_real_worker_has_a_listener(monkeypatch: pytest.MonkeyPatch, real_env: None) -> None:
    worker = worker_from_env()
    assert worker.listener is not None
    await worker.stop()

    monkeypatch.delenv("RABBITMQ_URL")
    with pytest.raises(ValueError, match="RABBITMQ_URL"):
        worker_from_env()


async def test_memory_worker_starts_and_stops_without_a_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WORKER_RUNTIME_MODE", "memory")
    worker = worker_from_env()
    assert worker.listener is None
    await worker.start()
    await worker.stop()


@pytest.mark.native_pdf
async def test_native_tools_read_a_real_pdf() -> None:
    content = PDF_FIXTURE.read_bytes()
    assert await PopplerPdfTools().count_pages(content) == 1
    [rendered] = await DocumentPageRenderer().render("application/pdf", content, 1)
    ocr = await DocumentOcrEngine().extract(rendered)
    assert ocr.confidence > 0.9
    assert ocr.unread_lines == 0
    assert "FlateDecode" not in ocr.text


@pytest.mark.native_pdf
@pytest.mark.parametrize("orientation", [None, 6])
async def test_native_tools_read_a_real_photo(orientation: int | None) -> None:
    [page] = await PopplerPdfTools().render_pages(PDF_FIXTURE.read_bytes())
    expected = await DocumentOcrEngine().extract(RenderedPage(1, image=page))
    photo = Image.open(io.BytesIO(page)).convert("RGB")
    if orientation is not None:
        photo = photo.transpose(Image.Transpose.ROTATE_90)
    [rendered] = await DocumentPageRenderer().render(
        "image/jpeg", encoded(photo, "JPEG", orientation=orientation), 1
    )
    ocr = await DocumentOcrEngine().extract(rendered)
    assert ocr.unread_lines == 0
    words = set(expected.text.split())
    assert len(words & set(ocr.text.split())) > 0.9 * len(words)


def printed_page() -> Image.Image:
    lines = [
        "Relatorio de atendimento da clinica",
        "Paciente Maria Teste da Silva com 42 anos",
        "Queixa principal de dor de cabeca ha tres dias",
        "Medicamento em uso Dipirona 500 mg de 8 em 8 horas",
        "Conduta com repouso e retorno em uma semana",
        "Sem alergias conhecidas a medicamentos",
    ]
    image = Image.new("L", (1240, 1754), 255)
    draw = ImageDraw.Draw(image)
    for index, line in enumerate(lines):
        draw.text((90, 120 + index * 70), line, fill=0, font=ImageFont.load_default(30))
    return image


def faded(image: Image.Image) -> Image.Image:
    """The last three lines too light for Tesseract, the first three untouched."""
    result = image.copy()
    box = (0, 320, 1240, 560)
    result.paste(image.crop(box).point(lambda value: 195 if value < 160 else value), box[:2])
    return result


@pytest.mark.native_pdf
@pytest.mark.parametrize(
    ("damage", "warnings"),
    [
        (lambda image: image, []),
        (lambda image: image.filter(ImageFilter.GaussianBlur(3)), ["OCR_LOW_CONFIDENCE"]),
        (faded, ["OCR_UNREAD_CONTENT"]),
    ],
    ids=["clean", "blurred", "faded"],
)
async def test_real_ocr_tells_when_a_page_was_not_fully_read(
    damage: Callable[[Image.Image], Image.Image], warnings: list[str]
) -> None:
    page = RenderedPage(1, image=encoded(damage(printed_page()), "PNG"))
    ocr = await DocumentOcrEngine().extract(page)
    extraction = PageExtraction(page, ocr, ocr.text, [])
    assert assess_quality([extraction], [], ocr.text)[1] == warnings


@pytest.mark.native_pdf
async def test_broken_pdf_is_a_fatal_failure() -> None:
    with pytest.raises(FatalFailureError):
        await PopplerPdfTools().count_pages(b"not a pdf")
