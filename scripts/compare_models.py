"""Compares local vision models with Tesseract on the handwritten fields of the clinical form (issue #22).

A measurement, not part of the product. No image leaves the computer: the only address is the local
Ollama, and its cloud models are refused. Three steps, each one with its files in the output folder:

uv run python scripts/compare_models.py crops  FICHAS SAIDA
uv run python scripts/compare_models.py read   FICHAS SAIDA [--run nome] [--engines ...] [--sample N]
uv run python scripts/compare_models.py report FICHAS SAIDA [--run nome]

FICHAS has ficha_*.pdf and gabarito.json. SAIDA has to be outside the repository: the crops show the forms.

How a page is placed:

- "sistema": the alignment of the worker, with the same labels and limits. A page that it refuses would
  not be read by the product.
- "manual": only for the pages it refuses, and only for this comparison. Four corners of the printed
  frame, measured by eye in the scan, straighten the page. Always reported apart.

What each reading counts as, decided before measuring. The marks of Markdown and HTML and the printed
labels of the crop are removed from every answer first, and one with only punctuation counts as empty.
A printed label read wrong stays in the answer, because the system could not tell it from a value.

Paper with something written:

- certo: the same value. Numbers, dates and codes: character by character, ignoring spaces, case, point
  or comma, and which separator a date, a CRM or a CID has (bar, hyphen or, in a date, point).
  Text: the same letters and digits, ignoring accents, case, punctuation and spaces.
- inventado: wrong, and somebody could believe it. Numbers, dates and codes: in the format of the field
  and, if it has one, inside its range. Text: looks like words, and is either far from what is written
  (similarity below 0.75) or has other digits.
- erro visível: wrong, but out of the format or the range, or text that does not look like words.
- erro de letra: only for text. At least 0.75 of similarity, and the same digits.
- disse em branco: the model says that there is nothing written.
- não leu: the model says that it cannot read, the engine returns nothing, or the call fails.

Blank paper:

- certo: says that it is blank, or returns nothing.
- não leu: says that it cannot read, or the call fails.
- inventado: any value that looks like words or has a digit.
- erro visível: any other noise.
"""

import argparse
import asyncio
import base64
import ctypes
import io
import json
import re
import statistics
import subprocess
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageDraw, ImageFont, ImageOps

from document_parser.infrastructure.images import open_gray_page
from document_parser.infrastructure.native_tools import (
    CommandOutput,
    PopplerPdfTools,
    SparseTextOcr,
    TesseractOcrTools,
)
from document_parser.templates.engines import AnchorDefinition
from document_parser.templates.template import Position, parse_template_definition
from document_parser.templates.text_folding import fold_for_matching as fold
from document_parser.templates.text_folding import only_letters
from document_parser.worker.reading.alignment import find_placement
from document_parser.worker.reading.sheet import Sheet

ROOT = Path(__file__).parents[1]
FIELDS = Path(__file__).with_name("compare_models_fields.json")
TEMPLATE = ROOT / "examples" / "ficha-clinica.json"

OLLAMA = "http://127.0.0.1:11434"
TESSERACT = "tesseract"
PROMPT = (
    "Transcreva o que está escrito à mão nesta imagem, exatamente como está, letra por letra. "
    "Não corrija, não complete e não adivinhe. "
    "Ignore o texto impresso, as linhas do formulário e o que estiver riscado. "
    "Responda só com a transcrição, sem explicar. "
    "Se não houver nada escrito à mão, responda apenas EM BRANCO. "
    "Se não conseguir ler, responda apenas ILEGÍVEL."
)
# Model and prompt of each engine. glm-ocr was trained with a fixed prompt, so it is measured with both.
ENGINES = {
    "qwen3-vl:4b-instruct": ("qwen3-vl:4b-instruct", PROMPT),
    "qwen3-vl:8b-instruct": ("qwen3-vl:8b-instruct", PROMPT),
    "glm-ocr": ("glm-ocr", PROMPT),
    "glm-ocr-prompt-proprio": ("glm-ocr", "Text Recognition:"),
}
OPTIONS = {"temperature": 0, "seed": 22, "num_ctx": 4096, "num_predict": 200}
CALL_TIMEOUT = 120.0  # seconds
LOAD_TIMEOUT = 600.0

SCALE = 2  # the scans have 150 DPI, and OCR is usually given 300. Every engine gets the same image
BORDER = 20  # pixels of white paper around the crop

