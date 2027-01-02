"""Fields read where the template says they are, from the upload to the result."""

import io
from typing import Any

import pytest
from PIL import Image, ImageDraw, ImageFont

from document_parser.worker.bootstrap import WorkerOptions

from .form import (
    SIZE,
    DrawnPages,
    FixedOcr,
    WidthOcr,
    draw_fields,
    draw_page,
    field_box,
    fill,
    points,
    positioned_field,
    publish,
    question,
    send,
    square,
)
from .server import Server, StartServer
from .test_alignment import PDF, PDF_PAGE, PrintedOcr, align, printed, scanned


async def test_values_have_the_format_of_their_type(start: StartServer) -> None:
    ocr = WidthOcr({60: ("24,5", 0.95), 120: ("03/04/2002", 0.96), 200: ("Ana Exemplo", 0.93)})
    server: Server = await start(worker=WorkerOptions(ocr=FixedOcr(), point_ocr=ocr))
    fields = [
        positioned_field(0, "nome", "TEXT"),
        positioned_field(1, "nascimento", "DATE"),
        positioned_field(2, "peso", "NUMBER"),
    ]
    page = draw_fields(3, draw_page({"fuma": ["Sim"]}))
    for row, width in enumerate((200, 120, 60)):
        fill(page, row, width)
    result = await send(server, await publish(server, question("fuma"), fields=fields), page, "COMPLETED")

    read = points(result)
    assert list(read) == ["nome", "nascimento", "peso", "fuma"]
    assert read["nascimento"] == {
        "key": "nascimento",
        "label": "Nascimento",
        "kind": "FIELD",
        "required": False,
        "status": "CERTAIN",
        "blank": False,
        "value": "2002-04-03",
        "rawValue": "03/04/2002",
        "confidence": 0.96,
        "engine": "tesseract",
        "warnings": [],
    }
    assert (read["nome"]["value"], read["nome"]["confidence"]) == ("Ana Exemplo", 0.93)
    assert read["peso"]["value"] == 24.5
    assert (read["fuma"]["value"], read["fuma"]["engine"]) == ("Sim", "ink")
    assert result["templateMatch"]["summary"] == {"total": 4, "certain": 4, "doubtful": 0, "unread": 0}


async def test_engine_comes_from_the_point_or_from_the_default(start: StartServer) -> None:
    """The default only reaches the points its engine can read: the questions are still read by ink."""
    ocr = WidthOcr({60: ("24", 0.95), 200: ("Ana", 0.95)})
    server: Server = await start(worker=WorkerOptions(ocr=FixedOcr(), point_ocr=ocr))
    own = {"singleLine": True, "allowedCharacters": "0123456789"}
    fields = [
        positioned_field(0, "nome", "TEXT"),
        positioned_field(1, "idade", "NUMBER", read=[{"engine": "tesseract", "params": own}]),
    ]
    page = draw_fields(2, draw_page({"fuma": ["Sim"]}))
    fill(page, 0, 200)
    fill(page, 1, 60)
    default = [{"engine": "tesseract", "params": {"language": "eng"}}]
    template_id = await publish(server, question("fuma"), fields=fields, default_read=default)
    read = points(await send(server, template_id, page, "COMPLETED"))
    assert (read["nome"]["value"], read["idade"]["value"], read["fuma"]["value"]) == ("Ana", 24, "Sim")
    assert ocr.calls["Ana"].to_document() == {"language": "eng", "singleLine": False}
    assert ocr.calls["24"].to_document() == {"language": "por"} | own


async def test_default_of_the_questions_does_not_reach_the_fields(start: StartServer) -> None:
    ocr = WidthOcr({200: ("Ana", 0.95)})
    server: Server = await start(worker=WorkerOptions(ocr=FixedOcr(), point_ocr=ocr))
    page = draw_fields(1)
    fill(page, 0, 200)
    left, top, right, bottom = square(0, 1)
    circle = (left - 8, top - 8, right + 8, bottom + 8)
    ImageDraw.Draw(page).rounded_rectangle(circle, radius=15, outline=40, width=4)
    default = [{"engine": "ink", "params": {"around": 0}}]  # does not look for circles
    template_id = await publish(
        server, question("fuma"), fields=[positioned_field(0, "nome", "TEXT")], default_read=default
    )
    read = points(await send(server, template_id, page, "COMPLETED"))
    assert (read["nome"]["value"], read["fuma"]["blank"]) == ("Ana", True)
    assert ocr.calls["Ana"].to_document() == {"language": "por", "singleLine": False}


