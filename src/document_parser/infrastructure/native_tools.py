"""Poppler (pdfinfo, pdftoppm) and Tesseract, called as external programs."""

import asyncio
import os
import re
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from ..kernel.errors import FatalFailureError
from ..kernel.records import Metadata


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

    async def render_pages(self, pdf: bytes) -> list[bytes]:
        """One PNG per page, in page order."""

        def render(path: Path) -> list[bytes]:
            prefix = f"{path.name}-page"
            self._run(self._pdftoppm, ["-png", str(path), str(path.with_name(prefix))])
            images = path.parent.glob(f"{prefix}-*.png")
            return [image.read_bytes() for image in sorted(images, key=_page_number)]

        return await _with_temporary_file(pdf, ".pdf", render)


def _page_number(image: Path) -> int:
    return int(image.stem.rsplit("-", 1)[-1])


@dataclass(frozen=True, slots=True)
class RecognizedText:
    text: str
    confidence_score: float
    raw_payload: Metadata


class TesseractOcrTools:
    def __init__(self, runner: CommandRunner = run_native_command) -> None:
        self._run = runner
        self._binary = _setting("TESSERACT_BINARY", "tesseract")
        self._language = _setting("TESSERACT_LANGUAGE", "por")

    async def recognize(self, image: bytes) -> RecognizedText:
        def recognize(path: Path) -> RecognizedText:
            output = self._run(self._binary, [str(path), "stdout", "-l", self._language])
            text = output.stdout.strip()
            return RecognizedText(
                text=text,
                confidence_score=0.9 if text else 0.12,
                raw_payload={"provider": "tesseract", "language": self._language, "stderr": output.stderr},
            )

        return await _with_temporary_file(image, ".png", recognize)
