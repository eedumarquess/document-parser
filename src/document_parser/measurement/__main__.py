"""Entry point: `python -m document_parser.measurement template.json pasta gabarito.json`."""

import argparse
import asyncio
import io
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..kernel.errors import ValidationError
from ..worker.bootstrap import WorkerOptions
from .answer_key import parse_answer_key
from .measure import Measurement, measure_folder
from .report import render


def main(argv: Sequence[str] | None = None, options: WorkerOptions | None = None) -> int:
    """0: measured. 1: some document could not be opened, or nothing was compared. 2: invalid input."""
    parser = argparse.ArgumentParser(
        prog="python -m document_parser.measurement",
        description="Lê uma pasta de documentos com um template e compara com o gabarito",
    )
    parser.add_argument("template", type=Path, help="JSON do template, publicado ou não")
    parser.add_argument("pasta", type=Path, help="pasta com os documentos (PDF, PNG ou JPEG)")
    parser.add_argument("gabarito", type=Path, help="JSON com as respostas de cada documento")
    parser.add_argument(
        "--nomes", type=Path, help='JSON que liga chaves do template a nomes do gabarito: {"chave": "nome"}'
    )
    args = parser.parse_args(argv)
    try:
        result = asyncio.run(_measure(args, options or WorkerOptions()))
    except ValidationError as error:
        print(f"Erro: {error}", file=sys.stderr)
        return 2
    print(render(result))
    return 1 if result.unopened or not result.points else 0


async def _measure(args: argparse.Namespace, options: WorkerOptions) -> Measurement:
    if not args.pasta.is_dir():
        raise ValidationError(f"{args.pasta} não é uma pasta")
    return await measure_folder(
        _definition(_load(args.template)),
        args.pasta,
        parse_answer_key(_load(args.gabarito)),
        {} if args.nomes is None else _names(_load(args.nomes)),
        options,
        on_document=lambda name: print(f"Lendo {name}", file=sys.stderr, flush=True),
    )


def _load(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise ValidationError(f"Não foi possível ler {path}: {error}") from error


def _definition(raw: Any) -> Any:
    """Accepts the body of POST /v1/templates, with the definition in `draft`, or just the definition."""
    return raw["draft"] if isinstance(raw, Mapping) and "draft" in raw else raw


def _names(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict) or not all(isinstance(name, str) for name in raw.values()):
        raise ValidationError('O arquivo de nomes deve ser um objeto, como {"chave": "nome no gabarito"}')
    return raw


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="replace")  # terminals of Windows do not have every character
    sys.exit(main())