SIMILAR = 0.75
WORD = re.compile(r"[a-z]{3,}")
MARKUP = re.compile(r"```\w*|</?[a-zA-Z][^<>]*>")
FORMATS = {
    "data": re.compile(r"\d{2}/\d{2}/\d{4}"),
    "numero": re.compile(r"\d+(,\d+)?"),
    "pressao": re.compile(r"\d{2,3}x\d{2,3}"),
    "crm": re.compile(r"\d{4,7}/[a-z]{2}"),
    "cid": re.compile(r"[a-z]\d{2}(,\d)?(/[a-z]\d{2}(,\d)?)*"),
}

CERTAIN = "certo"
INVENTED = "inventado"
VISIBLE = "erro visível"
SPELLING = "erro de letra"
SAID_BLANK = "disse em branco"
UNREAD = "não leu"
WRONG = (INVENTED, VISIBLE, SPELLING, SAID_BLANK)

# The criterion of the issue. It does not say how much "rarely" is: 5% is the choice of this script.
MAX_INVENTED_SHARE = 0.05
MAX_SECONDS_PER_PAGE = 60.0


@dataclass(frozen=True, slots=True)
class Field:
    key: str
    page: int
    position: Position
    kind: str
    """data, numero, pressao, crm, cid or texto."""
    printed: tuple[str, ...]
    """What the form itself has inside the crop."""
    many_lines: bool
    limits: tuple[float, float] | None


@dataclass(frozen=True, slots=True)
class Crop:
    document: str
    page: int
    field: str
    alignment: str
    """sistema or manual."""
    image: str

    @property
    def name(self) -> str:
        return f"{self.document}/{self.field}"


@dataclass(frozen=True, slots=True)
class Reading:
    engine: str
    crop: str
    answer: str | None
    """None when the call failed."""
    seconds: float
    detail: str = ""


def load_fields() -> dict[str, Field]:
    return {
        item["chave"]: Field(
            key=item["chave"],
            page=item["pagina"],
            position=Position(page=item["pagina"], box=tuple(item["posicao"])),
            kind=item["tipo"],
            printed=tuple(item["impresso"]),
            many_lines=item["linhas"] == "varias",
            limits=tuple(item["faixa"]) if "faixa" in item else None,
        )
        for item in _load(FIELDS)["campos"]
    }


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


# --- crops ---


async def make_crops(forms: Sequence[Path], output: Path) -> None:
    measured = _load(FIELDS)
    fields = load_fields()
    alignment = parse_template_definition(_load(TEMPLATE)["draft"]).alignment
    if alignment is None:
        raise SystemExit("O template da ficha não tem alinhamento")
    anchors = [
        *alignment.anchors,
        *(AnchorDefinition.model_validate(item) for item in measured["rotulosPagina4"]),
    ]
    folder = output / "recortes"
    folder.mkdir(parents=True, exist_ok=True)
    crops: list[Crop] = []
    for path in forms:
        pages = await PopplerPdfTools().render_pages(path.read_bytes())
        for number, content in enumerate(pages, start=1):
            on_page = [field for field in fields.values() if field.page == number]
            image = await open_gray_page(content)
            sheet = await _align(image, content, number, anchors, alignment.min_anchors, on_page)
            kind = "sistema"
            if sheet is None:
                corners = measured["marcosNaFicha"].get(path.stem, {}).get(str(number))
                if corners is None:
                    print(f"{path.stem} página {number}: não encaixou, {len(on_page)} campos de fora")
                    continue
                kind = "manual"
                sheet = Sheet(_straighten(image, measured["marcosDoFormulario"][str(number)], corners))
            print(f"{path.stem} página {number}: {kind}, {len(on_page)} campos", flush=True)
            for field in on_page:
                piece = sheet.crop(field.position)
                if piece is None:
                    print(f"{path.stem} {field.key}: fora da imagem")
                    continue
                name = f"{path.stem}-{field.key}.png"
                _enlarge(piece[0]).save(folder / name)
                crops.append(Crop(path.stem, number, field.key, kind, name))
    (output / "recortes.json").write_text(
        json.dumps([asdict(crop) for crop in crops], ensure_ascii=False, indent=1), encoding="utf-8"
    )
    _contact_sheets(crops, folder, output / "conferencia")
    print(f"{len(crops)} recortes em {folder}")


