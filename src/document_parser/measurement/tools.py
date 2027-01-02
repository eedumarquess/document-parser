"""Versions of the external programs: with another one, the same code reads differently."""

import hashlib
import os
import re
from pathlib import Path

from ..infrastructure.native_tools import CommandRunner, run_native_command
from ..kernel.errors import ValidationError


def installed_tools(run: CommandRunner = run_native_command) -> dict[str, str]:
    """Same settings as the worker. Shows no path, because they may have the name of the user."""
    tesseract = os.environ.get("TESSERACT_BINARY", "").strip() or "tesseract"
    poppler = os.environ.get("PDFTOPPM_BINARY", "").strip() or "pdftoppm"
    language = os.environ.get("TESSERACT_LANGUAGE", "").strip() or "por"

    def lines(command: str, argument: str) -> list[str]:
        output = run(command, [argument])
        return [line.strip() for line in (output.stdout + output.stderr).splitlines() if line.strip()]

    return {
        "tesseract": ", ".join(lines(tesseract, "--version")[:2]),
        "poppler": lines(poppler, "-v")[0],
        "idioma": f"{language} {_language_hash(language, lines(tesseract, '--list-langs')[0])}",
    }


def _language_hash(language: str, header: str) -> str:
    """The data of a language has no version, and there are fast and precise ones with the same name."""
    found = re.search(r'"(.+)"', header)
    digest = hashlib.sha256()
    try:
        for name in language.split("+"):
            digest.update((Path(found[1] if found else "") / f"{name}.traineddata").read_bytes())
    except OSError as error:
        raise ValidationError(f"O Tesseract não tem os dados do idioma '{language}'") from error
    return digest.hexdigest()[:16]