@pytest.mark.parametrize(
    ("kind", "text", "confidence", "reason", "value"),
    [
        ("DATE", "31/02/2000", 0.97, "INVALID_VALUE", None),
        ("NUMBER", "2A", 0.97, "INVALID_VALUE", None),
        ("TEXT", "Femnmo", 0.86, "LOW_CONFIDENCE", "Femnmo"),
        ("DATE", "03/04/2002", 0.5, "LOW_CONFIDENCE", "2002-04-03"),
        ("DATE", "03/04/74", 0.97, "LOW_CONFIDENCE", "2074-04-03"),
        ("NUMBER", "24 3", 0.97, "LOW_CONFIDENCE", 243),
    ],
)
async def test_what_is_not_sure_is_a_doubt_with_the_reason(
    start: StartServer, kind: str, text: str, confidence: float, reason: str, value: Any
) -> None:
    ocr = WidthOcr({100: (text, confidence)})
    server: Server = await start(worker=WorkerOptions(ocr=FixedOcr(), point_ocr=ocr))
    page = draw_fields(1)
    fill(page, 0, 100)
    template_id = await publish(server, fields=[positioned_field(0, "campo", kind)])
    point = points(await send(server, template_id, page, "PARTIAL"))["campo"]
    assert (point["status"], point["reason"], point["rawValue"]) == ("DOUBTFUL", reason, text)
    assert point.get("value") == value
    assert point["blank"] is False
    assert "cropUrl" in point


async def test_blank_field_is_certain_and_only_warns_when_required(start: StartServer) -> None:
    """The printed line under the field and the dirt of the scan are not writing."""
    server: Server = await start(worker=WorkerOptions(ocr=FixedOcr(), point_ocr=WidthOcr({})))
    page = draw_fields(3)
    left, top, _, _ = field_box(1)
    for speck in range(6):
        ImageDraw.Draw(page).point((left + 30 + 50 * speck, top + 5 + 3 * speck), fill=0)
    kinds = ("TEXT", "DATE", "NUMBER")
    fields = [positioned_field(row, f"campo{row}", kind) for row, kind in enumerate(kinds)]
    fields[0]["required"] = True
    result = await send(server, await publish(server, fields=fields), page, "COMPLETED")
    read = points(result)
    assert [(point["status"], point["blank"]) for point in read.values()] == [("CERTAIN", True)] * 3
    assert all("value" not in point and "reason" not in point for point in read.values())
    assert [point["warnings"] for point in read.values()] == [["REQUIRED_BLANK"], [], []]
    assert result["templateMatch"]["missingRequired"] == ["campo0"]


@pytest.mark.parametrize("ink", [40, 205])
async def test_writing_that_cannot_be_read_is_not_taken_for_blank(start: StartServer, ink: int) -> None:
    """Nobody reads the scribble, and the weak pencil does not even get to the OCR."""
    ocr = WidthOcr({100: ("—", 0.97)})
    server: Server = await start(worker=WorkerOptions(ocr=FixedOcr(), point_ocr=ocr))
    page = draw_fields(2)
    fill(page, 0, 100, ink=ink)
    fields = [positioned_field(0, "nome", "TEXT"), positioned_field(1, "cargo", "TEXT")]
    read = points(await send(server, await publish(server, fields=fields), page, "PARTIAL"))
    assert (read["nome"]["status"], read["nome"]["reason"]) == ("UNREAD", "ILLEGIBLE")
    assert read["nome"]["blank"] is False
    assert read["cargo"]["blank"] is True
    assert bool(ocr.calls) == (ink == 40)


async def test_minus_sign_is_not_taken_for_dirt(start: StartServer) -> None:
    ocr = WidthOcr({56: ("5", 0.95), 67: ("-5", 0.95)})
    server: Server = await start(worker=WorkerOptions(ocr=FixedOcr(), point_ocr=ocr))
    page = draw_fields(1)
    fill(page, 0, 60)
    left, top, _, _ = field_box(0)
    ImageDraw.Draw(page).line((left, top + 15, left + 5, top + 15), fill=40, width=1)
    template_id = await publish(server, fields=[positioned_field(0, "graus", "NUMBER")])
    assert points(await send(server, template_id, page, "COMPLETED"))["graus"]["value"] == -5


CLEAN = {"stage": "clean", "engine": "median-filter"}


