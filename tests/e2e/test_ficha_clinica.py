"""The example template of the repository, read on an invented form drawn from its own positions."""

import json
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from document_parser.infrastructure.native_tools import RecognizedWord
from document_parser.worker.bootstrap import WorkerOptions
from document_parser.worker.extraction.model import OcrText, RenderedPage

from .form import SIZE, DrawnPages, points, send
from .server import StartServer

EXAMPLE = Path(__file__).parents[2] / "examples" / "ficha-clinica.json"
SHIFT = (12, -9)
PAGES = 4


def answers(questions: list[dict[str, Any]]) -> dict[str, Any]:
    """Every third question is blank, and the others take turns on the options."""
    chosen: dict[str, Any] = {}
    for index, question in enumerate(questions):
        values = [option["value"] for option in question["options"]]
        if index % 3 == 2:
            chosen[question["key"]] = None
        elif question.get("multiple"):
            chosen[question["key"]] = values[::3]
        else:
            chosen[question["key"]] = values[index % len(values)]
    return chosen


def draw(questions: list[dict[str, Any]], chosen: dict[str, Any]) -> list[Image.Image]:
    pages = [Image.new("L", SIZE, 235) for _ in range(PAGES)]
    for question in questions:
        answer = chosen[question["key"]]
        marked = answer if isinstance(answer, list) else [answer]
        for option in question["options"]:
            box = option["position"]["box"]
            left, right = (round(x * SIZE[0]) + SHIFT[0] for x in box[::2])
            top, bottom = (round(y * SIZE[1]) + SHIFT[1] for y in box[1::2])
            pen = ImageDraw.Draw(pages[option["position"]["page"] - 1])
            pen.rectangle((left, top, right, bottom), outline=30, width=2)
            if option["value"] in marked:
                pen.line((left + 3, top + 3, right - 3, bottom - 3), fill=40, width=4)
                pen.line((left + 3, bottom - 3, right - 3, top + 3), fill=40, width=4)
    return pages


class LabelOcr:
    """Finds the labels of the template, out of place as the page is."""

    def __init__(self, anchors: list[dict[str, Any]]) -> None:
        self.anchors = anchors

    async def extract(self, page: RenderedPage) -> OcrText:
        words = []
        for anchor in self.anchors:
            if anchor["page"] == page.page_number:
                x, y = (round(place * side) for place, side in zip(anchor["at"], SIZE, strict=True))
                corner = (x + SHIFT[0] - 40, y + SHIFT[1] - 8)
                words.append(RecognizedWord(anchor["text"], 0.9, (*corner, 80, 16)))
        return OcrText("FICHA CLINICA", 0.9, {}, tuple(words))


async def test_every_question_of_the_example_is_answered(start: StartServer) -> None:
    example = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    questions = example["draft"]["questions"]
    [align] = example["draft"]["stages"]
    chosen = answers(questions)
    options = WorkerOptions(
        renderer=DrawnPages(*draw(questions, chosen)), ocr=LabelOcr(align["params"]["anchors"])
    )
    server = await start(worker=options)

    created = await server.http.post("/v1/templates", json=example)
    assert created.status_code == 201, created.text
    template_id = created.json()["templateId"]
    published = await server.http.post(f"/v1/templates/{template_id}/versions/1/publish")
    assert published.status_code == 200, published.text

    result = await send(server, template_id, b"%PDF-1.4" + b" /Type /Page" * PAGES, "COMPLETED")
    assert result["templateMatch"]["summary"] == {"total": 49, "certain": 49, "doubtful": 0, "unread": 0}
    assert {key: point.get("value") for key, point in points(result).items()} == chosen
