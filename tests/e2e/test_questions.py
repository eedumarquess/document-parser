"""Questions answered by the ink of each option, from the upload to the result."""

import io
from collections.abc import Sequence
from typing import Any

import pytest
from PIL import Image, ImageDraw

from document_parser.worker.bootstrap import WorkerOptions
from document_parser.worker.extraction.model import OcrText, RenderedPage
from document_parser.worker.extraction.pages import DocumentPageRenderer

from .server import Server, StartServer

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
        return OcrText(self.text, 0.9, {}, self.words)


class DrawnPages(DocumentPageRenderer):
    """Pages of a PDF, without Poppler. Images go through the real renderer."""

    def __init__(self, *pages: Image.Image) -> None:
        super().__init__()
        self.pages = pages

    async def render(self, mime_type: str, original: bytes, page_count: int) -> list[RenderedPage]:
        if mime_type != "application/pdf":
            return await super().render(mime_type, original, page_count)
        return [RenderedPage(number, image=png(page)) for number, page in enumerate(self.pages, start=1)]


async def publish(server: Server, *questions: dict[str, Any], fields: Sequence[Any] = ()) -> str:
    draft = {
        "matchingRules": {"requiredAnchors": ["ficha"]},
        "fields": list(fields),
        "questions": list(questions),
    }
    created = await server.http.post("/v1/templates", json={"name": "Ficha", "draft": draft})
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
    assert response.status_code == 202, response.text
    job_id = response.json()["jobId"]
    await server.wait_for(job_id, status)
    return await server.result(job_id)


