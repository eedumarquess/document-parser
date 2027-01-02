"""Pages out of place, fitted by the printed labels before they are read."""

import cmath
import math
from collections.abc import Mapping
from typing import Any

import pytest
from PIL import Image, ImageDraw, ImageFont

from document_parser.infrastructure.native_tools import RecognizedWord
from document_parser.worker.bootstrap import WorkerOptions
from document_parser.worker.extraction.model import OcrText, RenderedPage

from .form import SIZE, DrawnPages, draw_page, png, points, publish, question, send
from .server import Server, StartServer

PDF = b"%PDF-1.4"
PDF_PAGE = b" /Type /Page"
# Center of each label on the straight page, in pixels.
LABELS = {
    "FICHA CLÍNICA": (620, 90),
    "Hábitos": (250, 230),
    "Descanso": (900, 230),
    "Funcionário (Nome)": (260, 850),
    "Assinatura": (950, 860),
    "Observações": (300, 1200),
    "Médico": (900, 1220),
}
MARKS = {"fuma": ["Parei"], "sono": [], "dor": ["Nunca", "Sim"]}
ANSWERS = (question("fuma"), question("sono"), question("dor", multiple=True))


def align(*pages: int, labels: Mapping[str, tuple[int, int]] = LABELS, **params: Any) -> dict[str, Any]:
    anchors = [
        {"text": text, "page": page, "at": [x / SIZE[0], y / SIZE[1]]}
        for page in pages
        for text, (x, y) in labels.items()
    ]
    return {"stage": "align", "engine": "anchor-alignment", "params": {"anchors": anchors} | params}


def scanned(page: Image.Image, tilt: float = 0, shift: tuple[int, int] = (0, 0)) -> Image.Image:
    return page.rotate(tilt, Image.Resampling.BICUBIC, translate=shift, fillcolor=235)


def printed(
    tilt: float = 0,
    shift: tuple[int, int] = (0, 0),
    labels: Mapping[str, tuple[int, int]] = LABELS,
) -> tuple[RecognizedWord, ...]:
    """What the OCR finds on that page. It misses accents and the labels that left the page."""
    middle = complex(*SIZE) / 2
    words = [RecognizedWord("ruido", 0.3, (5, 5, 20, 10))]
    for text, center in labels.items():
        place = (complex(*center) - middle) * cmath.rect(1, -math.radians(tilt)) + middle + complex(*shift)
        if not (0 < place.real < SIZE[0] and 0 < place.imag < SIZE[1]):
            continue
        pieces = text.replace("Í", "I").split()
        for index, piece in enumerate(pieces):
            left = round(place.real) - 50 * len(pieces) + 100 * index
            words.append(RecognizedWord(piece, 0.9, (left, round(place.imag) - 10, 100, 20)))
    return tuple(words)


class PrintedOcr:
    """The words of each page, in order."""

    def __init__(self, *pages: tuple[RecognizedWord, ...], text: str = "FICHA CLINICA") -> None:
        self.pages = pages
        self.text = text

    async def extract(self, page: RenderedPage) -> OcrText:
        return OcrText(self.text, 0.9, {}, self.pages[page.page_number - 1])


class RetryOcr:
    """What the second OCR pass finds, regardless of the image: counts how many times it is tried."""

    def __init__(self, words: tuple[RecognizedWord, ...] = ()) -> None:
        self.words = words
        self.calls = 0

    async def recognize(self, image: bytes) -> tuple[RecognizedWord, ...]:
        self.calls += 1
        return self.words


def reading(result: dict[str, Any]) -> list[tuple[Any, ...]]:
    return [
        (point["key"], point["status"], point["blank"], point.get("value"))
        for point in result["templateMatch"]["points"]
    ]