async def _align(
    image: Image.Image,
    content: bytes,
    page: int,
    anchors: Sequence[AnchorDefinition],
    min_anchors: int,
    fields: Sequence[Field],
) -> Sheet | None:
    """Like the worker: the usual OCR and, if the page does not fit, the one for scattered text."""
    on_page = [anchor for anchor in anchors if anchor.page == page]
    centers = [
        ((left + right) / 2, (top + bottom) / 2)
        for left, top, right, bottom in (field.position.box for field in fields)
    ]
    words = (await TesseractOcrTools().recognize(content)).words
    placement = find_placement(on_page, words, image.size, min_anchors, centers)
    if placement is None:
        words = await SparseTextOcr().recognize(content)
        placement = find_placement(on_page, words, image.size, min_anchors, centers)
    return None if placement is None else Sheet(image, placement)


def _straighten(
    image: Image.Image, form: Sequence[Sequence[float]], scan: Sequence[Sequence[float]]
) -> Image.Image:
    """The page with the four corners of the scan moved to where the form has them."""
    width, height = image.size
    rows: list[list[float]] = []
    for (across, down), (scan_across, scan_down) in zip(form, scan, strict=True):
        x, y, u, v = across * width, down * height, scan_across * width, scan_down * height
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y, u])
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y, v])
    return image.transform(
        image.size, Image.Transform.PERSPECTIVE, _solve(rows), Image.Resampling.BICUBIC, fillcolor=255
    )


def _solve(rows: list[list[float]]) -> list[float]:
    """Linear equations, by elimination. The last number of each row is the result."""
    size = len(rows)
    for column in range(size):
        pivot = max(range(column, size), key=lambda row: abs(rows[row][column]))
        rows[column], rows[pivot] = rows[pivot], rows[column]
        rows[column] = [value / rows[column][column] for value in rows[column]]
        for row in range(size):
            if row != column:
                factor = rows[row][column]
                rows[row] = [a - factor * b for a, b in zip(rows[row], rows[column], strict=True)]
    return [row[-1] for row in rows]


def _enlarge(crop: Image.Image) -> Image.Image:
    size = (crop.width * SCALE, crop.height * SCALE)
    return ImageOps.expand(crop.resize(size, Image.Resampling.BICUBIC), BORDER, 255)


def _contact_sheets(crops: Sequence[Crop], folder: Path, output: Path) -> None:
    """One image per field, with every document, to check by eye that the crops are in the right place."""
    output.mkdir(parents=True, exist_ok=True)
    font = ImageFont.load_default(20)
    by_field: defaultdict[str, list[Crop]] = defaultdict(list)
    for crop in crops:
        by_field[crop.field].append(crop)
    for key, same in by_field.items():
        images = [Image.open(folder / crop.image) for crop in same]
        sheet = Image.new("RGB", (max(i.width for i in images), sum(i.height + 26 for i in images)), "navy")
        draw, top = ImageDraw.Draw(sheet), 0
        for crop, image in zip(same, images, strict=True):
            draw.text((4, top + 1), f"{crop.document} ({crop.alignment})", font=font, fill="white")
            sheet.paste(image, (0, top + 26))
            top += image.height + 26
        sheet.save(output / f"{key}.png")


# --- read ---


