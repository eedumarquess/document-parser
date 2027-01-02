"""The command that draws the points of a template on the pages of a document."""

import cmath
import json
import math
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageChops

from document_parser.drawing.__main__ import main
from document_parser.worker.bootstrap import WorkerOptions
from document_parser.worker.extraction.model import OcrEngine

from .form import OPTIONS, SIZE, DrawnPages, draw_page, field_box, positioned_field, question, square
from .test_alignment import PrintedOcr, align, printed, scanned

FIELD = {"key": "paciente", "label": "Paciente", "type": "TEXT", "required": True}


class Command:
    """Runs in an empty directory: the command needs nothing but its files."""

    def __init__(self, folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.folder = folder
        self.output = folder / "saida"
        self._capsys = capsys

    def write_template(self, content: object) -> None:
        (self.folder / "template.json").write_text(json.dumps(content), encoding="utf-8")

    def write_document(self, name: str, page: Image.Image | None = None) -> None:
        (page or draw_page({})).save(self.folder / name)

    def run(self, document: str, *pages: Image.Image, ocr: OcrEngine | None = None) -> tuple[int, str, str]:
        arguments = [str(self.folder / "template.json"), str(self.folder / document), str(self.output)]
        options = WorkerOptions()
        if pages:
            options.renderer = DrawnPages(*pages)
        if ocr is not None:
            options.ocr = ocr
        code = main(arguments, options)
        printed = self._capsys.readouterr()
        return code, printed.out, printed.err

    def names(self) -> list[str]:
        return sorted(path.name for path in self.output.iterdir()) if self.output.exists() else []

    def image(self, name: str) -> Image.Image:
        with Image.open(self.output / name) as image:
            return image.convert("RGB")


@pytest.fixture
def command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Command:
    return Command(tmp_path, capsys)


def template(
    *questions: dict[str, Any], fields: Sequence[Any] = (), stages: Sequence[Any] = ()
) -> dict[str, Any]:
    return {"stages": list(stages), "fields": list(fields), "questions": list(questions)}


def is_colored(pixel: Any) -> bool:
    return max(pixel) - min(pixel) > 60


def near(image: Image.Image, x: int, y: int) -> bool:
    """Something was drawn around this pixel."""
    return any(
        is_colored(image.getpixel((x + across, y + down))) for across in range(-3, 4) for down in range(-3, 4)
    )


@pytest.mark.parametrize("name", ["ficha.png", "ficha.jpg", "FICHA.JPEG"])
def test_draws_every_option_in_its_place(command: Command, name: str) -> None:
    command.write_template(template(question("fuma"), question("dor")))
    command.write_document(name)
    code, printed, _ = command.run(name)

    [drawn] = command.names()
    assert (code, drawn) == (0, f"{Path(name).stem}-pagina-1.png")
    assert drawn in printed
    image = command.image(drawn)
    assert image.size == SIZE
    for row in (0, 2):
        for column in range(len(OPTIONS)):
            left, top, right, bottom = square(row, column)
            middle = ((left + right) // 2, (top + bottom) // 2)
            sides = [(left, middle[1]), (right, middle[1]), (middle[0], top), (middle[0], bottom)]
            assert all(near(image, *side) for side in sides)
            assert not near(image, *middle)  # what the person marked stays visible
    left, top, right, bottom = square(1, 0)
    assert not near(image, (left + right) // 2, (top + bottom) // 2)
    assert not near(image, left, (top + bottom) // 2)  # not in the template


def test_writes_the_keys_and_the_options(command: Command) -> None:
    command.write_document("ficha.png")
    drawn = []
    for asked in (
        question("fuma"),
        question("fuma") | {"key": "bebe"},
        question("fuma")
        | {"options": [{**question("fuma")["options"][0], "value": "Não"}, *question("fuma")["options"][1:]]},
    ):
        command.write_template(template(asked))
        assert command.run("ficha.png")[0] == 0
        drawn.append(command.image("ficha-pagina-1.png"))

    assert ImageChops.difference(drawn[0], drawn[1]).getbbox() is not None
    assert ImageChops.difference(drawn[0], drawn[2]).getbbox() is not None


def test_one_image_per_page_and_missing_pages_are_pointed_out(command: Command) -> None:
    command.write_template(
        {
            "name": "Ficha",
            "draft": template(question("fuma"), question("sono", page=2), question("dor", page=4)),
        }
    )
    (command.folder / "ficha.pdf").write_bytes(b"%PDF")
    code, printed, _ = command.run("ficha.pdf", draw_page({}), draw_page({}), draw_page({}))

    assert code == 1
    assert command.names() == [f"ficha-pagina-{number}.png" for number in (1, 2, 3)]
    assert "dor: está na página 4, mas o documento só vai até a 3" in printed
    assert "fuma: está" not in printed and "sono: está" not in printed
    first, second, third = (command.image(name) for name in command.names())
    assert ImageChops.difference(first, second).getbbox() is not None
    assert not any(is_colored(color) for _, color in third.getcolors(1 << 20) or [])


def test_a_question_split_between_pages(command: Command) -> None:
    asked = question("fuma")
    asked["options"][2]["position"]["page"] = 2
    command.write_template(template(asked))
    command.write_document("ficha.png")
    code, printed, _ = command.run("ficha.png")

    assert code == 1
    assert "fuma: está na página 2, mas o documento só vai até a 1" in printed
    left, top, _, bottom = square(0, 0)
    assert near(command.image("ficha-pagina-1.png"), left, (top + bottom) // 2)


@pytest.mark.parametrize(("tilt", "shift"), [(0, (45, -30)), (-3, (20, 25))])
def test_follows_the_page_that_moved_in_the_scanner(
    command: Command, tilt: float, shift: tuple[int, int]
) -> None:
    command.write_template(template(question("fuma"), question("dor"), stages=[align(1)]))
    command.write_document("ficha.png", scanned(draw_page({}), tilt, shift))
    code, report, _ = command.run("ficha.png", ocr=PrintedOcr(printed(tilt, shift)))

    assert code == 0, report
    image = command.image("ficha-pagina-1.png")
    turn = cmath.rect(1, -math.radians(tilt))
    center = complex(*SIZE) / 2
    for row in (0, 2):
        for column in range(len(OPTIONS)):
            left, top, right, bottom = square(row, column)
            middle = complex(left + right, top + bottom) / 2
            for side in (-30, 30, -20j, 20j):
                place = (middle + side - center) * turn + center + complex(*shift)
                assert near(image, round(place.real), round(place.imag))


def test_shows_the_page_as_the_stages_leave_it(command: Command) -> None:
    """At the resolution of the template, and already clean: it is what the engines see."""
    page = draw_page({})
    page.putpixel((50, 50), 0)
    stages = [
        {"stage": "render", "engine": "poppler", "params": {"dpi": 300}},
        {"stage": "clean", "engine": "median-filter"},
        align(1),
    ]
    command.write_template(template(question("fuma"), stages=stages[1:]))
    command.write_document("ficha.png", page)
    assert command.run("ficha.png", ocr=PrintedOcr(printed()))[0] == 0
    assert command.image("ficha-pagina-1.png").getpixel((50, 50)) == (235, 235, 235)

    command.write_template(template(question("fuma"), stages=stages[:1]))
    command.write_document("ficha.pdf", page)
    command.run("ficha.pdf", page)
    assert command.image("ficha-pagina-1.png").size == (2 * SIZE[0], 2 * SIZE[1])


def test_a_page_that_does_not_fit_is_pointed_out(command: Command) -> None:
    command.write_template(template(question("fuma"), stages=[align(1)]))
    command.write_document("ficha.png")
    code, report, _ = command.run("ficha.png", ocr=PrintedOcr(()))

    assert code == 1
    assert "página 1: não encaixou no template" in report
    left, top, _, bottom = square(0, 0)
    image = command.image("ficha-pagina-1.png")
    assert near(image, left, (top + bottom) // 2)
    assert near(image, 3, 3)  # the image says it too


def test_an_option_left_out_of_the_scan_is_pointed_out(command: Command) -> None:
    shift = (-230, 0)
    command.write_template(template(question("fuma"), stages=[align(1, minAnchors=4)]))
    command.write_document("ficha.png", scanned(draw_page({}), 0, shift))
    code, report, _ = command.run("ficha.png", ocr=PrintedOcr(printed(0, shift)))

    assert code == 1
    assert "fuma: a opção 'Nunca' ficou fora da imagem da página 1" in report
    assert "'Parei'" not in report
    left, top, _, bottom = square(0, 1)
    assert near(command.image("ficha-pagina-1.png"), left + shift[0], (top + bottom) // 2)


def test_draws_the_fields_that_have_a_position(command: Command) -> None:
    fields = [FIELD, positioned_field(0, "cargo", "TEXT"), positioned_field(1, "saida", "DATE", page=2)]
    command.write_template(template(question("fuma"), fields=fields))
    command.write_document("ficha.png")
    code, report, _ = command.run("ficha.png")

    assert code == 1
    assert "paciente: sem posição no template" in report
    assert "cargo: " not in report
    assert "saida: está na página 2, mas o documento só vai até a 1" in report
    image = command.image("ficha-pagina-1.png")
    left, top, right, bottom = field_box(0)
    middle = ((left + right) // 2, (top + bottom) // 2)
    sides = [(left, middle[1]), (right, middle[1]), (middle[0], top), (middle[0], bottom)]
    assert all(near(image, *side) for side in sides)
    assert not near(image, *middle)  # what was written stays visible
    assert any(is_colored(image.getpixel((x, top - 10))) for x in range(left, left + 60))  # its name


def test_a_field_left_out_of_the_scan_is_pointed_out(command: Command) -> None:
    shift = (-230, 0)
    fields = [positioned_field(0, "cargo", "TEXT")]
    command.write_template(template(fields=fields, stages=[align(1, minAnchors=4)]))
    command.write_document("ficha.png", scanned(draw_page({}), 0, shift))
    code, report, _ = command.run("ficha.png", ocr=PrintedOcr(printed(0, shift)))
    assert code == 1
    assert "cargo: ficou fora da imagem da página 1" in report


def test_fields_without_a_position_are_listed(command: Command) -> None:
    command.write_template(template(question("fuma"), fields=[FIELD]))
    command.write_document("ficha.png")
    code, printed, _ = command.run("ficha.png")

    assert code == 0
    assert "paciente: sem posição no template, é lido pelo rótulo" in printed


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (template(), "não tem campos nem perguntas"),
        (template(question("fuma", multiple="sim")), "Question 'fuma'"),
        ([], "não tem campos nem perguntas"),
    ],
)
def test_refuses_an_invalid_template(command: Command, content: object, expected: str) -> None:
    command.write_template(content)
    command.write_document("ficha.png")
    code, _, error = command.run("ficha.png")

    assert (code, command.names()) == (2, [])
    assert error.startswith("Erro: ") and expected in error


def test_refuses_what_it_cannot_open(command: Command) -> None:
    command.write_template(template(question("fuma")))
    (command.folder / "ficha.txt").write_text("texto")
    (command.folder / "ficha.png").write_text("texto")
    (command.folder / "ficha.pdf").write_bytes(b"%PDF")

    assert "PDF, PNG ou JPEG" in command.run("ficha.txt")[2]
    assert "Image is not a valid PNG or JPEG" in command.run("ficha.png")[2]
    assert "Não foi possível ler" in command.run("outra.png")[2]
    assert "até 10 páginas" in command.run("ficha.pdf", *[draw_page({})] * 11)[2]
    (command.folder / "template.json").write_text("{", encoding="utf-8")
    code, _, error = command.run("ficha.png")
    assert (code, command.names()) == (2, [])
    assert "Não foi possível ler" in error


@pytest.mark.native_pdf
def test_draws_a_real_pdf(command: Command) -> None:
    sample = Path(__file__).parent.parent / "fixtures" / "clinical-one-page.pdf"
    shutil.copy(sample, command.folder / "ficha.pdf")
    command.write_template(template(question("fuma")))

    assert command.run("ficha.pdf")[0] == 0
    assert command.names() == ["ficha-pagina-1.png"]