@pytest.mark.parametrize(
    ("tilt", "shift", "without_labels"),
    [
        (0, (45, -30), "COMPLETED"),  # wrong answers that look right
        (2, (0, 0), "PARTIAL"),
        (-3, (20, 25), "PARTIAL"),
        (5, (0, 0), "PARTIAL"),
    ],
)
async def test_page_out_of_place_has_the_answers_of_the_straight_one(
    start: StartServer, tilt: float, shift: tuple[int, int], without_labels: str
) -> None:
    server: Server = await start(
        worker=WorkerOptions(ocr=PrintedOcr(printed(tilt, shift)), alignment_retry_ocr=None)
    )
    page = scanned(draw_page(MARKS), tilt, shift)
    template_id = await publish(server, *ANSWERS, stages=[align(1)])
    result = await send(server, template_id, page, "COMPLETED")
    assert reading(result) == [
        ("fuma", "CERTAIN", False, "Parei"),
        ("sono", "CERTAIN", True, None),
        ("dor", "CERTAIN", False, ["Nunca", "Sim"]),
    ]

    template_id = await publish(server, *ANSWERS, name="Sem rótulos")
    assert reading(await send(server, template_id, page, without_labels)) != reading(result)


def only(*names: str) -> dict[str, tuple[int, int]]:
    return {name: LABELS[name] for name in names}


ELSEWHERE = {name: place for name, place in zip(LABELS, reversed(LABELS.values()), strict=True)}
AT_THE_TOP = {name: (150 + 150 * index, 60 + 15 * (index % 2)) for index, name in enumerate(LABELS)}


@pytest.mark.parametrize(
    ("template_labels", "found"),
    [
        (LABELS, only("Hábitos", "Descanso", "Assinatura", "Médico")),
        (LABELS, ELSEWHERE),
        (LABELS, {}),
        (AT_THE_TOP, AT_THE_TOP),
    ],
    ids=[
        "perfect fit of too few labels",
        "labels in other places",
        "no labels",
        "labels far from the questions",
    ],
)
async def test_points_of_a_page_that_does_not_fit_are_not_read(
    start: StartServer,
    template_labels: Mapping[str, tuple[int, int]],
    found: Mapping[str, tuple[int, int]],
) -> None:
    ocr = PrintedOcr(printed(), printed(labels=found))
    pages = DrawnPages(draw_page(MARKS), draw_page(MARKS))
    server: Server = await start(worker=WorkerOptions(renderer=pages, ocr=ocr, alignment_retry_ocr=None))
    stage = align(1)
    stage["params"]["anchors"] += align(2, labels=template_labels)["params"]["anchors"]
    template_id = await publish(server, question("fuma"), question("dor", page=2), stages=[stage])
    result = await send(server, template_id, PDF + PDF_PAGE * 2, "PARTIAL")

    read = points(result)
    assert (read["fuma"]["status"], read["fuma"]["value"]) == ("CERTAIN", "Parei")
    assert (read["dor"]["status"], read["dor"]["reason"]) == ("UNREAD", "PAGE_NOT_ALIGNED")
    assert "value" not in read["dor"]


async def test_second_ocr_pass_aligns_a_page_the_first_one_could_not(start: StartServer) -> None:
    retry = RetryOcr(printed())
    server: Server = await start(
        worker=WorkerOptions(ocr=PrintedOcr(printed(labels={})), alignment_retry_ocr=retry)
    )
    template_id = await publish(server, *ANSWERS, stages=[align(1)])
    result = await send(server, template_id, draw_page(MARKS), "COMPLETED")
    assert reading(result) == [
        ("fuma", "CERTAIN", False, "Parei"),
        ("sono", "CERTAIN", True, None),
        ("dor", "CERTAIN", False, ["Nunca", "Sim"]),
    ]
    assert retry.calls == 1


async def test_second_ocr_pass_is_not_tried_when_the_first_one_already_fits(start: StartServer) -> None:
    retry = RetryOcr()
    server: Server = await start(worker=WorkerOptions(ocr=PrintedOcr(printed()), alignment_retry_ocr=retry))
    template_id = await publish(server, *ANSWERS, stages=[align(1)])
    await send(server, template_id, draw_page(MARKS), "COMPLETED")
    assert retry.calls == 0