async def test_cleaning_keeps_the_field_that_reads_the_same(start: StartServer) -> None:
    ocr = WidthOcr({200: ("Ana", 0.95)})
    server: Server = await start(worker=WorkerOptions(ocr=FixedOcr(), point_ocr=ocr))
    page = draw_fields(2)
    fill(page, 0, 200)
    fields = [positioned_field(0, "nome", "TEXT"), positioned_field(1, "cargo", "TEXT")]
    template_id = await publish(server, fields=fields, stages=[CLEAN])
    read = points(await send(server, template_id, page, "COMPLETED"))
    assert (read["nome"]["value"], read["cargo"]["blank"]) == ("Ana", True)


async def test_cleaning_never_changes_a_value_without_a_doubt(start: StartServer) -> None:
    """The filter takes away the thin minus sign, and the number would be another one."""
    ocr = WidthOcr({56: ("5", 0.95), 67: ("-5", 0.95)})
    server: Server = await start(worker=WorkerOptions(ocr=FixedOcr(), point_ocr=ocr))
    page = draw_fields(1)
    fill(page, 0, 60)
    left, top, _, _ = field_box(0)
    ImageDraw.Draw(page).line((left, top + 15, left + 5, top + 15), fill=40, width=1)
    template_id = await publish(server, fields=[positioned_field(0, "graus", "NUMBER")], stages=[CLEAN])
    point = points(await send(server, template_id, page, "PARTIAL"))["graus"]
    assert (point["status"], point["reason"], point["value"]) == ("DOUBTFUL", "LOW_CONFIDENCE", 5)
    assert "cropUrl" in point


@pytest.mark.parametrize(("text", "status"), [("Ana", "DOUBTFUL"), ("—", "UNREAD")])
async def test_field_erased_by_the_cleaning_is_not_blank(start: StartServer, text: str, status: str) -> None:
    ocr = WidthOcr({100: (text, 0.95)})
    server: Server = await start(worker=WorkerOptions(ocr=FixedOcr(), point_ocr=ocr))
    page = draw_fields(2)
    left, top, _, _ = field_box(0)
    for height in (10, 14, 18):
        ImageDraw.Draw(page).line((left + 10, top + height, left + 110, top + height), fill=40, width=1)
    fields = [positioned_field(0, "nome", "TEXT"), positioned_field(1, "cargo", "TEXT")]
    template_id = await publish(server, fields=fields, stages=[CLEAN])
    point = points(await send(server, template_id, page, "PARTIAL"))["nome"]
    assert (point["status"], point["blank"]) == (status, False)
    assert point.get("value") == ("Ana" if text == "Ana" else None)


async def test_value_that_does_not_fit_in_the_field_is_a_doubt(start: StartServer) -> None:
    ocr = WidthOcr({390: ("Ana Exemplo da Sil", 0.97)})
    server: Server = await start(worker=WorkerOptions(ocr=FixedOcr(), point_ocr=ocr))
    page = draw_fields(1)
    _, top, right, _ = field_box(0)
    fill(page, 0, 380)
    ImageDraw.Draw(page).line((right - 20, top + 15, right + 30, top + 15), fill=40, width=4)
    template_id = await publish(server, fields=[positioned_field(0, "nome", "TEXT")])
    point = points(await send(server, template_id, page, "PARTIAL"))["nome"]
    assert (point["status"], point["reason"]) == ("DOUBTFUL", "LOW_CONFIDENCE")


async def test_field_without_a_position_is_still_found_by_its_label(start: StartServer) -> None:
    ocr = WidthOcr({200: ("Ana", 0.95)})
    text = "Peso: 62,5  Nome: outra pessoa"
    server: Server = await start(worker=WorkerOptions(ocr=FixedOcr(text), point_ocr=ocr))
    fields = [
        {"key": "peso", "label": "Peso", "type": "NUMBER"},
        positioned_field(0, "nome", "TEXT"),
        {"key": "altura", "label": "Altura", "type": "NUMBER"},
    ]
    page = draw_fields(1)
    fill(page, 0, 200)
    read = points(await send(server, await publish(server, fields=fields), page, "PARTIAL"))
    assert list(read) == ["peso", "nome", "altura"]
    assert (read["peso"]["value"], read["nome"]["value"]) == (62.5, "Ana")
    assert (read["altura"]["status"], read["altura"]["reason"]) == ("UNREAD", "VALUE_NOT_FOUND")