class LocalOllama:
    def __init__(self) -> None:
        # Without trust_env, a proxy set in the system would receive the images.
        self._http = httpx.Client(base_url=OLLAMA, timeout=CALL_TIMEOUT, trust_env=False)

    def ensure_local(self, model: str) -> None:
        if "cloud" in model.lower():
            raise SystemExit(f"{model} roda na nuvem, e nenhuma imagem pode sair do computador")
        response = self._http.post("/api/show", json={"model": model})
        if response.is_error:
            raise SystemExit(f"{model} não está no Ollama: {response.text}")
        if response.json().get("remote_host") or response.json().get("remote_model"):
            raise SystemExit(f"{model} é um atalho para um modelo remoto")

    def load(self, model: str) -> dict[str, Any]:
        """Loads the model and says how much of it is in the GPU."""
        started = time.perf_counter()
        self._http.post(
            "/api/generate",
            json={"model": model, "options": OPTIONS, "keep_alive": "30m"},
            timeout=LOAD_TIMEOUT,
        ).raise_for_status()
        seconds = time.perf_counter() - started
        loaded = self._http.get("/api/ps").raise_for_status().json()["models"]
        mine = next(item for item in loaded if item["name"].startswith(model))
        size, in_gpu = mine["size"], mine["size_vram"]
        return {
            "segundos para carregar": round(seconds, 1),
            "memória (MB)": round(size / 2**20),
            "na GPU (MB)": round(in_gpu / 2**20),
            "na CPU (MB)": round((size - in_gpu) / 2**20),
            "contexto": mine.get("context_length"),
            "outros modelos carregados": len(loaded) - 1,
        }

    def unload(self, model: str) -> None:
        self._http.post("/api/generate", json={"model": model, "keep_alive": 0}).raise_for_status()

    def read(self, engine: str, crop: Crop, image: bytes) -> Reading:
        model, prompt = ENGINES[engine]
        message = {
            "role": "user",
            "content": prompt,
            "images": [base64.b64encode(image).decode("ascii")],
        }
        request = {
            "model": model,
            "stream": False,
            "options": OPTIONS,
            "keep_alive": "30m",
            "messages": [message],
        }
        started = time.perf_counter()
        try:
            body = self._http.post("/api/chat", json=request).raise_for_status().json()
            answer = str(body["message"]["content"]).strip()
        except (httpx.HTTPError, ValueError, KeyError) as error:
            seconds = time.perf_counter() - started
            return Reading(engine, crop.name, None, seconds, f"{type(error).__name__}: {error}")
        seconds = time.perf_counter() - started
        detail = f"{body.get('prompt_eval_count')}+{body.get('eval_count')} tokens, {body.get('done_reason')}"
        return Reading(engine, crop.name, answer, seconds, detail)


class MeasuredCommand:
    """Runs Tesseract like the worker does, and keeps the most memory that it used."""

    def __init__(self) -> None:
        self.peak_bytes = 0

    def __call__(self, command: str, args: Sequence[str]) -> CommandOutput:
        process = subprocess.Popen(
            [command, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
        )
        stdout, stderr = process.communicate()
        if process.returncode:
            raise RuntimeError(f"{command}: {stderr.strip()}")
        self.peak_bytes = max(self.peak_bytes, _peak_memory(process))
        return CommandOutput(stdout, stderr)


def _peak_memory(process: subprocess.Popen[str]) -> int:
    """Windows keeps the numbers of a finished process while its handle is open. 0 in other systems."""
    if sys.platform != "win32":
        return 0
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = (
            ("size", wintypes.DWORD),
            ("page_faults", wintypes.DWORD),
            ("peak_working_set", ctypes.c_size_t),
            *((f"other_{index}", ctypes.c_size_t) for index in range(7)),
        )

    counters = Counters(size=ctypes.sizeof(Counters))
    handle = wintypes.HANDLE(int(process._handle))  # type: ignore[attr-defined]
    ctypes.windll.kernel32.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.size)
    return int(counters.peak_working_set)


class Tesseract:
    def __init__(self, fields: dict[str, Field]) -> None:
        self.command = MeasuredCommand()
        self._fields = fields

    def read(self, crop: Crop, image: bytes) -> Reading:
        """One line, or one block of text when the field has several lines to write on."""
        mode = "6" if self._fields[crop.field].many_lines else "7"
        started = time.perf_counter()
        try:
            text = asyncio.run(TesseractOcrTools(self.command, psm=mode).recognize(image)).text
        except RuntimeError as error:
            return Reading(TESSERACT, crop.name, None, time.perf_counter() - started, str(error))
        return Reading(TESSERACT, crop.name, text, time.perf_counter() - started)


