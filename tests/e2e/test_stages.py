"""The stages listed in the template: their order and parameters change the reading."""

import io
from typing import Any

import pytest
from PIL import Image, ImageDraw

from document_parser.infrastructure.native_tools import RecognizedWord
from document_parser.kernel.constants import DEFAULT_PAGE_DPI
from document_parser.worker.bootstrap import WorkerOptions
from document_parser.worker.extraction.model import OcrText, RenderedPage

from .form import SIZE, DrawnPages, FixedOcr, draw_page, png, points, publish, question, send, square
from .server import Server, StartServer
from .test_alignment import ANSWERS, MARKS, PDF, PDF_PAGE, PrintedOcr, align, printed, reading
from .test_point_crops import open_crop

READ, CHECK = {"stage": "read"}, {"stage": "check"}
DOUBT = {"fuma": ["Parei", "Sim"]}  # two answers where only one is allowed


def render(**params: Any) -> dict[str, Any]:
    return {"stage": "render", "engine": "poppler", "params": params}


def clean(**params: Any) -> dict[str, Any]:
    return {"stage": "clean", "engine": "median-filter", "params": params}


def dirty(page: Image.Image, apart: int = 12) -> Image.Image:
    """Single dark pixels all over the page. With one every 8, no square looks empty."""
    speckled = page.copy()
    for left in range(0, SIZE[0], apart):
        for top in range(0, SIZE[1], apart):
            speckled.putpixel((left, top), 60)
    return speckled


def is_dirty(image: Image.Image) -> bool:
    """Looks at the top of the form, where nothing is printed."""
    darkest = image.convert("L").crop((0, 0, 100, 100)).getextrema()[0]
    return isinstance(darkest, int) and darkest < 100


class OcrThatNeedsACleanPage(PrintedOcr):
    """Finds the labels only when there are no specks."""

    async def extract(self, page: RenderedPage) -> OcrText:
        assert page.image is not None
        read = await super().extract(page)
        if is_dirty(Image.open(io.BytesIO(page.image))):
            return OcrText(read.text, read.confidence, {}, ())
        return read


async def start_with(start: StartServer, ocr: Any, *pages: Image.Image) -> Server:
    server: Server = await start(
        worker=WorkerOptions(renderer=DrawnPages(*pages), ocr=ocr, alignment_retry_ocr=None)
    )
    return server


async def test_listing_the_default_order_reads_like_not_listing_it(start: StartServer) -> None:
    server: Server = await start(worker=WorkerOptions(ocr=PrintedOcr(printed()), alignment_retry_ocr=None))
    page = draw_page(DOUBT | {"dor": ["Nunca", "Sim"]})
    read = []
    for index, stages in enumerate(
        ([align(1)], [render(), align(1), READ, CHECK], [], [render(dpi=DEFAULT_PAGE_DPI), READ, CHECK])
    ):
        template_id = await publish(server, *ANSWERS, stages=stages, name=f"Ficha {index}")
        result = await send(server, template_id, page, "PARTIAL")
        for point in result["templateMatch"]["points"]:
            point.pop("cropUrl", None)
        read.append((result["payload"], result["confidence"], result["templateMatch"]["points"]))
    assert read[0] == read[1] == read[2] == read[3]
    assert [point["status"] for point in read[0][2]] == ["DOUBTFUL", "CERTAIN", "CERTAIN"]


async def test_cleaning_before_the_alignment_helps_to_find_the_labels(start: StartServer) -> None:
    page = dirty(draw_page(MARKS))
    server = await start_with(start, OcrThatNeedsACleanPage(printed()), page)
    template_id = await publish(server, *ANSWERS, stages=[clean(size=3), align(1)])
    result = await send(server, template_id, page, "COMPLETED")
    assert reading(result) == [
        ("fuma", "CERTAIN", False, "Parei"),
        ("sono", "CERTAIN", True, None),
        ("dor", "CERTAIN", False, ["Nunca", "Sim"]),
    ]

    template_id = await publish(server, *ANSWERS, stages=[align(1), clean(size=3)], name="Limpa depois")
    response = await server.http.post(
        "/v1/parsing/jobs",
        files={"file": ("f.png", png(page), "image/png")},
        data={"templateId": template_id},
    )
    await server.wait_for(response.json()["jobId"], "FAILED")


