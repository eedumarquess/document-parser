"""The image that shows each point somebody has to check: what it shows, who opens it and until when."""

import io
from typing import Any

import httpx
import pytest
from PIL import Image, ImageChops

from document_parser.kernel.serialization import to_json
from document_parser.worker.bootstrap import WorkerOptions

from .form import SIZE, DrawnPages, FixedOcr, draw_page, png, points, publish, question, send, square
from .server import OPERATOR, Server, StartServer
from .test_alignment import LABELS, PDF, PDF_PAGE, PrintedOcr, align, printed, scanned

OUTLINE = (211, 47, 47)
# Two answers where only one is allowed, one good answer and one blank.
DOUBT = {"fuma": ["Parei", "Sim"], "sono": ["Nunca"]}
ANSWERS = (question("fuma"), question("sono"), question("dor"))


@pytest.fixture
async def server(start: StartServer) -> Server:
    result: Server = await start(worker=WorkerOptions(ocr=FixedOcr()))
    return result


async def open_crop(server: Server, point: dict[str, Any], **headers: str) -> Image.Image:
    response = await server.http.get(point["cropUrl"], headers=headers)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"] == "no-store"
    return Image.open(io.BytesIO(response.content))


def same(one: Image.Image, other: Image.Image) -> bool:
    if one.size != other.size:
        return False
    return ImageChops.difference(one.convert("RGB"), other.convert("RGB")).getbbox() is None


def without_outlines(crop: Image.Image, page: Image.Image, corner: tuple[int, int]) -> Image.Image:
    """The outlines give place to what the page has under them."""
    under = page.convert("RGB").crop((*corner, corner[0] + crop.width, corner[1] + crop.height))
    red = Image.new("RGB", crop.size, OUTLINE)
    painted = ImageChops.difference(crop, red).convert("L").point(lambda value: 0 if value else 255)
    return Image.composite(under, crop, painted)


def red_box(crop: Image.Image) -> tuple[int, int, int, int]:
    red = Image.new("RGB", crop.size, OUTLINE)
    box = ImageChops.difference(crop, red).convert("L").point(lambda value: 0 if value else 255).getbbox()
    assert box is not None
    return box


def assert_gone(response: httpx.Response, message: str) -> None:
    assert response.status_code == 404
    body = response.json()
    assert message in body["message"]
    assert set(body["metadata"]) == {"jobId", "pointKey"}  # not where the image is stored


async def test_only_points_to_check_have_an_image_with_all_the_options(server: Server) -> None:
    page = draw_page(DOUBT)
    result = await send(server, await publish(server, *ANSWERS), page, "PARTIAL")
    read = points(result)
    assert [(key, point["status"], "cropUrl" in point) for key, point in read.items()] == [
        ("fuma", "DOUBTFUL", True),
        ("sono", "CERTAIN", False),
        ("dor", "CERTAIN", False),
    ]
    assert "cropArtifactId" not in read["fuma"]
    assert read["fuma"]["cropUrl"] == f"/v1/parsing/jobs/{result['jobId']}/points/fuma/crop"

    crop = await open_crop(server, read["fuma"])
    left, top, _, _ = square(0, 0)
    _, _, right, bottom = square(0, 2)
    red_left, red_top, _, _ = red_box(crop)
    corner = (left - 4 - red_left, top - 4 - red_top)
    # From the first option to the last, with the paper around, and nothing of the next question.
    assert corner[0] < left
    assert corner[1] < top
    assert corner[0] + crop.width > right
    assert bottom < corner[1] + crop.height < square(1, 0)[1]
    assert same(without_outlines(crop, page, corner), page.crop((*corner, *_end(corner, crop))))

    for key in ("sono", "dor"):
        response = await server.http.get(f"/v1/parsing/jobs/{result['jobId']}/points/{key}/crop")
        assert_gone(response, "no image to check")
    response = await server.http.get(f"/v1/parsing/jobs/{result['jobId']}/points/other/crop")
    assert_gone(response, "does not have this point")
    assert (await server.http.get("/v1/parsing/jobs/job-404/points/fuma/crop")).status_code == 404


def _end(corner: tuple[int, int], crop: Image.Image) -> tuple[int, int]:
    return corner[0] + crop.width, corner[1] + crop.height


