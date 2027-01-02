"""The measurement compared with the last one the owner approved."""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from document_parser.infrastructure.native_tools import CommandOutput
from document_parser.kernel.errors import ValidationError
from document_parser.measurement.__main__ import main
from document_parser.measurement.tools import installed_tools
from document_parser.worker.bootstrap import WorkerOptions

from .form import FixedOcr, draw_page, png, question

QUESTIONS = ("fuma", "sono", "dor")
DOUBTFUL = ["Nunca", "Sim"]


class Bench:
    """Two documents whose answers are always "Sim". The marks on the paper decide what is read."""

    def __init__(self, folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.folder = folder
        self.base = folder / "base.json"
        self.tools = {"tesseract": "5.4"}
        self._capsys = capsys
        (folder / "documentos").mkdir()
        self.answer(["a.png", "b.png"])
        self.template(QUESTIONS)
        self.draw("a.png")
        self.draw("b.png")

    def template(self, keys: Sequence[str]) -> None:
        questions = [question(key) for key in keys]
        self._write("template.json", {"fields": [], "questions": questions})

    def answer(self, names: Sequence[str]) -> None:
        self._write("gabarito.json", [{"arquivo": name, **dict.fromkeys(QUESTIONS, "Sim")} for name in names])

    def draw(self, name: str, **marks: list[str]) -> None:
        content = png(draw_page({key: marks.get(key, ["Sim"]) for key in QUESTIONS}))
        (self.folder / "documentos" / name).write_bytes(content)

    def run(self, *extra: str) -> tuple[int, str]:
        args = [str(self.folder / name) for name in ("template.json", "documentos", "gabarito.json")]
        code = main([*args, *extra], WorkerOptions(ocr=FixedOcr()), lambda: self.tools)
        printed = self._capsys.readouterr()
        return code, printed.out + printed.err

    def save(self, *extra: str) -> tuple[int, str]:
        return self.run("--salvar-base", str(self.base), *extra)

    def compare(self, *extra: str) -> tuple[int, str]:
        return self.run("--base", str(self.base), *extra)

    def pretend(self, **outcomes: str) -> None:
        """Changes how the points of a.png are in the baseline, as if the code had read them that way."""
        raw = json.loads(self.base.read_text(encoding="utf-8"))
        raw["documentos"]["a.png"]["pontos"] |= outcomes
        points = raw["documentos"]["a.png"]["pontos"]
        raw["aceitos"] = [f"a.png {key}" for key, label in points.items() if label == "errado sem aviso"]
        self._write("base.json", raw)

    def _write(self, name: str, content: Any) -> None:
        (self.folder / name).write_text(json.dumps(content), encoding="utf-8")


@pytest.fixture
def bench(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Bench:
    return Bench(tmp_path, capsys)


def test_same_reading_is_approved(bench: Bench) -> None:
    assert bench.save()[0] == 0
    code, printed = bench.compare()
    assert code == 0
    assert "APROVADO" in printed
    assert "6 certos (+0), 0 em dúvida (+0), 0 não lidos (+0), 0 errados sem aviso (+0)" in printed


@pytest.mark.parametrize(
    ("before", "mark", "change"),
    [
        ("certo", DOUBTFUL, "certo -> em dúvida"),
        ("certo", ["Parei"], "certo -> errado sem aviso"),
        ("em dúvida", ["Parei"], "em dúvida -> errado sem aviso"),
        ("não lido", ["Parei"], "não lido -> errado sem aviso"),
    ],
)
def test_worse_point_fails_even_when_the_total_grows(
    bench: Bench, before: str, mark: list[str], change: str
) -> None:
    bench.draw("a.png", dor=mark)
    bench.save("--aceitar", "a.png dor")
    bench.pretend(dor=before, fuma="não lido", sono="não lido")
    code, printed = bench.compare()
    assert code == 3
    assert "REPROVADO" in printed
    assert f"Piorou (1)\n  a.png dor: {change}" in printed
    assert "Melhorou (2)" in printed


def test_right_point_that_disappeared_fails(bench: Bench) -> None:
    bench.save()
    bench.template(QUESTIONS[:2])
    code, printed = bench.compare()
    assert code == 3
    assert "a.png dor: certo -> ausente" in printed


@pytest.mark.parametrize(
    ("before", "mark", "group"),
    [
        ("em dúvida", ["Sim"], "Melhorou"),
        ("não lido", DOUBTFUL, "Melhorou"),
        ("errado sem aviso", DOUBTFUL, "Melhorou"),
    ],
)
def test_other_changes_are_shown_and_approved(bench: Bench, before: str, mark: list[str], group: str) -> None:
    bench.draw("a.png", dor=mark)
    bench.save()
    bench.pretend(dor=before)
    code, printed = bench.compare()
    assert code == 0
    assert f"{group} (1)\n  a.png dor: {before} ->" in printed


def test_wrong_point_needs_to_be_accepted_to_enter_the_baseline(bench: Bench) -> None:
    bench.draw("a.png", dor=["Parei"])
    code, printed = bench.save()
    assert code == 2
    assert "ninguém aceitou: a.png dor" in printed
    assert not bench.base.exists()

    assert bench.save("--aceitar", "a.png dor")[0] == 0
    assert bench.compare()[0] == 0
    assert bench.save()[0] == 0  # what was accepted stays accepted


def test_baseline_has_no_value(bench: Bench) -> None:
    bench.draw("a.png", dor=["Parei"])
    bench.save("--aceitar", "a.png dor")
    raw = json.loads(bench.base.read_text(encoding="utf-8"))
    assert raw["aceitos"] == ["a.png dor"]
    assert raw["documentos"]["a.png"]["pontos"] == {
        "fuma": "certo",
        "sono": "certo",
        "dor": "errado sem aviso",
    }
    assert not {"Sim", "Parei"} & set(bench.base.read_text(encoding="utf-8").split('"'))


def test_worse_reading_does_not_replace_the_baseline(bench: Bench) -> None:
    bench.draw("a.png", dor=DOUBTFUL)
    bench.save()
    bench.pretend(dor="certo")
    before = bench.base.read_bytes()
    assert bench.compare("--salvar-base", str(bench.base))[0] == 3
    assert bench.base.read_bytes() == before


def test_other_conditions_are_refused_before_reading(bench: Bench) -> None:
    bench.save()
    bench.tools = {"tesseract": "5.3"}
    bench.draw("b.png", dor=["Nunca"])
    code, printed = bench.compare()
    assert code == 2
    assert "tesseract: 5.4 na base, 5.3 aqui" in printed
    assert "b.png: arquivo diferente" in printed
    assert "Lendo" not in printed

    bench.tools = {"tesseract": "5.4"}
    assert bench.compare("--so", "a.png")[0] == 0
    bench.answer(["a.png"])
    assert "o gabarito mudou" in bench.compare()[1]


def test_document_that_does_not_open_is_not_a_worse_reading(bench: Bench) -> None:
    (bench.folder / "documentos" / "b.png").write_bytes(b"not an image")
    code, printed = bench.save()
    assert code == 1
    assert "INCOMPLETO" in printed
    assert not bench.base.exists()


def test_part_of_the_measurement_never_approves(bench: Bench) -> None:
    bench.draw("a.png", dor=["Parei"])
    bench.save("--aceitar", "a.png dor")
    code, printed = bench.compare("--so", "a.png", "--ponto", "dor")
    assert code == 0
    assert "PARCIAL" in printed
    assert "APROVADO" not in printed
    assert "1 documentos, 1 pontos" in printed
    assert "a.png, dor: gabarito Sim, lido Parei: errado sem aviso" in printed

    bench.pretend(dor="certo")
    assert bench.compare("--so", "a.png")[0] == 3
    assert bench.compare("--so", "b.png")[0] == 0
    assert bench.save("--so", "a.png")[0] == 2
    assert "c.png precisa estar" in bench.run("--so", "c.png")[1]
    assert "Não há no template: peso" in bench.run("--ponto", "peso")[1]


def test_summary_is_short_and_has_no_value(bench: Bench) -> None:
    names = [f"{index:02}.png" for index in range(21)]
    bench.answer(names)
    for name in names:
        bench.draw(name, dor=["Parei"])
    _, printed = bench.run()
    assert "Errados sem aviso (21)" in printed
    assert "... e mais 1\n" in printed
    assert "Parei" not in printed


@pytest.mark.parametrize("change", [{"aceitos": ["a.png dor"]}, {"documentos": []}, {"gabarito": None}])
def test_baseline_edited_by_hand_is_checked(bench: Bench, change: dict[str, Any]) -> None:
    bench.save()
    raw = json.loads(bench.base.read_text(encoding="utf-8"))
    bench.base.write_text(json.dumps(raw | change), encoding="utf-8")
    assert bench.compare()[0] == 2


def test_tools_have_versions_and_no_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("TESSERACT_BINARY", "PDFTOPPM_BINARY", "TESSERACT_LANGUAGE"):
        monkeypatch.delenv(name, raising=False)
    outputs = {
        "--version": CommandOutput("tesseract 5.4\n leptonica-1.84\n  libpng 1.6\n", ""),
        "--list-langs": CommandOutput(f'List of available languages in "{tmp_path}" (1):\npor\n', ""),
        "-v": CommandOutput("", "pdftoppm version 24.08\nCopyright\n"),
    }

    def run(_: str, args: Sequence[str]) -> CommandOutput:
        return outputs[args[0]]

    with pytest.raises(ValidationError, match="idioma 'por'"):
        installed_tools(run)
    data = tmp_path / "por.traineddata"
    data.write_bytes(b"fast")
    fast = installed_tools(run)
    data.write_bytes(b"best")
    assert fast["tesseract"] == "tesseract 5.4, leptonica-1.84"
    assert fast["poppler"] == "pdftoppm version 24.08"
    assert fast["idioma"] != installed_tools(run)["idioma"]
    assert str(tmp_path) not in str(fast)
