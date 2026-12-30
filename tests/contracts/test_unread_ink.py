from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from document_parser.infrastructure.unread_ink import count_unread_lines

A4 = (1240, 1754)
LINE = "Paciente relata dor de cabeca"
LINE_BOX = (90, 190, 600, 60)


def saved(tmp_path: Path, image: Image.Image) -> Path:
    path = tmp_path / "page.png"
    image.save(path)
    return path


def written(mode: str = "L", paper: object = 255, ink: object = 0) -> Image.Image:
    image = Image.new(mode, A4, paper)  # type: ignore[arg-type]
    ImageDraw.Draw(image).text((100, 200), LINE, fill=ink, font=ImageFont.load_default(28))  # type: ignore[arg-type]
    return image


def test_a_line_without_words_was_not_read(tmp_path: Path) -> None:
    path = saved(tmp_path, written())
    assert count_unread_lines(path, []) == 1
    assert count_unread_lines(path, [LINE_BOX]) == 0


def test_faint_text_still_counts(tmp_path: Path) -> None:
    assert count_unread_lines(saved(tmp_path, written(ink=190)), []) == 1


def test_transparent_paper_is_white(tmp_path: Path) -> None:
    image = written("RGBA", (0, 0, 0, 0), (0, 0, 0, 255))
    assert count_unread_lines(saved(tmp_path, image), []) == 1


def test_rules_checkboxes_and_stamps_are_not_text(tmp_path: Path) -> None:
    image = Image.new("L", A4, 255)
    draw = ImageDraw.Draw(image)
    for y in range(200, 900, 60):
        draw.line((70, y, 1150, y), fill=0, width=2)
    draw.line((70, 200, 70, 860), fill=0, width=3)
    for x in (100, 400, 700):
        draw.rectangle((x, 1000, x + 46, 1022), outline=0, width=2)
    draw.ellipse((900, 1300, 1100, 1500), outline=0, width=6)
    assert count_unread_lines(saved(tmp_path, image), []) == 0


def test_blank_page_has_nothing_unread(tmp_path: Path) -> None:
    assert count_unread_lines(saved(tmp_path, Image.new("L", A4, 255)), []) == 0