def points(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {point["key"]: point for point in result["templateMatch"]["points"]}


@pytest.fixture
async def form(start: StartServer) -> Server:
    server: Server = await start(worker=WorkerOptions(ocr=FixedOcr()))
    return server


async def test_single_and_multiple_answers(form: Server) -> None:
    template_id = await publish(form, question("fuma"), question("dor", multiple=True))
    page = draw_page({"fuma": ["Parei"], "dor": ["Nunca", "Sim"]})
    result = await send(form, template_id, page, "COMPLETED")

    assert points(result)["fuma"] == {
        "key": "fuma",
        "label": "Fuma",
        "kind": "QUESTION",
        "required": False,
        "status": "CERTAIN",
        "blank": False,
        "value": "Parei",
        "confidence": 1,
        "engine": "ink",
        "warnings": [],
    }
    assert points(result)["dor"]["value"] == ["Nunca", "Sim"]
    assert result["templateMatch"]["summary"] == {"total": 2, "certain": 2, "doubtful": 0, "unread": 0}
    assert (result["confidence"], result["warnings"], result["payload"]) == (1, [], "FICHA CLINICA")
    assert result["outputVersion"] == "2.0.0"


@pytest.mark.parametrize("struck", [None, ("fuma", "Nunca")])
async def test_two_marks_in_a_single_answer_are_a_doubt(form: Server, struck: tuple[str, str] | None) -> None:
    template_id = await publish(form, question("fuma"), question("sono"))
    page = draw_page({"fuma": ["Nunca", "Sim"], "sono": ["Sim"]}, struck=struck)
    result = await send(form, template_id, page, "PARTIAL")

    point = points(result)["fuma"]
    assert (point["status"], point["reason"], point["candidates"]) == (
        "DOUBTFUL",
        "MULTIPLE_MARKS",
        ["Nunca", "Sim"],
    )
    assert "value" not in point
    assert result["confidence"] == 0.5


@pytest.mark.parametrize("multiple", [False, True])
async def test_every_option_marked_is_never_taken_for_blank(form: Server, multiple: bool) -> None:
    """There is no empty option to compare with, so the ink of all of them is the same."""
    template_id = await publish(form, question("fuma", multiple=multiple))
    result = await send(form, template_id, draw_page({"fuma": OPTIONS}), "PARTIAL")
    point = points(result)["fuma"]
    assert (point["status"], point["blank"], point["reason"]) == ("DOUBTFUL", False, "NO_EMPTY_OPTION")


async def test_faint_mark_is_a_doubt_and_not_a_blank(form: Server) -> None:
    page = draw_page({})
    left, top, _, _ = square(0, 1)
    ImageDraw.Draw(page).line((left + 20, top + 20, left + 40, top + 20), fill=60, width=3)
    template_id = await publish(form, question("fuma"))
    point = points(await send(form, template_id, page, "PARTIAL"))["fuma"]
    assert (point["status"], point["blank"], point["reason"]) == ("DOUBTFUL", False, "UNCLEAR_MARK")


async def test_blank_is_certain_and_only_warns_when_required(form: Server) -> None:
    template_id = await publish(form, question("fuma", required=True), question("dor", multiple=True))
    result = await send(form, template_id, draw_page({}), "COMPLETED")

    required, optional = points(result)["fuma"], points(result)["dor"]
    assert (required["status"], required["blank"], required["warnings"]) == (
        "CERTAIN",
        True,
        ["REQUIRED_BLANK"],
    )
    assert (optional["status"], optional["blank"], optional["warnings"]) == ("CERTAIN", True, [])
    assert "value" not in required
    assert result["warnings"] == ["TEMPLATE_REQUIRED_FIELD_MISSING"]
    assert result["templateMatch"]["missingRequired"] == ["fuma"]


async def test_pdf_with_missing_page_and_few_answers(start: StartServer) -> None:
    pages = DrawnPages(draw_page({}), draw_page({"fuma": ["Sim"]}))
    server: Server = await start(worker=WorkerOptions(renderer=pages, ocr=FixedOcr()))
    template_id = await publish(
        server, question("fuma", page=2), question("sono", page=3), question("dor", page=3)
    )
    result = await send(server, template_id, b"%PDF-1.4 /Type /Page /Type /Page", "PARTIAL")

    assert points(result)["fuma"]["value"] == "Sim"
    assert (points(result)["dor"]["status"], points(result)["dor"]["reason"]) == ("UNREAD", "PAGE_MISSING")
    assert result["templateMatch"]["summary"] == {"total": 3, "certain": 1, "doubtful": 0, "unread": 2}
    assert result["warnings"] == ["TEMPLATE_MOSTLY_UNREAD"]


async def test_job_fails_without_retry_when_nothing_was_read(form: Server) -> None:
    template_id = await publish(form, question("fuma", page=2))
    upload = {"file": ("ficha.png", png(draw_page({})), "image/png")}
    response = await form.http.post("/v1/parsing/jobs", files=upload, data={"templateId": template_id})
    job_id = response.json()["jobId"]
    await form.wait_for(job_id, "FAILED")
    [attempt] = await form.deps.attempts.list_by_job_id(job_id)
    [dead_letter] = await form.deps.dead_letters.list_all()
    assert attempt.status == "MOVED_TO_DLQ"
    assert dead_letter.reason_message == "No point of the template could be read"


async def test_page_without_any_text_is_still_read(start: StartServer) -> None:
    server: Server = await start(worker=WorkerOptions(ocr=FixedOcr("")))
    template_id = await publish(server, question("fuma"))
    result = await send(server, template_id, draw_page({"fuma": ["Sim"]}), "COMPLETED")
    assert points(result)["fuma"]["value"] == "Sim"
    # The warnings of the text are kept, but do not change the status.
    assert result["warnings"] == ["ILLEGIBLE_CONTENT"]


async def test_labelled_fields_are_points_too(start: StartServer) -> None:
    fields = [
        {"key": "nome", "label": "Paciente", "type": "TEXT"},
        {"key": "nascimento", "label": "Nascimento", "type": "DATE"},
        {"key": "peso", "label": "Peso", "type": "NUMBER"},
    ]
    text = "Paciente: Ana Souza\nNascimento: 31/02/2000"
    server: Server = await start(worker=WorkerOptions(ocr=FixedOcr(text)))
    template_id = await publish(server, question("fuma"), fields=fields)
    result = await send(server, template_id, draw_page({"fuma": ["Sim"]}), "PARTIAL")

    read = points(result)
    assert (read["nome"]["status"], read["nome"]["value"], read["nome"]["engine"]) == (
        "CERTAIN",
        "Ana Souza",
        "tesseract",
    )
    assert (read["nascimento"]["status"], read["nascimento"]["reason"], read["nascimento"]["rawValue"]) == (
        "DOUBTFUL",
        "INVALID_VALUE",
        "31/02/2000",
    )
    assert (read["peso"]["status"], read["peso"]["reason"]) == ("UNREAD", "VALUE_NOT_FOUND")
    assert result["confidence"] == 0.5


async def test_field_from_a_page_the_ocr_doubted_is_a_doubt(start: StartServer) -> None:
    ocr = FixedOcr("Paciente: Ana Souza", words=(0.9, 0.3, 0.2))
    server: Server = await start(worker=WorkerOptions(ocr=ocr))
    template_id = await publish(server, fields=[{"key": "nome", "label": "Paciente", "type": "TEXT"}])
    point = points(await send(server, template_id, draw_page({}), "PARTIAL"))["nome"]
    assert (point["status"], point["reason"], point["value"]) == ("DOUBTFUL", "LOW_CONFIDENCE", "Ana Souza")


async def test_invalid_question_is_rejected_with_its_name(form: Server) -> None:
    draft = {"questions": [question("fuma", read=[{"engine": "ink", "params": {"limite": 1}}])]}
    response = await form.http.post("/v1/templates", json={"name": "Ficha", "draft": draft})
    assert response.status_code == 400
    assert response.json() == {
        "errorCode": "VALIDATION_ERROR",
        "message": "Question 'fuma': questions[0].read[0].params.limite is not a parameter of ink",
        "metadata": {"field": "questions[0].read[0].params.limite", "key": "fuma"},
    }


@pytest.mark.native_pdf
async def test_real_pdf(start: StartServer) -> None:
    """Poppler renders the page: the positions are fractions, so the resolution does not matter."""
    server: Server = await start(worker=WorkerOptions(ocr=FixedOcr()))
    template_id = await publish(server, question("fuma"), question("sono"), question("dor", multiple=True))
    output = io.BytesIO()
    draw_page({"fuma": ["Sim"], "dor": ["Nunca", "Parei"]}).save(output, "PDF", resolution=110)
    result = await send(server, template_id, output.getvalue(), "COMPLETED")
    read = points(result)
    assert (read["fuma"]["value"], read["dor"]["value"]) == ("Sim", ["Nunca", "Parei"])
    assert read["sono"]["blank"] is True
