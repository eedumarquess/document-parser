"""Poppler (pdfinfo, pdftoppm) and Tesseract, called as external programs."""

import asyncio
import csv
import os
import re
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from ..kernel.constants import DEFAULT_PAGE_DPI
from ..kernel.errors import FatalFailureError
from ..kernel.records import Metadata
from ..templates.engines import TesseractParams
from .unread_ink import Box, count_unread_lines


@dataclass(frozen=True, slots=True)
class CommandOutput:
    stdout: str
    stderr: str


type CommandRunner = Callable[[str, Sequence[str]], CommandOutput]


def run_native_command(command: str, args: Sequence[str]) -> CommandOutput:
    details: Metadata = {"command": command, "args": list(args)}
    try:
        completed = subprocess.run(
            [command, *args], capture_output=True, encoding="utf-8", errors="replace", check=True
        )
    except subprocess.CalledProcessError as error:
        details |= {"code": error.returncode, "stdout": error.stdout, "stderr": error.stderr}
        raise FatalFailureError("Native PDF/OCR command failed", {**details, "cause": str(error)}) from error
    except OSError as error:
        raise FatalFailureError(
            "Native PDF/OCR command failed", {**details, "code": error.errno, "cause": str(error)}
        ) from error
    return CommandOutput(completed.stdout, completed.stderr)


def _setting(name: str, default: str) -> str:
    return os.environ.get(name, "").strip() or default


async def _with_temporary_file[T](content: bytes, extension: str, work: Callable[[Path], T]) -> T:
    """Runs blocking work in a thread, with the content written to a private temporary directory."""

    def run() -> T:
        with tempfile.TemporaryDirectory(prefix="document-parser-") as directory:
            path = Path(directory) / f"input{extension}"
            path.write_bytes(content)
            return work(path)

    return await asyncio.to_thread(run)


class PopplerPdfTools:
    def __init__(self, runner: CommandRunner = run_native_command) -> None:
        self._run = runner
        self._pdfinfo = _setting("PDFINFO_BINARY", "pdfinfo")
        self._pdftoppm = _setting("PDFTOPPM_BINARY", "pdftoppm")

    async def count_pages(self, pdf: bytes) -> int:
        def count(path: Path) -> int:
            output = self._run(self._pdfinfo, [str(path)])
            match = re.search(r"^\s*Pages:\s+([0-9]+)\s*$", output.stdout, re.MULTILINE)
            if match is None:
                raise FatalFailureError(
                    "Unable to determine PDF page count via pdfinfo", {"tool": self._pdfinfo}
                )
            return int(match[1])

        return await _with_temporary_file(pdf, ".pdf", count)

    async def render_pages(self, pdf: bytes, dpi: int = DEFAULT_PAGE_DPI) -> list[bytes]:
        """One PNG per page, in page order."""

        def render(path: Path) -> list[bytes]:
            prefix = f"{path.name}-page"
            self._run(self._pdftoppm, ["-png", "-r", str(dpi), str(path), str(path.with_name(prefix))])
            images = path.parent.glob(f"{prefix}-*.png")
            return [image.read_bytes() for image in sorted(images, key=_page_number)]

        return await _with_temporary_file(pdf, ".pdf", render)


def _page_number(image: Path) -> int:
    return int(image.stem.rsplit("-", 1)[-1])


@dataclass(frozen=True, slots=True)
class RecognizedWord:
    text: str
    confidence: float
    """From 0 to 1."""
    box: Box
    """Left, top, width and height, in pixels."""


@dataclass(frozen=True, slots=True)
class RecognizedText:
    text: str
    confidence_score: float
    """Mean confidence of the words, from 0 to 1."""
    raw_payload: Metadata
    words: tuple[RecognizedWord, ...] = ()
    unread_lines: int = 0
    """Lines of ink on the page without any word."""


class TesseractOcrTools:
    def __init__(self, runner: CommandRunner = run_native_command, psm: str | None = None) -> None:
        self._run = runner
        self._binary = _setting("TESSERACT_BINARY", "tesseract")
        self._language = _setting("TESSERACT_LANGUAGE", "por")
        self._psm = psm

    async def recognize(self, image: bytes) -> RecognizedText:
        def recognize(path: Path) -> RecognizedText:
            result = path.with_name("output")
            output = self._run(
                self._binary,
                [
                    str(path),
                    str(result),
                    "-l",
                    self._language,
                    *(["--psm", self._psm] if self._psm else []),
                    # One run writes the text and, per word, its confidence and position.
                    "-c",
                    "tessedit_create_txt=1",
                    "-c",
                    "tessedit_create_tsv=1",
                ],
            )
            text = result.with_suffix(".txt").read_text(encoding="utf-8", errors="replace").strip()
            words = _read_words(result.with_suffix(".tsv"))
            confidence = (
                round(sum(word.confidence for word in words) / len(words), 2) if text and words else 0.12
            )
            unread_lines = count_unread_lines(path, [word.box for word in words])
            return RecognizedText(
                text=text,
                confidence_score=confidence,
                raw_payload={
                    "provider": "tesseract",
                    "language": self._language,
                    "stderr": output.stderr,
                    "wordCount": len(words),
                    "unreadLines": unread_lines,
                },
                words=words,
                unread_lines=unread_lines,
            )

        return await _with_temporary_file(image, ".png", recognize)


class SparseTextOcr:
    """A second OCR pass, for when the usual one finds too few labels to align a noisy page.

    `--psm 11` treats the page as scattered text instead of the usual blocks of layout, which the
    automatic mode misjudges on some scans (measured in issue #14 of document-parser).
    """

    def __init__(self, tools: TesseractOcrTools | None = None) -> None:
        self._tools = tools or TesseractOcrTools(psm="11")

    async def recognize(self, image: bytes) -> tuple[RecognizedWord, ...]:
        return (await self._tools.recognize(image)).words


class TesseractPointOcr:
    """Reads the image of one field, the way the template asks for."""

    def __init__(self, runner: CommandRunner = run_native_command) -> None:
        self._run = runner
        self._binary = _setting("TESSERACT_BINARY", "tesseract")

    async def recognize(self, image: bytes, params: TesseractParams) -> tuple[RecognizedWord, ...]:
        def recognize(path: Path) -> tuple[RecognizedWord, ...]:
            result, settings = path.with_name("output"), path.with_name("settings")
            lines = ["tessedit_create_tsv 1"]
            if params.allowed_characters is not None:
                # In a file, because the command line of Windows loses the accents.
                lines.append(f"tessedit_char_whitelist {params.allowed_characters}")
            settings.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
            layout = "7" if params.single_line else "6"  # one line, or one block of lines
            self._run(
                self._binary,
                [str(path), str(result), "-l", params.language, "--psm", layout, str(settings)],
            )
            return _read_words(result.with_suffix(".tsv"))

        return await _with_temporary_file(image, ".png", recognize)


def _read_words(tsv: Path) -> tuple[RecognizedWord, ...]:
    """In reading order. Blank entries are layout blocks, not words."""
    with tsv.open(encoding="utf-8", errors="replace", newline="") as source:
        return tuple(
            RecognizedWord(
                text=row["text"].strip(),
                confidence=round(float(row["conf"]) / 100, 2),
                box=(int(row["left"]), int(row["top"]), int(row["width"]), int(row["height"])),
            )
            for row in csv.DictReader(source, delimiter="\t", quoting=csv.QUOTE_NONE)
            if row["level"] == "5" and (row["text"] or "").strip()
        )