async def test_page_stays_not_aligned_when_the_second_ocr_pass_also_fails(start: StartServer) -> None:
    retry = RetryOcr(printed(labels={}))
    ocr = PrintedOcr(printed(), printed(labels={}))
    pages = DrawnPages(draw_page(MARKS), draw_page(MARKS))
    server: Server = await start(worker=WorkerOptions(renderer=pages, ocr=ocr, alignment_retry_ocr=retry))
    template_id = await publish(server, question("fuma"), question("dor", page=2), stages=[align(1, 2)])
    read = points(await send(server, template_id, PDF + PDF_PAGE * 2, "PARTIAL"))
    assert (read["fuma"]["status"], read["fuma"]["value"]) == ("CERTAIN", "Parei")
    assert (read["dor"]["status"], read["dor"]["reason"]) == ("UNREAD", "PAGE_NOT_ALIGNED")
    assert retry.calls == 1


async def test_job_fails_without_retry_when_no_page_fits(start: StartServer) -> None:
    """Not even the fields of the text are used: the document is not of this template."""
    ocr = PrintedOcr(printed(labels=ELSEWHERE), text="Paciente: Ana Souza")
    server: Server = await start(worker=WorkerOptions(ocr=ocr, alignment_retry_ocr=None))
    fields = [{"key": "nome", "label": "Paciente", "type": "TEXT"}]
    template_id = await publish(server, question("fuma"), fields=fields, stages=[align(1)])
    response = await server.http.post(
        "/v1/parsing/jobs",
        files={"file": ("ficha.png", png(draw_page(MARKS)), "image/png")},
        data={"templateId": template_id},
    )
    job_id = response.json()["jobId"]
    await server.wait_for(job_id, "FAILED")

    [attempt] = await server.deps.attempts.list_by_job_id(job_id)
    [dead_letter] = await server.deps.dead_letters.list_all()
    assert attempt.status == "MOVED_TO_DLQ"
    assert dead_letter.reason_message == (
        "No page fits the chosen template: the document does not seem to be of this template"
    )


async def test_field_is_not_taken_from_a_page_that_does_not_fit(start: StartServer) -> None:
    ocr = PrintedOcr(printed(), printed(labels={}), text="sem campo")
    straight = ocr.extract

    async def extract(page: RenderedPage) -> OcrText:
        read = await straight(page)
        return read if page.page_number == 1 else OcrText("Paciente: Ana Souza", 0.9, {}, read.words)

    ocr.extract = extract  # type: ignore[method-assign]
    pages = DrawnPages(draw_page(MARKS), draw_page(MARKS))
    server: Server = await start(worker=WorkerOptions(renderer=pages, ocr=ocr, alignment_retry_ocr=None))
    fields = [
        {"key": "nome", "label": "Paciente", "type": "TEXT"},
        {"key": "peso", "label": "Peso", "type": "NUMBER"},
    ]
    template_id = await publish(server, question("fuma"), fields=fields, stages=[align(1, 2)])
    read = points(await send(server, template_id, PDF + PDF_PAGE * 2, "PARTIAL"))
    assert (read["nome"]["status"], read["nome"]["reason"]) == ("UNREAD", "PAGE_NOT_ALIGNED")
    assert "value" not in read["nome"]
    assert read["peso"]["reason"] == "VALUE_NOT_FOUND"


async def test_page_the_document_does_not_have(start: StartServer) -> None:
    server: Server = await start(worker=WorkerOptions(ocr=PrintedOcr(printed()), alignment_retry_ocr=None))
    template_id = await publish(server, question("fuma"), question("dor", page=2), stages=[align(1, 2)])
    read = points(await send(server, template_id, draw_page(MARKS), "PARTIAL"))
    assert read["fuma"]["value"] == "Parei"
    assert (read["dor"]["status"], read["dor"]["reason"]) == ("UNREAD", "PAGE_MISSING")