@pytest.mark.parametrize(("tilt", "shift"), [(0, (45, -30)), (-2, (20, 25))])
async def test_field_follows_the_page_that_moved_in_the_scanner(
    start: StartServer, tilt: float, shift: tuple[int, int]
) -> None:
    ocr = WidthOcr({120: ("03/04/2002", 0.95), 200: ("Ana", 0.95)})
    options = WorkerOptions(ocr=PrintedOcr(printed(tilt, shift)), alignment_retry_ocr=None, point_ocr=ocr)
    server: Server = await start(worker=options)
    page = draw_fields(3)
    fill(page, 0, 200)
    fill(page, 1, 120)
    kinds = ("TEXT", "DATE", "TEXT")
    fields = [positioned_field(row, f"campo{row}", kind) for row, kind in enumerate(kinds)]
    template_id = await publish(server, fields=fields, stages=[align(1)])
    read = points(await send(server, template_id, scanned(page, tilt, shift), "COMPLETED"))
    assert [point.get("value") for point in read.values()] == ["Ana", "2002-04-03", None]


async def test_field_of_a_page_that_does_not_fit_or_does_not_exist_is_not_read(start: StartServer) -> None:
    pages = DrawnPages(draw_page({"fuma": ["Sim"]}), draw_fields(1))
    ocr = PrintedOcr(printed(), printed(labels={}))
    options = WorkerOptions(renderer=pages, ocr=ocr, alignment_retry_ocr=None, point_ocr=WidthOcr({}))
    server: Server = await start(worker=options)
    fields = [positioned_field(0, "nome", "TEXT", page=2), positioned_field(0, "cargo", "TEXT", page=3)]
    template_id = await publish(server, question("fuma"), fields=fields, stages=[align(1, 2, 3)])
    read = points(await send(server, template_id, PDF + PDF_PAGE * 2, "PARTIAL"))
    assert [(read[key]["status"], read[key]["reason"]) for key in ("nome", "cargo")] == [
        ("UNREAD", "PAGE_NOT_ALIGNED"),
        ("UNREAD", "PAGE_MISSING"),
    ]
    assert read["fuma"]["value"] == "Sim"


async def test_image_of_a_doubt_shows_the_field_and_not_the_page(start: StartServer) -> None:
    ocr = WidthOcr({200: ("Ana", 0.3)})
    server: Server = await start(worker=WorkerOptions(ocr=FixedOcr(), point_ocr=ocr))
    page = draw_fields(1)
    fill(page, 0, 200)
    template_id = await publish(server, fields=[positioned_field(0, "nome", "TEXT")])
    point = points(await send(server, template_id, page, "PARTIAL"))["nome"]
    response = await server.http.get(point["cropUrl"])
    assert response.status_code == 200
    crop = Image.open(io.BytesIO(response.content))
    left, top, right, bottom = field_box(0)
    assert right - left < crop.width < SIZE[0]
    assert bottom - top < crop.height < SIZE[1] / 5
    assert min(crop.convert("L").tobytes()) < 60  # the writing is in it


async def test_invalid_field_is_refused_with_its_name(start: StartServer) -> None:
    server: Server = await start()
    wrong = positioned_field(0, "nome", "TEXT", read=[{"engine": "ink"}])
    response = await server.http.post("/v1/templates", json={"name": "Ficha", "draft": {"fields": [wrong]}})
    assert response.status_code == 400
    assert response.json() == {
        "errorCode": "VALIDATION_ERROR",
        "message": "Field 'nome': fields[0].read[0].engine must be tesseract",
        "metadata": {"field": "fields[0].read[0].engine", "key": "nome"},
    }


@pytest.mark.native_pdf
async def test_real_tesseract_reads_the_fields(start: StartServer) -> None:
    server: Server = await start(worker=WorkerOptions(ocr=FixedOcr()))
    page = draw_fields(4)
    for row, text in enumerate(("AUXILIAR DE ESTOQUE", "15/01/1988", "38")):
        left, top, _, _ = field_box(row)
        ImageDraw.Draw(page).text((left + 8, top + 5), text, font=ImageFont.load_default(17), fill=40)
    digits = [{"engine": "tesseract", "params": {"singleLine": True, "allowedCharacters": "0123456789/"}}]
    fields = [
        positioned_field(0, "cargo", "TEXT"),
        positioned_field(1, "nascimento", "DATE", read=digits),
        positioned_field(2, "idade", "NUMBER", read=digits),
        positioned_field(3, "saida", "DATE"),
    ]
    default = [{"engine": "tesseract", "params": {"singleLine": True}}]
    template_id = await publish(server, fields=fields, default_read=default)
    read = points(await send(server, template_id, page, "COMPLETED"))
    assert [point.get("value") for point in read.values()] == ["AUXILIAR DE ESTOQUE", "1988-01-15", 38, None]
    assert read["saida"]["blank"] is True
