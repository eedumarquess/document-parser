"""Entry point: `python -m document_parser.measurement template.json pasta gabarito.json`."""

import argparse
import asyncio
import hashlib
import io
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from ..kernel.errors import ApplicationError, ValidationError
from ..worker.bootstrap import WorkerOptions
from .answer_key import parse_answer_key
from .baseline import Conditions, create_baseline, find_changes, parse_baseline
from .measure import find_documents, measure_folder
from .report import describe_points, render, summarize
from .tools import installed_tools

type Tools = Callable[[], dict[str, str]]


def main(
    argv: Sequence[str] | None = None,
    options: WorkerOptions | None = None,
    tools: Tools = installed_tools,
) -> int:
    """0: measured, and not worse than the baseline. 1: some document could not be opened, or nothing was
    compared. 2: invalid input, or a baseline that cannot be used or saved. 3: worse than the baseline.
    """
    args = _parser().parse_args(argv)
    try:
        return asyncio.run(_run(args, options or WorkerOptions(), tools))
    except ApplicationError as error:
        print(f"Erro: {error}", file=sys.stderr)
        return 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m document_parser.measurement",
        description="Lê uma pasta de documentos com um template e compara com o gabarito",
        epilog="Saída: 0 medido e sem piora, 1 documento que não abriu ou nada comparado, "
        "2 entrada ou base inválida, 3 pior que a base",
    )
    parser.add_argument("template", type=Path, help="JSON do template, publicado ou não")
    parser.add_argument("pasta", type=Path, help="pasta com os documentos (PDF, PNG ou JPEG)")
    parser.add_argument("gabarito", type=Path, help="JSON com as respostas de cada documento")
    parser.add_argument(
        "--nomes", type=Path, help='JSON que liga chaves do template a nomes do gabarito: {"chave": "nome"}'
    )
    parser.add_argument("--relatorio", type=Path, help="grava aqui o relatório completo, com valores lidos")
    parser.add_argument("--base", type=Path, help="compara com esta linha de base e reprova se piorar")
    parser.add_argument(
        "--salvar-base", type=Path, help="grava a linha de base; junto com --base, só grava se não piorar"
    )
    parser.add_argument(
        "--aceitar",
        action="append",
        default=[],
        metavar='"DOCUMENTO PONTO"',
        help="errado sem aviso que o dono aceitou, ao gravar a base; pode repetir",
    )
    parser.add_argument("--so", metavar="DOCUMENTO", help="lê só este documento; não serve para aprovar")
    parser.add_argument(
        "--ponto",
        metavar="CHAVE",
        help="compara só este ponto e mostra o que foi lido; não serve para aprovar",
    )
    return parser


async def _run(args: argparse.Namespace, options: WorkerOptions, tools: Tools) -> int:
    partial = args.so is not None or args.ponto is not None
    if not args.pasta.is_dir():
        raise ValidationError(f"{args.pasta} não é uma pasta")
    if args.salvar_base and partial:
        raise ValidationError("A base precisa de todos os documentos e pontos: tire --so e --ponto")
    for output in (args.relatorio, args.salvar_base):
        if output is not None and not output.parent.is_dir():
            raise ValidationError(f"{output.parent} não é uma pasta")
    raw_key = _load(args.gabarito)
    answer_key = parse_answer_key(raw_key)
    names = {} if args.nomes is None else _names(_load(args.nomes))

    # Before reading anything, because reading takes minutes.
    baseline = None if args.base is None else parse_baseline(_load(args.base))
    conditions = None
    accepted = set(args.aceitar)
    if baseline or args.salvar_base:
        conditions = Conditions(
            tools=tools(),
            answer_key=_hash(json.dumps([raw_key, names], sort_keys=True).encode()),
            documents={
                name: _hash(path.read_bytes())
                for name, path in find_documents(args.pasta).items()
                if name in answer_key
            },
        )
        if baseline and (differences := baseline.conditions.differences(conditions, args.so)):
            raise ValidationError(f"Não dá para comparar com a base: {'; '.join(differences)}")
        if args.salvar_base and args.salvar_base.exists():
            accepted |= parse_baseline(_load(args.salvar_base)).accepted

    result = await measure_folder(
        _definition(_load(args.template)),
        args.pasta,
        answer_key,
        names,
        options,
        on_document=lambda name: print(f"Lendo {name}", file=sys.stderr, flush=True),
        only_document=args.so,
        only_point=args.ponto,
    )
    if args.relatorio:
        _write(args.relatorio, render(result))
    incomplete = bool(result.unopened) or not result.points
    # A document that did not open says nothing about the reading.
    changes = (
        None if baseline is None or incomplete else find_changes(baseline, result.points, args.so, args.ponto)
    )
    if incomplete:
        print("INCOMPLETO")
    elif changes is not None:
        print("REPROVADO" if changes.worse else "PARCIAL" if partial else "APROVADO")
    print(summarize(result, changes))
    if args.ponto:
        print(describe_points(result.points))
    if incomplete:
        return 1
    if changes is not None and changes.worse:
        return 3
    if args.salvar_base and conditions is not None:
        saved = create_baseline(conditions, result.points, accepted)
        _write(args.salvar_base, json.dumps(saved.to_document(), ensure_ascii=False, indent=2))
        print(f"Base gravada em {args.salvar_base}")
    return 0


def _hash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _write(path: Path, text: str) -> None:
    try:
        path.write_text(f"{text}\n", encoding="utf-8", newline="\n")
    except OSError as error:
        raise ValidationError(f"Não foi possível gravar {path}: {error}") from error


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