async def test_option_left_out_of_the_scan_is_not_taken_for_blank(start: StartServer) -> None:
    shift = (-230, 0)
    server: Server = await start(
        worker=WorkerOptions(ocr=PrintedOcr(printed(shift=shift)), alignment_retry_ocr=None)
    )
    options = question("sono")["options"]
    template_id = await publish(
        server,
        question("fuma"),  # its first option is out of the page
        question("dor", options=options[1:]),
        stages=[align(1, minAnchors=4)],
    )
    page = scanned(draw_page({"sono": ["Sim"]}), shift=shift)
    read = points(await send(server, template_id, page, "PARTIAL"))
    assert (read["fuma"]["status"], read["fuma"]["reason"]) == ("UNREAD", "OUTSIDE_PAGE")
    assert read["dor"]["value"] == "Sim"


def broken(**anchor: Any) -> dict[str, Any]:
    stage = align(1)
    stage["params"]["anchors"][0] |= anchor
    return stage


@pytest.mark.parametrize(
    ("stages", "message"),
    [
        ([{"stage": "clean"}], "stages[0].stage must be align"),
        ([align(1) | {"engine": "magic"}], "stages[0].engine must be anchor-alignment"),
        ([align(1), align(1)], "stages must be a list with at most the align stage"),
        ([align(1, tolerance=2)], "stages[0].params.tolerance is not a parameter of anchor-alignment"),
        ([align(1, minAnchors=3)], "stages[0].params.minAnchors must be between 4 and 100"),
        ([align(1, minAnchors=8)], "Page 1 has 7 anchors and needs at least 8"),
        ([align(2)], "Page 1 has 0 anchors and needs at least 5"),
        ([align(1, labels={f"Rotulo {n}": (n, n) for n in range(101)})], "Page 1 has more than 100 anchors"),
        ([broken(text="Nº")], "Anchor 'Nº': stages[0].params.anchors[0].text must have at least 3"),
        ([broken(at=[0.1, 1.2])], "Anchor 'FICHA CLÍNICA': stages[0].params.anchors[0].at must have two"),
        (
            [broken(at=[250 / SIZE[0], 230 / SIZE[1]])],
            "Anchor 'Hábitos': another anchor is in the same place",
        ),
        ([broken(page=0)], "stages[0].params.anchors[0].page must be between 1 and 10"),
    ],
)
async def test_invalid_alignment_is_refused_when_saving(
    server: Server, stages: list[dict[str, Any]], message: str
) -> None:
    draft = {"questions": [question("fuma")], "stages": stages}
    response = await server.http.post("/v1/templates", json={"name": "Ficha", "draft": draft})
    assert response.status_code == 400
    assert response.json()["message"].startswith(message)


@pytest.mark.native_pdf
async def test_labels_found_by_the_real_ocr(start: StartServer) -> None:
    texts = {
        "FICHA MODELO": (450, 70),
        "Registro": (200, 220),
        "Descanso": (850, 220),
        "Empresa (Nome)": (150, 840),
        "Assinatura": (900, 850),
        "Data": (260, 1200),
        "Carimbo": (850, 1210),
    }
    page = draw_page(MARKS)
    draw = ImageDraw.Draw(page)
    font = ImageFont.load_default(34)
    labels = {}
    for text, corner in texts.items():
        draw.text(corner, text, font=font, fill=20)
        left, top, right, bottom = draw.textbbox(corner, text, font=font)
        labels[text] = (round((left + right) / 2), round((top + bottom) / 2))
    server: Server = await start(worker=WorkerOptions())
    template_id = await publish(server, *ANSWERS, stages=[align(1, labels=labels)])
    result = await send(server, template_id, scanned(page, 2, (25, -20)), "COMPLETED")
    assert [point.get("value") for point in result["templateMatch"]["points"]] == [
        "Parei",
        None,
        ["Nunca", "Sim"],
    ]
