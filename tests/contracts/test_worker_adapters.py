"""Page rendering, OCR and the worker configuration."""

import io
from collections.abc import Callable, Sequence
from pathlib import Path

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
from document_parser.worker.bootstrap import worker_from_env
from document_parser.worker.extraction.heuristics import assess_quality
from document_parser.worker.extraction.model import PageExtraction, RenderedPage
from document_parser.worker.extraction.pages import DocumentOcrEngine, DocumentPageRenderer, read_marked_text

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
        ("x [[ILLEGIBLE]]", "x [[ILLEGIBLE]]", 0.62),
    ],
)
def test_marked_text_simulates_each_reading_problem(source: str, text: str, confidence: float) -> None:
    ocr = read_marked_text(source)
    assert (ocr.text, ocr.confidence) == (text, confidence)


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
    extraction = PageExtraction(page, ocr, ocr.text)
    assert assess_quality([extraction], ocr.text)[1] == warnings


@pytest.mark.native_pdf
async def test_broken_pdf_is_a_fatal_failure() -> None:
    with pytest.raises(FatalFailureError):
        await PopplerPdfTools().count_pages(b"not a pdf")