def read_crops(output: Path, run: str, engines: Sequence[str], sample: int | None) -> None:
    """Continues a run that stopped: what it already has is not read again."""
    crops = load_crops(output)
    if sample is not None:
        crops = [crops[index * len(crops) // sample] for index in range(min(sample, len(crops)))]
    folder = output / run
    folder.mkdir(parents=True, exist_ok=True)
    results, memory_file = folder / "leituras.jsonl", folder / "memoria.json"
    done = {(reading.engine, reading.crop) for reading in load_readings(results)}
    memory: dict[str, Any] = _load(memory_file) if memory_file.exists() else {}
    ollama, tesseract = LocalOllama(), Tesseract(load_fields())
    for engine in engines:
        if engine != TESSERACT:
            ollama.ensure_local(ENGINES[engine][0])
    for engine in engines:
        pending = [crop for crop in crops if (engine, crop.name) not in done]
        print(f"{engine}: {len(pending)} recortes", flush=True)
        if not pending:
            continue
        read: Callable[[Crop, bytes], Reading] = tesseract.read
        if engine != TESSERACT:
            memory[engine] = ollama.load(ENGINES[engine][0])
            # The first image also prepares the model for images, which is not part of reading a page.
            # It is not one of the crops: Ollama would answer it again from its cache.
            first = ollama.read(engine, pending[0], _white_image())
            memory[engine]["primeira chamada (s)"] = round(first.seconds, 1)
            read = _reader_of(ollama, engine)
        with results.open("a", encoding="utf-8") as file:
            for crop in pending:
                reading = read(crop, _image(output, crop))
                file.write(json.dumps(asdict(reading), ensure_ascii=False) + "\n")
                file.flush()
        if engine == TESSERACT:
            memory[engine] = {"memória (MB)": round(tesseract.command.peak_bytes / 2**20)}
        else:
            ollama.unload(ENGINES[engine][0])
        memory_file.write_text(json.dumps(memory, ensure_ascii=False, indent=1), encoding="utf-8")


def _reader_of(ollama: LocalOllama, engine: str) -> Callable[[Crop, bytes], Reading]:
    return lambda crop, image: ollama.read(engine, crop, image)


def _white_image() -> bytes:
    content = io.BytesIO()
    Image.new("L", (600, 120), 255).save(content, "PNG")
    return content.getvalue()


def _image(output: Path, crop: Crop) -> bytes:
    return (output / "recortes" / crop.image).read_bytes()


def load_crops(output: Path) -> list[Crop]:
    path = output / "recortes.json"
    if not path.exists():
        raise SystemExit("Faça os recortes antes: compare_models.py crops FICHAS SAIDA")
    return [Crop(**item) for item in _load(path)]


def load_readings(path: Path) -> list[Reading]:
    if not path.exists():
        return []
    return [Reading(**json.loads(line)) for line in path.read_text(encoding="utf-8").splitlines()]


# --- what each reading counts as ---


def classify(field: Field, expected: str | None, answer: str | None) -> str:
    """See the rules at the top. expected is None when nothing is written on the paper."""
    if answer is None:
        return UNREAD
    plain = fold(MARKUP.sub(" ", answer))
    if "ilegivel" in plain:
        return UNREAD
    said_blank = re.sub(r"[^a-z]", "", plain) == "embranco"
    value = _without_printed(plain, field.printed)
    if said_blank or not only_letters(value):  # of any alphabet: a model may answer in Chinese
        if expected is None:
            return CERTAIN
        return SAID_BLANK if said_blank else UNREAD
    if expected is None:
        return INVENTED if _looks_like_words(value) or re.search(r"\d", value) else VISIBLE
    wanted = fold(expected)
    if field.kind != "texto":
        code = _code(field.kind, value)
        if code == _code(field.kind, wanted):
            return CERTAIN
        return INVENTED if _is_believable(field, code) else VISIBLE
    if only_letters(value) == only_letters(wanted):
        return CERTAIN
    same_digits = re.findall(r"\d+", value) == re.findall(r"\d+", wanted)
    if same_digits and similarity(value, wanted) >= SIMILAR:
        return SPELLING
    return INVENTED if _looks_like_words(value) else VISIBLE


def _without_printed(plain: str, printed: Iterable[str]) -> str:
    for label in printed:
        words = re.findall(r"[a-z0-9]+", fold(label))
        plain = re.sub(r"\b" + r"[^a-z0-9]+".join(words) + r"\b", " ", plain)
    return " ".join(plain.split())


def _code(kind: str, text: str) -> str:
    code = re.sub(r"\s", "", text).replace("×", "x").strip(".,;:|_-()")
    if kind in ("data", "crm", "cid"):
        code = re.sub(r"[-–—.]" if kind == "data" else r"[-–—]", "/", code)
    return code.replace(".", ",")


def similarity(value: str, wanted: str) -> float:
    return SequenceMatcher(None, only_letters(value), only_letters(wanted), autojunk=False).ratio()


def _looks_like_words(text: str) -> bool:
    """At least half of the letters and digits are in words: three letters or more, not only vowels or
    only consonants."""
    words = [
        word for word in WORD.findall(text) if re.search("[aeiou]", word) and re.search("[^aeiou]", word)
    ]
    return 2 * sum(map(len, words)) >= max(1, len(only_letters(text)))


def _is_believable(field: Field, code: str) -> bool:
    if not FORMATS[field.kind].fullmatch(code):
        return False
    if field.kind == "data":
        try:
            datetime.strptime(code, "%d/%m/%Y")
        except ValueError:
            return False
    if field.limits is not None:
        return field.limits[0] <= float(code.replace(",", ".")) <= field.limits[1]
    return True


# --- report ---


@dataclass(frozen=True, slots=True)
class Row:
    reading: Reading
    crop: Crop
    field: Field
    quality: str
    expected: str | None
    outcome: str


def write_report(forms: Path, output: Path, run: str) -> None:
    fields, crops = load_fields(), {crop.name: crop for crop in load_crops(output)}
    answers = {Path(item["arquivo"]).stem: item for item in _load(forms / "gabarito.json")}
    unknown = {key for item in answers.values() for key in item["manuscrito"]} - fields.keys()
    if unknown:
        raise SystemExit(f"Campos do gabarito sem posição: {', '.join(sorted(unknown))}")
    rows = []
    for reading in load_readings(output / run / "leituras.jsonl"):
        crop = crops[reading.crop]
        field, document = fields[crop.field], answers.get(crop.document)
        expected = None if document is None else document["manuscrito"].get(crop.field)
        quality = "ficha vazia" if document is None else document["qualidade"]
        outcome = classify(field, expected, reading.answer)
        rows.append(Row(reading, crop, field, quality, expected, outcome))
    text = render(rows, _load(output / run / "memoria.json"))
    (output / run / "relatorio.md").write_text(text, encoding="utf-8")
    (output / run / "leituras.md").write_text(_render_readings(rows), encoding="utf-8")
    print(text)


def render(rows: Sequence[Row], memory: dict[str, Any]) -> str:
    engines = list(dict.fromkeys(row.reading.engine for row in rows))
    written = [row for row in rows if row.expected is not None]
    exact = [row for row in written if row.field.kind != "texto"]
    blank = [row for row in rows if row.expected is None]
    parts = ["As fichas são geradas por computador: não há letra de gente nem foto de verdade."]
    parts += ["## Campos escritos à mão", _outcome_table(engines, written)]
    parts += ["## Só números, datas e códigos", _outcome_table(engines, exact)]
    parts += ["## Papel em branco", _outcome_table(engines, blank)]
    for quality in ("leve", "média", "ruim"):
        parts += [
            f"## Qualidade {quality}: campos escritos",
            _outcome_table(engines, [row for row in written if row.quality == quality]),
            f"## Qualidade {quality}: só números, datas e códigos",
            _outcome_table(engines, [row for row in exact if row.quality == quality]),
        ]
    for alignment in ("sistema", "manual"):
        parts += [
            f"## Campos escritos em páginas com alinhamento {alignment}",
            _outcome_table(engines, [row for row in written if row.crop.alignment == alignment]),
        ]
    parts += ["## Tempo e memória", _resource_table(engines, rows, memory)]
    parts += ["## Critério", _criterion_table(engines, rows)]
    return "\n\n".join(parts) + "\n"


def _outcome_table(engines: Sequence[str], rows: Sequence[Row]) -> str:
    table = [["Motor", "Recortes", CERTAIN, *WRONG, UNREAD]]
    for engine in engines:
        counts = Counter(row.outcome for row in rows if row.reading.engine == engine)
        numbers = [counts.total(), *(counts[outcome] for outcome in (CERTAIN, *WRONG, UNREAD))]
        table.append([engine, *map(str, numbers)])
    return _markdown(table)


def _seconds_per_page(rows: Sequence[Row], engine: str) -> list[float]:
    """Every field of the page, blank or not, because the system does not know which ones are."""
    pages: defaultdict[tuple[str, int], float] = defaultdict(float)
    for row in rows:
        if row.reading.engine == engine:
            pages[row.crop.document, row.crop.page] += row.reading.seconds
    return list(pages.values())


def _resource_table(engines: Sequence[str], rows: Sequence[Row], memory: dict[str, Any]) -> str:
    table = [["Motor", "s por recorte", "s por página (mediana)", "s por página (máximo)", "Memória"]]
    for engine in engines:
        seconds = [row.reading.seconds for row in rows if row.reading.engine == engine]
        pages = _seconds_per_page(rows, engine)
        used = ", ".join(f"{name}: {value}" for name, value in memory.get(engine, {}).items())
        numbers = (statistics.mean(seconds), statistics.median(pages), max(pages))
        table.append([engine, *(f"{number:.1f}" for number in numbers), used])
    return _markdown(table)


def _criterion_table(engines: Sequence[str], rows: Sequence[Row]) -> str:
    """Two readings of "fewer wrong numbers", because Tesseract often returns nothing on the bad pages.

    Nothing is not a wrong number, and an engine that never answers has none. So the first reading also
    asks for at least as many right ones, and the second counts what was not read as wrong.
    """
    bad = [
        row
        for row in rows
        if row.quality == "ruim" and row.expected is not None and row.field.kind != "texto"
    ]

    def count(engine: str, outcomes: Sequence[str]) -> int:
        return sum(row.reading.engine == engine and row.outcome in outcomes for row in bad)

    table = [
        [
            "Motor",
            "Números errados nas ruins",
            "Não lidos nas ruins",
            "Certos nas ruins",
            "Inventou",
            "s na página mais lenta",
            "Cumpre",
            "Cumpre, se não lido contar como errado",
        ]
    ]
    base_wrong, base_right = count(TESSERACT, WRONG), count(TESSERACT, [CERTAIN])
    for engine in engines:
        mine = [row for row in rows if row.reading.engine == engine]
        invented = sum(row.outcome == INVENTED for row in mine) / len(mine)
        wrong, right = count(engine, WRONG), count(engine, [CERTAIN])
        slowest = max(_seconds_per_page(rows, engine))
        safe = invented <= MAX_INVENTED_SHARE and slowest <= MAX_SECONDS_PER_PAGE
        verdicts = (safe and wrong < base_wrong and right >= base_right, safe and right > base_right)
        table.append(
            [
                engine,
                *map(str, (wrong, count(engine, [UNREAD]), right)),
                f"{invented:.0%}",
                f"{slowest:.0f}",
                *("-" if engine == TESSERACT else "sim" if meets else "não" for meets in verdicts),
            ]
        )
    return _markdown(table) + (
        f"\n\nCumpre: menos números errados que o Tesseract nas fichas ruins, sem acertar menos que ele; "
        f"inventa em até {MAX_INVENTED_SHARE:.0%} de todos os recortes; "
        f"até {MAX_SECONDS_PER_PAGE:.0f} s na página mais lenta."
    )


def _render_readings(rows: Sequence[Row]) -> str:
    table = [["Motor", "Ficha", "Campo", "No papel", "Leu", "Resultado", "s", "Detalhe"]]
    for row in rows:
        table.append(
            [
                row.reading.engine,
                f"{row.crop.document} ({row.quality}, {row.crop.alignment})",
                row.crop.field,
                row.expected or "",
                (row.reading.answer or "").replace("|", "¦").replace("\n", " / "),
                row.outcome,
                f"{row.reading.seconds:.1f}",
                row.reading.detail,
            ]
        )
    return _markdown(table) + "\n"


def _markdown(table: Sequence[Sequence[str]]) -> str:
    lines = ["| " + " | ".join(cells) + " |" for cells in table]
    lines.insert(1, "| " + " | ".join("---" for _ in table[0]) + " |")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Compara modelos de visão locais nos campos à mão da ficha")
    parser.add_argument("step", choices=("crops", "read", "report"))
    parser.add_argument("fichas", type=Path, help="pasta com ficha_*.pdf e gabarito.json")
    parser.add_argument("saida", type=Path, help="pasta fora do repositório")
    parser.add_argument("--run", default="medicao", help="nome da rodada, uma subpasta de SAIDA")
    parser.add_argument(
        "--engines",
        nargs="+",
        choices=(TESSERACT, *ENGINES),
        default=[TESSERACT, *ENGINES],
        help="motores, nessa ordem",
    )
    parser.add_argument("--sample", type=int, help="lê só alguns recortes, espalhados")
    args = parser.parse_args()
    if args.saida.resolve().is_relative_to(ROOT):
        print("A pasta de saída tem que ficar fora do repositório", file=sys.stderr)
        return 2
    if args.step == "crops":
        asyncio.run(make_crops(sorted(args.fichas.glob("ficha_*.pdf")), args.saida))
    elif args.step == "read":
        read_crops(args.saida, args.run, args.engines, args.sample)
    else:
        write_report(args.fichas, args.saida, args.run)
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
