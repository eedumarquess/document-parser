"""Entry point: `python -m document_parser.drawing template.json documento pasta-de-saida`."""

import argparse
import asyncio
import io
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..infrastructure.images import open_gray_page
from ..kernel.constants import MAX_PAGES
from ..kernel.errors import ApplicationError, ValidationError
from ..templates.template import FieldDefinition, TemplateDefinition, parse_template_definition
from ..worker.bootstrap import WorkerOptions
from ..worker.extraction.model import OcrText, RenderedPage
from ..worker.extraction.page_reader import extract_page
from ..worker.reading.cleaning import page_cleaner
from ..worker.reading.sheet import Sheet
from ..worker.reading.template_reading import open_sheets
from .page_drawing import draw_points

_MIME_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}


def main(argv: Sequence[str] | None = None, options: WorkerOptions | None = None) -> int:
    """0: every point is in its place. 1: some point could not be placed. 2: invalid input."""
    parser = argparse.ArgumentParser(
        prog="python -m document_parser.drawing",
        description="Desenha os pontos de um template sobre as páginas de um documento",
    )
    parser.add_argument("template", type=Path, help="JSON do template, publicado ou não")
    parser.add_argument("documento", type=Path, help="PDF, PNG ou JPEG")
    parser.add_argument("saida", type=Path, help="pasta onde as imagens são salvas")
    args = parser.parse_args(argv)
    try:
        definition = _load_definition(args.template)
        content = _load_document(args.documento)
        mime_type = _MIME_TYPES[args.documento.suffix.lower()]
        sheets = asyncio.run(_open_pages(definition, mime_type, content, options or WorkerOptions()))
        problems = _save_drawings(definition, sheets, args.saida, args.documento.stem)
    except ApplicationError as error:
        print(f"Erro: {_describe(error)}", file=sys.stderr)
        return 2
    for problem in problems:
        print(problem)
    for field in definition.fields:
        if field.position is None:
            print(f"{field.key}: sem posição no template, é lido pelo rótulo")
    return 1 if problems else 0


async def _open_pages(
    definition: TemplateDefinition, mime_type: str, content: bytes, options: WorkerOptions
) -> dict[int, tuple[Sheet, bool]]:
    """Every page, and whether it fits the template. One that does not fit keeps the original positions."""
    preparation = definition.preparation
    pages = await options.renderer.render(mime_type, content, 1, preparation.dpi)
    if len(pages) > MAX_PAGES:
        raise ValidationError(f"O documento tem {len(pages)} páginas, e o sistema lê até {MAX_PAGES} páginas")
    alignment = preparation.alignment
    anchored = set() if alignment is None else {anchor.page for anchor in alignment.anchors}
    clean = page_cleaner(preparation.clean_before_ocr)
    # The OCR only serves to find the labels: it is slow, and the text is not drawn.
    extractions = [
        await extract_page(page, options.ocr if page.page_number in anchored else _NoOcr(), clean)
        for page in pages
    ]
    aligned = await open_sheets(definition, extractions)
    sheets: dict[int, tuple[Sheet, bool]] = {}
    for page in pages:
        if page.image is not None:
            sheet = aligned.get(page.page_number)
            fits = sheet is not None or page.page_number not in aligned
            sheets[page.page_number] = (sheet or Sheet(await open_gray_page(page.image)), fits)
    return sheets


class _NoOcr:
    async def extract(self, page: RenderedPage) -> OcrText:
        return OcrText("", 0, {})


def _save_drawings(
    definition: TemplateDefinition, sheets: Mapping[int, tuple[Sheet, bool]], folder: Path, name: str
) -> list[str]:
    """Saves one image per page, and returns what is not where the template says."""
    problems = []
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for number, (sheet, fits) in sheets.items():
            notice = None if fits else "NÃO ENCAIXOU: posições sem alinhar"
            path = folder / f"{name}-pagina-{number}.png"
            draw_points(sheet, definition.points, number, notice).save(path)
            print(path)
            if not fits:
                problems.append(
                    f"página {number}: não encaixou no template e não seria lida; "
                    "os pontos foram desenhados sem alinhar"
                )
    except OSError as error:
        raise ValidationError(f"Não foi possível salvar em {folder}: {error}") from error
    for point in definition.points:
        for number in sorted({position.page for _, position in point.positions}):
            if number not in sheets:
                problems.append(
                    f"{point.key}: está na página {number}, mas o documento só vai até a {len(sheets)}"
                )
        problems += [
            f"{point.key}: {'' if isinstance(point, FieldDefinition) else f"a opção '{name}' "}"
            f"ficou fora da imagem da página {position.page}"
            for name, position in point.positions
            if position.page in sheets and sheets[position.page][0].corners(position) is None
        ]
    return problems


def _load_definition(path: Path) -> TemplateDefinition:
    """Accepts the body of POST /v1/templates, with the definition in `draft`, or just the definition."""
    try:
        raw: Any = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise ValidationError(f"Não foi possível ler {path}: {error}") from error
    definition = parse_template_definition(
        raw["draft"] if isinstance(raw, Mapping) and "draft" in raw else raw
    )
    if not definition.has_points:
        raise ValidationError("O template não tem campos nem perguntas")
    return definition


def _load_document(path: Path) -> bytes:
    if path.suffix.lower() not in _MIME_TYPES:
        raise ValidationError(f"{path} não é PDF, PNG ou JPEG")
    try:
        return path.read_bytes()
    except OSError as error:
        raise ValidationError(f"Não foi possível ler {path}: {error}") from error


def _describe(error: ApplicationError) -> str:
    """The message and, when an external program failed, what it said."""
    details = error.metadata or {}
    cause = str(details.get("stderr") or details.get("cause") or "").strip()
    return f"{error.message}: {cause.splitlines()[-1]}" if cause else error.message


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="replace")  # terminals of Windows do not have every character
    sys.exit(main())
