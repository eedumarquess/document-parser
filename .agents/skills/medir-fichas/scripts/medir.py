"""Mede as fichas fictícias em paralelo e mostra só o que mudou, ponto a ponto.

Rode da raiz do checkout que quer medir: uv run python <este arquivo> --salvar antes.json
Saída: 0 aprovado, 1 reprovado, 2 medição incompleta ou entrada inválida.
"""

import argparse
import asyncio
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import document_parser
from document_parser.measurement.answer_key import parse_answer_key
from document_parser.measurement.measure import measure_folder
from document_parser.worker.bootstrap import WorkerOptions

RIGHT, WRONG = "RIGHT", "WRONG_WITHOUT_WARNING"
LABELS = {RIGHT: "certas", "DOUBTFUL": "em dúvida", "UNREAD": "não lidas", WRONG: "erradas sem aviso"}
SHOWN = 20


def measure_one(folder: str, template: str, key: str) -> dict[str, Any]:
    """One document per process, so that the documents can be read at the same time."""
    raw = json.loads(Path(template).read_text(encoding="utf-8-sig"))
    answers = parse_answer_key(json.loads(Path(key).read_text(encoding="utf-8-sig")))
    name = next(Path(folder).iterdir()).name
    result = asyncio.run(
        measure_folder(
            raw.get("draft", raw), Path(folder), {name: answers[name]}, {}, WorkerOptions(), lambda _: None
        )
    )
    return {
        "opened": not result.unopened,
        "problems": result.problems,
        "points": {f"{point.document} {point.key}": point.outcome.value for point in result.points},
    }


def environment(source: Path) -> dict[str, str]:
    """What has to be equal for two measurements to be comparable. The code and the template may change."""
    tesseract = os.environ.get("TESSERACT_BINARY") or "tesseract"
    poppler = os.environ.get("PDFTOPPM_BINARY") or "pdftoppm"
    versions = []
    for command in ([tesseract, "--version"], [poppler, "-v"]):
        done = subprocess.run(command, capture_output=True, text=True, errors="replace", check=True)
        versions.append((done.stdout + done.stderr).splitlines()[0].strip())
    return {
        "tesseract": versions[0],
        "poppler": versions[1],
        "tessdata": os.environ.get("TESSDATA_PREFIX", ""),
        "fichas": hashlib.sha256(source.read_bytes()).hexdigest(),
    }


def compare(before: dict[str, str], after: dict[str, str]) -> tuple[list[str], list[str]]:
    worse: list[str] = []
    other: list[str] = []
    for point in sorted(before.keys() | after.keys()):
        old, new = before.get(point, "ausente"), after.get(point, "ausente")
        if old == new:
            continue
        line = f"  {point}: {LABELS.get(old, old)} -> {LABELS.get(new, new)}"
        (worse if old == RIGHT or new in (WRONG, "ausente") else other).append(line)
    return worse, other


def show(title: str, lines: list[str]) -> None:
    if lines:
        print(f"{title} ({len(lines)})", *lines[:SHOWN], sep="\n")
        if len(lines) > SHOWN:
            print(f"  ... e mais {len(lines) - SHOWN}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Mede as fichas fictícias e compara com outra medição")
    parser.add_argument("--fichas", type=Path, default=Path.home() / "Downloads" / "fichas_ficticias.zip")
    parser.add_argument("--template", type=Path, default=Path("examples/ficha-clinica.json"))
    parser.add_argument("--so", help="lê só uma ficha, como ficha_07.pdf; não serve para aprovar")
    parser.add_argument("--salvar", type=Path, help="grava o estado de cada ponto, sem os valores lidos")
    parser.add_argument("--base", type=Path, help="medição anterior, gravada com --salvar")
    parser.add_argument("--processos", type=int, default=min(4, max(1, (os.cpu_count() or 2) // 3)))
    args = parser.parse_args()
    for path in (args.fichas, args.template, *([args.base] if args.base else [])):
        if not path.is_file():
            parser.error(f"{path} não existe")

    # Both are inherited by the processes. The limit keeps the computer usable; it does not change the OCR.
    os.environ.setdefault("OMP_THREAD_LIMIT", "2")
    portuguese = Path.home() / ".pixbot" / "tessdata"
    if (portuguese / "por.traineddata").exists():
        os.environ.setdefault("TESSDATA_PREFIX", str(portuguese))

    current = environment(args.fichas)
    base = json.loads(args.base.read_text(encoding="utf-8")) if args.base else None
    if base and base["environment"] != current:
        parser.error("a base usou outras fichas ou outra versão do Tesseract ou do Poppler: meça de novo")

    print(f"Código medido: {Path(document_parser.__file__).parent}")
    started = time.perf_counter()
    with (
        tempfile.TemporaryDirectory(prefix="medir-fichas-") as directory,
        zipfile.ZipFile(args.fichas) as source,
    ):
        key = Path(source.extract("gabarito.json", directory))
        names = [item["arquivo"] for item in json.loads(key.read_text(encoding="utf-8-sig"))]
        if args.so:
            names = [name for name in names if name == args.so]
            if not names:
                parser.error(f"{args.so} não está no gabarito")
        folders = [str(Path(directory) / f"ficha-{index}") for index in range(len(names))]
        for name, folder in zip(names, folders, strict=True):
            source.extract(name, folder)
        with ProcessPoolExecutor(args.processos) as pool:
            jobs = [pool.submit(measure_one, folder, str(args.template), str(key)) for folder in folders]
            results = [job.result() for job in jobs]

    points = {point: outcome for result in results for point, outcome in result["points"].items()}
    counts = Counter(points.values())
    totals = ", ".join(f"{counts[outcome]} {label}" for outcome, label in LABELS.items())
    print(f"{len(names)} fichas, {len(points)} pontos em {time.perf_counter() - started:.0f} s: {totals}")
    show("Atenção", [f"  {problem}" for result in results for problem in result["problems"]])
    if not points or not all(result["opened"] for result in results):
        print("INCOMPLETO: alguma ficha não abriu. Nada foi gravado nem comparado.")
        return 2
    if args.salvar:
        args.salvar.write_text(
            json.dumps({"environment": current, "points": points}, indent=1, ensure_ascii=False),
            encoding="utf-8",
        )
    if base is None:
        return 0
    before = {
        point: old for point, old in base["points"].items() if not args.so or point.split()[0] == args.so
    }
    worse, other = compare(before, points)
    show("Piorou", worse)
    show("Outras mudanças", other)
    if args.so:
        print("PARCIAL: meça todas as fichas para aprovar.")
    else:
        print("REPROVADO" if worse else "APROVADO")
    return 1 if worse else 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    sys.exit(main())