@pytest.mark.parametrize(("tilt", "shift"), [(0, (45, -30)), (4, (0, 0))])
async def test_options_are_outlined_where_they_are_on_a_page_out_of_place(
    start: StartServer, tilt: float, shift: tuple[int, int]
) -> None:
    server: Server = await start(
        worker=WorkerOptions(ocr=PrintedOcr(printed(tilt, shift)), alignment_retry_ocr=None)
    )
    template_id = await publish(server, *ANSWERS, stages=[align(1)])
    page = scanned(draw_page(DOUBT), tilt, shift)
    crop = await open_crop(server, points(await send(server, template_id, page, "PARTIAL"))["fuma"])

    for column in range(3):  # one option in each third
        option = crop.crop((column * crop.width // 3, 0, (column + 1) * crop.width // 3, crop.height))
        ink = option.convert("L").point(lambda value: 255 if value < 70 else 0).getbbox()
        outline = red_box(option)
        assert ink is not None
        gaps = [abs(edge - other) for edge, other in zip(outline, ink, strict=True)]
        assert outline[0] < ink[0]
        assert outline[3] > ink[3]
        assert max(gaps) < 10


async def test_page_that_does_not_fit_is_shown_whole(start: StartServer) -> None:
    pages = DrawnPages(draw_page(DOUBT), draw_page({"dor": ["Sim"]}))
    ocr = PrintedOcr(printed(), printed(labels={}))
    server: Server = await start(worker=WorkerOptions(renderer=pages, ocr=ocr, alignment_retry_ocr=None))
    questions = (question("fuma"), question("sono", page=2), question("dor", page=2))
    template_id = await publish(server, *questions, stages=[align(1, 2, labels=LABELS)])
    result = await send(server, template_id, PDF + PDF_PAGE * 2, "PARTIAL")

    read = points(result)
    for key in ("sono", "dor"):
        assert read[key]["reason"] == "PAGE_NOT_ALIGNED"
        assert same(await open_crop(server, read[key]), pages.pages[1])
    assert (await open_crop(server, read["fuma"])).height < SIZE[1] / 2
    crops = [
        a for a in await server.deps.artifacts.list_by_job_id(result["jobId"]) if "crop" in a.artifact_id
    ]
    assert len(crops) == 2  # the whole page is stored once


async def test_question_of_a_page_the_document_does_not_have_has_no_image(server: Server) -> None:
    template_id = await publish(server, question("fuma"), question("dor", page=2))
    read = points(await send(server, template_id, draw_page({"fuma": ["Sim"]}), "PARTIAL"))
    assert read["dor"]["reason"] == "PAGE_MISSING"
    assert "cropUrl" not in read["dor"]


async def test_field_in_doubt_shows_its_page_and_field_not_found_has_no_image(start: StartServer) -> None:
    server: Server = await start(worker=WorkerOptions(ocr=FixedOcr("FICHA CLINICA\nNascimento: ontem")))
    fields = [
        {"key": "birth", "label": "Nascimento", "type": "DATE"},
        {"key": "patient", "label": "Paciente", "type": "TEXT"},
    ]
    page = draw_page({})
    read = points(await send(server, await publish(server, question("dor"), fields=fields), page, "PARTIAL"))
    assert (read["birth"]["status"], read["patient"]["reason"]) == ("DOUBTFUL", "VALUE_NOT_FOUND")
    assert same(await open_crop(server, read["birth"]), page)
    assert "cropUrl" not in read["patient"]


async def test_every_opening_is_audited_with_who_opened_and_which_point(server: Server) -> None:
    result = await send(server, await publish(server, *ANSWERS), draw_page(DOUBT), "PARTIAL")
    job_id, url = result["jobId"], points(result)["fuma"]["cropUrl"]
    await open_crop(server, points(result)["fuma"], **{"x-role": "OWNER", "x-actor-id": "ana"})
    await open_crop(server, points(result)["fuma"], **OPERATOR, **{"x-actor-id": "bia"})
    await server.http.get(url.replace("fuma", "sono"))
    assert (await server.http.get(url, headers={"x-role": "GUEST"})).status_code == 400

    context = (await server.http.get(f"/v1/ops/jobs/{job_id}/context")).json()
    opened = [event for event in context["auditEvents"] if event["eventType"] == "POINT_CROP_VIEWED"]
    assert [(event["actor"], event["metadata"]["pointKey"]) for event in opened] == [
        ({"actorId": "ana", "role": "OWNER"}, "fuma"),
        ({"actorId": "bia", "role": "OPERATOR"}, "fuma"),
    ]
    assert all(event["metadata"]["jobId"] == job_id for event in opened)


async def test_image_no_longer_exists_after_30_days(server: Server) -> None:
    result = await send(server, await publish(server, *ANSWERS), draw_page(DOUBT), "PARTIAL")
    point = points(result)["fuma"]
    server.clock.advance(days=29, hours=23)
    await open_crop(server, point)
    server.clock.advance(hours=1)
    assert_gone(await server.http.get(point["cropUrl"]), "no longer exists")


async def test_reused_result_opens_the_images_of_the_first_reading(server: Server) -> None:
    template_id = await publish(server, *ANSWERS)
    page = draw_page(DOUBT)
    first = await send(server, template_id, page, "PARTIAL")
    second = await send(server, template_id, page, "PARTIAL")
    third = await send(server, template_id, page, "PARTIAL")
    assert len({first["jobId"], second["jobId"], third["jobId"]}) == 3
    original = await open_crop(server, points(first)["fuma"])
    for reused in (second, third):
        point = points(reused)["fuma"]
        assert reused["jobId"] in point["cropUrl"]
        assert same(await open_crop(server, point), original)

    server.clock.advance(days=30)
    assert_gone(await server.http.get(points(third)["fuma"]["cropUrl"]), "no longer exists")


@pytest.mark.parametrize("stored", [0, 1])
async def test_failure_to_store_does_not_stop_the_reading(
    server: Server, monkeypatch: pytest.MonkeyPatch, stored: int
) -> None:
    store, calls = server.deps.storage.store_crop, 0

    async def full_disk(**crop: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls > stored:
            raise OSError("disk full")
        return await store(**crop)

    monkeypatch.setattr(server.deps.storage, "store_crop", full_disk)
    marks = {"fuma": ["Parei", "Sim"], "sono": ["Nunca", "Sim"], "dor": ["Nunca"]}
    result = await send(server, await publish(server, *ANSWERS), draw_page(marks), "PARTIAL")
    read = points(result)
    assert [point["status"] for point in read.values()] == ["DOUBTFUL", "DOUBTFUL", "CERTAIN"]
    assert ["cropUrl" in point for point in read.values()] == [stored == 1, False, False]
    assert calls == stored + 1  # the storage is not insisted on
    response = await server.http.get(f"/v1/parsing/jobs/{result['jobId']}/points/sono/crop")
    assert_gone(response, "no image to check")
    context = (await server.http.get(f"/v1/ops/jobs/{result['jobId']}/context")).json()
    assert "worker.point_crops.failed" in to_json(context["telemetryEvents"])


async def test_image_that_cannot_be_opened_does_not_tell_where_it_is(server: Server) -> None:
    result = await send(server, await publish(server, *ANSWERS), draw_page(DOUBT), "PARTIAL")
    server.deps.storage.objects.clear()  # type: ignore[attr-defined]
    assert_gone(await server.http.get(points(result)["fuma"]["cropUrl"]), "could not be opened")


async def test_operational_context_has_neither_the_image_nor_what_it_shows(server: Server) -> None:
    result = await send(server, await publish(server, *ANSWERS), draw_page(DOUBT), "PARTIAL")
    await open_crop(server, points(result)["fuma"])
    context = (await server.http.get(f"/v1/ops/jobs/{result['jobId']}/context")).json()
    (crop,) = [item for item in context["artifacts"] if item["artifactType"] == "POINT_CROP"]
    assert not crop.get("previewText")
    assert not crop.get("metadata")
    seen = to_json([context["telemetryEvents"], context["auditEvents"], context["artifacts"]])
    assert "Parei" not in seen
    assert "PNG" not in seen
    assert png(draw_page(DOUBT))[:4].hex() not in seen