async def test_second_ocr_pass_looks_at_the_cleaned_page(start: StartServer) -> None:
    class Retry:
        async def recognize(self, image: bytes) -> tuple[RecognizedWord, ...]:
            return () if is_dirty(Image.open(io.BytesIO(image))) else printed()

    server: Server = await start(
        worker=WorkerOptions(ocr=PrintedOcr(printed(labels={})), alignment_retry_ocr=Retry())
    )
    template_id = await publish(server, *ANSWERS, stages=[clean(), align(1)])
    await send(server, template_id, dirty(draw_page(MARKS)), "COMPLETED")


@pytest.mark.parametrize("stages", [[align(1), clean()], [clean(), align(1)], [clean()]])
async def test_cleaned_page_is_the_one_that_is_read(start: StartServer, stages: list[dict[str, Any]]) -> None:
    page = dirty(draw_page(MARKS), apart=8)
    server = await start_with(start, PrintedOcr(printed()), page)
    template_id = await publish(server, *ANSWERS, stages=[stage for stage in stages if stage != clean()])
    dirty_answers = points(await send(server, template_id, page, "PARTIAL"))
    assert dirty_answers["fuma"]["reason"] == "UNCLEAR_MARK"

    template_id = await publish(server, *ANSWERS, stages=stages, name="Limpa")
    answers = points(await send(server, template_id, page, "PARTIAL"))
    assert (answers["fuma"]["status"], answers["fuma"]["value"]) == ("CERTAIN", "Parei")
    # It did not look blank before, and the cleaning may have erased a weak mark.
    assert (answers["sono"]["status"], answers["sono"]["reason"]) == ("DOUBTFUL", "UNCLEAR_MARK")


