"""A drawn form with questions, and the way it is published, sent and read by the tests."""

import io
from collections.abc import Sequence
from typing import Any

from PIL import Image, ImageDraw

from document_parser.infrastructure.native_tools import RecognizedWord
from document_parser.kernel.constants import DEFAULT_PAGE_DPI
from document_parser.worker.extraction.model import OcrText, RenderedPage
from document_parser.worker.extraction.pages import DocumentPageRenderer

from .server import Server

SIZE = (1240, 1754)
OPTIONS = ("Nunca", "Parei", "Sim")
QUESTIONS = ("fuma", "sono", "dor")


def square(question: int, option: int) -> tuple[int, int, int, int]:
    left, top = 200 + 300 * option, 300 + 200 * question
    return left, top, left + 60, top + 40


def draw_page(marks: dict[str, Sequence[str]], *, struck: tuple[str, str] | None = None) -> Image.Image:
    """A form with three questions of three options, crossed where asked."""
    page = Image.new("L", SIZE, 235)
    draw = ImageDraw.Draw(page)
    for row, question in enumerate(QUESTIONS):
        for column, option in enumerate(OPTIONS):
            left, top, right, bottom = square(row, column)
            draw.rectangle((left, top, right, bottom), outline=30, width=2)
            if option in marks.get(question, ()):
                draw.line((left + 5, top + 5, right - 5, bottom - 5), fill=40, width=5)
                draw.line((left + 5, bottom - 5, right - 5, top + 5), fill=40, width=5)
            if struck == (question, option):
                draw.line((left - 20, top + 20, right + 20, top + 20), fill=40, width=4)
    return page


def png(page: Image.Image) -> bytes:
    output = io.BytesIO()
    page.save(output, "PNG")
    return output.getvalue()


def question(key: str, page: int = 1, **changes: Any) -> dict[str, Any]:
    row = QUESTIONS.index(key)
    options = []
    for column, value in enumerate(OPTIONS):
        left, top, right, bottom = square(row, column)
        box = [left / SIZE[0], top / SIZE[1], right / SIZE[0], bottom / SIZE[1]]
        options.append({"value": value, "position": {"page": page, "box": box}})
    return {"key": key, "label": key.title(), "options": options} | changes


class FixedOcr:
    def __init__(self, text: str = "FICHA CLINICA", words: tuple[float, ...] = ()) -> None:
        self.text = text
        self.words = words

    async def extract(self, page: RenderedPage) -> OcrText:
        words = tuple(RecognizedWord("x", confidence, (0, 0, 9, 9)) for confidence in self.words)
        return OcrText(self.text, 0.9, {}, words)


class DrawnPages(DocumentPageRenderer):
    """Pages of a PDF without Poppler, drawn at the default resolution. Images use the real renderer."""

    def __init__(self, *pages: Image.Image) -> None:
        super().__init__()
        self.pages = pages

    async def render(
        self, mime_type: str, original: bytes, page_count: int, dpi: int = DEFAULT_PAGE_DPI
    ) -> list[RenderedPage]:
        if mime_type != "application/pdf":
            return await super().render(mime_type, original, page_count, dpi)
        pages = [
            page
            if dpi == DEFAULT_PAGE_DPI
            else page.resize((page.width * dpi // DEFAULT_PAGE_DPI, page.height * dpi // DEFAULT_PAGE_DPI))
            for page in self.pages
        ]
        return [RenderedPage(number, image=png(page)) for number, page in enumerate(pages, start=1)]


async def publish(
    server: Server,
    *questions: dict[str, Any],
    fields: Sequence[Any] = (),
    stages: Sequence[Any] = (),
    name: str = "Ficha",
) -> str:
    draft = {
        "stages": list(stages),
        "matchingRules": {"requiredAnchors": ["ficha"]},
        "fields": list(fields),
        "questions": list(questions),
    }
    created = await server.http.post("/v1/templates", json={"name": name, "draft": draft})
    assert created.status_code == 201, created.text
    template_id: str = created.json()["templateId"]
    published = await server.http.post(f"/v1/templates/{template_id}/versions/1/publish")
    assert published.status_code == 200, published.text
    return template_id


async def send(server: Server, template_id: str, page: Image.Image | bytes, status: str) -> dict[str, Any]:
    if isinstance(page, bytes):
        upload = ("ficha.pdf", page, "application/pdf")
    else:
        upload = ("ficha.png", png(page), "image/png")
    response = await server.http.post(
        "/v1/parsing/jobs", files={"file": upload}, data={"templateId": template_id}
    )
    assert response.status_code in (201, 202), response.text
    job_id = response.json()["jobId"]
    await server.wait_for(job_id, status)
    return await server.result(job_id)


def points(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {point["key"]: point for point in result["templateMatch"]["points"]}