@pytest.mark.parametrize("shade", [40, 120])
async def test_mark_erased_by_the_cleaning_is_a_doubt_and_not_a_blank(start: StartServer, shade: int) -> None:
    """A line of one pixel, like a hard pencil, is gone after the filter."""
    page = draw_page({"sono": ["Sim"]})
    left, top, right, _ = square(0, 1)
    pen = ImageDraw.Draw(page)
    for height in (12, 20, 28):
        pen.line((left + 5, top + height, right - 5, top + height), fill=shade, width=1)
    server: Server = await start(worker=WorkerOptions(ocr=FixedOcr()))
    asked = (question("fuma"), question("sono"))

    template_id = await publish(server, *asked, stages=[clean(size=5)])
    answers = points(await send(server, template_id, page, "PARTIAL"))
    assert (answers["fuma"]["status"], answers["fuma"]["reason"]) == ("DOUBTFUL", "UNCLEAR_MARK")
    assert answers["fuma"]["blank"] is False
    assert "value" not in answers["fuma"]
    assert answers["sono"]["value"] == "Sim"

    # Who checks it sees the mark, which is not in the image that was read.
    crop = (await open_crop(server, answers["fuma"])).convert("L")
    middle = crop.crop((crop.width // 2 - 15, 0, crop.width // 2 + 15, crop.height))
    assert any(row.getextrema()[1] <= shade for row in _rows(middle))


def _rows(image: Image.Image) -> list[Image.Image]:
    return [image.crop((0, top, image.width, top + 1)) for top in range(image.height)]


@pytest.mark.parametrize("dpi", [150, 200, 300])
async def test_resolution_of_the_pages_comes_from_the_template(start: StartServer, dpi: int) -> None:
    server: Server = await start(worker=WorkerOptions(renderer=DrawnPages(draw_page(DOUBT)), ocr=FixedOcr()))
    default = await publish(server, question("fuma"), name="Padrão")
    template_id = await publish(server, question("fuma"), stages=[render(dpi=dpi)])
    sizes = [
        (await open_crop(server, points(await send(server, chosen, PDF + PDF_PAGE, "PARTIAL"))["fuma"])).size
        for chosen in (default, template_id)
    ]
    assert sizes[1][0] == pytest.approx(sizes[0][0] * dpi / DEFAULT_PAGE_DPI, abs=2)
    assert sizes[1][1] == pytest.approx(sizes[0][1] * dpi / DEFAULT_PAGE_DPI, abs=2)


async def test_stages_are_returned_as_they_were_sent(server: Server) -> None:
    sent = [render(dpi=200), clean(size=5), align(1, minAnchors=5), clean(size=3), READ, CHECK]
    template_id = await publish(server, question("fuma"), stages=sent)
    [version] = (await server.http.get(f"/v1/templates/{template_id}")).json()["versions"]
    assert version["stages"] == sent

    draft = {"questions": [question("fuma")], "stages": [render(), clean()]}
    saved = await server.http.put(f"/v1/templates/{template_id}/draft", json=draft)
    assert saved.json()["versions"][-1]["stages"] == [render(dpi=150), clean(size=3)]


ORDER = "First render, then clean and align in any order, then read, then check"


@pytest.mark.parametrize(
    ("stages", "field", "message"),
    [
        (
            [align(1), render()],
            "stages[0].stage",
            "Stage 'align': stages[0] needs the pages, but at that point there is only the document. "
            + ORDER,
        ),
        (
            [READ, align(1)],
            "stages[1].stage",
            f"Stage 'align': stages[1] needs the pages, but at that point there is only the points. {ORDER}",
        ),
        ([CHECK, clean()], "stages[1].stage", "Stage 'clean': stages[1] needs the pages"),
        ([CHECK, READ], "stages[0].stage", "Stage 'check': stages[0] needs the points"),
        ([clean(), render()], "stages[0].stage", "Stage 'clean': stages[0] needs the pages"),
        ([align(1), align(1)], "stages[1].stage", "Stage 'align': stages[1] repeats it"),
        ([READ, READ], "stages[1].stage", "Stage 'read': stages[1] repeats it"),
        ([clean()] * 11, "stages", "stages must be a list with at most 10 stages"),
        (
            [{"stage": "magic"}],
            "stages[0].stage",
            "stages[0].stage must be one of render, clean, align, read",
        ),
        (["clean"], "stages[0].stage", "stages[0].stage must be one of"),
        ([{"stage": "clean"}], "stages[0].engine", "stages[0].engine must be median-filter"),
        ([render() | {"engine": "magic"}], "stages[0].engine", "stages[0].engine must be poppler"),
        ([render() | {"dpi": 200}], "stages[0].dpi", "stages[0].dpi is not accepted by the render stage"),
        ([READ | {"params": {}}], "stages[0].params", "stages[0].params is not accepted by the read stage"),
        ([render(dpi=149)], "stages[0].params.dpi", "stages[0].params.dpi must be between 150 and 300"),
        ([render(dpi=301)], "stages[0].params.dpi", "stages[0].params.dpi must be between 150 and 300"),
        ([render(dpi="200")], "stages[0].params.dpi", "stages[0].params.dpi must be a whole number"),
        ([render(dpi=True)], "stages[0].params.dpi", "stages[0].params.dpi must be a whole number"),
        (
            [render(args="-r 9")],
            "stages[0].params.args",
            "stages[0].params.args is not a parameter of poppler",
        ),
        ([clean(size=4)], "stages[0].params.size", "stages[0].params.size must be 3 or 5"),
        ([align(1), clean(size=7)], "stages[1].params.size", "stages[1].params.size must be 3 or 5"),
        ([clean() | {"params": 3}], "stages[0].params", "stages[0].params must be an object"),
        ([clean(), align(1, minAnchors=8)], "stages[1].params.anchors", "Page 1 has 7 anchors"),
    ],
)
async def test_impossible_stages_are_refused_when_saving(
    server: Server, stages: list[Any], field: str, message: str
) -> None:
    draft = {"questions": [question("fuma")], "stages": stages}
    response = await server.http.post("/v1/templates", json={"name": "Ficha", "draft": draft})
    assert response.status_code == 400
    assert response.json()["message"].startswith(message)
    assert response.json()["metadata"]["field"] == field


async def _one_page() -> int:
    return 1


@pytest.mark.native_pdf
async def test_real_pdf_at_the_resolution_of_the_template(start: StartServer) -> None:
    content = io.BytesIO()
    draw_page(DOUBT).save(content, "PDF", resolution=150)
    server: Server = await start(worker=WorkerOptions(ocr=FixedOcr()), count_pdf_pages=lambda _: _one_page())
    widths = []
    for dpi in (150, 300):
        template_id = await publish(
            server, question("fuma"), stages=[render(dpi=dpi), clean()], name=f"Ficha {dpi}"
        )
        answers = points(await send(server, template_id, content.getvalue(), "PARTIAL"))
        assert (answers["fuma"]["reason"], answers["fuma"]["candidates"]) == (
            "MULTIPLE_MARKS",
            ["Parei", "Sim"],
        )
        widths.append((await open_crop(server, answers["fuma"])).width)
    assert widths[1] == pytest.approx(2 * widths[0], abs=2)
