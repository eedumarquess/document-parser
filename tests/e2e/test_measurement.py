"""The command that measures the reading: a template, a folder of documents and an answer key."""

import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from document_parser.measurement.__main__ import main
from document_parser.worker.bootstrap import WorkerOptions

from .test_questions import FixedOcr, draw_page, png, question

TEXT = "Paciente: Ana Souza\nNascimento: 03/04/2002\nPeso: 62,5"
FIELDS = [
    {"key": "nome", "label": "Paciente", "type": "TEXT"},
    {"key": "nascimento", "label": "Nascimento", "type": "DATE"},
    {"key": "peso", "label": "Peso", "type": "NUMBER"},
]

type Rows = dict[str, list[str]]
type Measure = Callable[..., tuple[int, str]]


@pytest.fixture
def measure(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Measure:
    """Writes the files, runs the command and returns its exit code and what it printed."""

    def run(
        pages: dict[str, bytes],
        answers: Any,
        *,
        questions: Sequence[dict[str, Any]] = (),
        fields: Sequence[dict[str, Any]] = (),
        names: dict[str, str] | None = None,
        ocr: Any = None,
    ) -> tuple[int, str]:
        folder = tmp_path / "documentos"
        folder.mkdir()
        for name, content in pages.items():
            (folder / name).write_bytes(content)
        template, key = tmp_path / "template.json", tmp_path / "gabarito.json"
        template.write_text(json.dumps({"fields": fields, "questions": questions}), encoding="utf-8")
        key.write_text(json.dumps(answers), encoding="utf-8")
        args = [str(template), str(folder), str(key)]
        if names is not None:
            (tmp_path / "nomes.json").write_text(json.dumps(names), encoding="utf-8")
            args += ["--nomes", str(tmp_path / "nomes.json")]
        code = main(args, WorkerOptions(ocr=ocr or FixedOcr()))
        printed = capsys.readouterr()
        return code, printed.out + printed.err

    return run


def counts(report: str, section: str) -> Rows:
    """Rows of one table of the report: name -> right, doubtful, unread and wrong without warning."""
    lines = report.split(f"\n{section}", 1)[1].splitlines()[1:]
    rows: Rows = {}
    for line in lines:
        if not line.strip():
            break
        name, *columns = line.split()
        rows[name] = columns[:4]
    return rows


def total(report: str) -> list[str]:
    return next(line.split()[1:5] for line in report.splitlines() if line.startswith("Total"))


def test_each_kind_of_answer_is_counted_apart(measure: Measure) -> None:
    code, report = measure(
        {
            "a.png": png(draw_page({"fuma": ["Sim"], "sono": ["Nunca", "Sim"], "dor": ["Parei"]})),
            "b.png": png(draw_page({"fuma": ["Sim"]})),
        },
        [
            {"arquivo": "a.png", "fuma": "Sim", "sono": "Sim", "dor": "Sim"},
            {"arquivo": "b.png", "fuma": "Sim", "sono": "", "dor": "Nunca"},
        ],
        questions=[question("fuma"), question("sono"), question("dor")],
    )

    assert code == 0
    assert total(report) == ["3", "1", "0", "2"]
    assert counts(report, "Por ponto") == {
        "fuma": ["2", "0", "0", "0"],
        "sono": ["1", "1", "0", "0"],
        "dor": ["0", "0", "0", "2"],
    }
    assert counts(report, "Por motor")["ink"] == ["3", "1", "0", "2"]
    assert counts(report, "Por documento") == {"a.png": ["1", "1", "0", "1"], "b.png": ["2", "0", "0", "1"]}
    assert "a.png, dor: gabarito Sim, lido Parei" in report
    assert "b.png, dor: gabarito Nunca, lido em branco" in report


def test_fields_are_compared_by_the_value_and_not_by_the_writing(measure: Measure) -> None:
    _, report = measure(
        {"a.png": png(draw_page({})), "b.png": png(draw_page({}))},
        [
            {"arquivo": "a.png", "nome": "Ana  Souza", "nascimento": "3/4/2002", "peso": 62.5},
            {"arquivo": "b.png", "nome": "Ana Sousa", "nascimento": "2002-04-03", "peso": "62,50"},
        ],
        fields=FIELDS,
        ocr=FixedOcr(TEXT),
    )
    assert counts(report, "Por ponto") == {
        "nome": ["1", "0", "0", "1"],
        "nascimento": ["2", "0", "0", "0"],
        "peso": ["2", "0", "0", "0"],
    }
    assert counts(report, "Por motor") == {"tesseract": ["5", "0", "0", "1"]}
    assert "b.png, nome: gabarito Ana Sousa, lido Ana Souza" in report


def test_answer_key_with_sections_and_other_names(measure: Measure) -> None:
    """Same shape as the key of the fictional clinical forms."""
    _, report = measure(
        {"a.png": png(draw_page({"fuma": ["Sim"], "dor": ["Nunca", "Sim"]}))},
        [
            {
                "arquivo": "a.png",
                "qualidade": "leve",
                "impresso": {"funcionario": "Ana Souza"},
                "caixas_marcadas": {"fuma": "SIM", "dores": ["Sim", "Nunca"], "outra": "Não"},
                "manuscrito": {"funcionario": "outro"},
                "rasuras": [],
            }
        ],
        questions=[question("fuma"), question("dor", multiple=True)],
        fields=FIELDS[:1],
        names={"dor": "dores", "nome": "impresso.funcionario"},
        ocr=FixedOcr(TEXT),
    )
    assert total(report) == ["3", "0", "0", "0"]


def test_what_cannot_be_compared_is_pointed_out_and_the_rest_goes_on(measure: Measure) -> None:
    code, report = measure(
        {
            "a.png": png(draw_page({"fuma": ["Sim"]})),
            "quebrado.png": b"not an image",
            "sem.png": png(draw_page({})),
        },
        [
            {"arquivo": "a.png", "fuma": "Talvez"},
            {"arquivo": "quebrado.png", "fuma": "Sim", "sono": "Sim"},
            {"arquivo": "sumiu.pdf", "fuma": "Sim"},
        ],
        questions=[question("fuma"), question("sono")],
    )
    assert code == 1  # a broken document says nothing about the reading, so it is not in the numbers
    assert total(report) == ["0", "0", "0", "1"]
    assert counts(report, "Por documento") == {"a.png": ["0", "0", "0", "1"]}
    for problem in (
        "sem.png: sem gabarito, não foi lido",
        "sumiu.pdf: está no gabarito, mas não na pasta",
        "quebrado.png: Image is not a valid PNG or JPEG",
        "a.png, fuma: Talvez não é opção da pergunta no template",
        "sono: sem gabarito em 1 de 1 documentos",
    ):
        assert problem in report


def test_document_the_system_would_fail_counts_as_unread(measure: Measure) -> None:
    code, report = measure(
        {"a.png": png(draw_page({}))},
        [{"arquivo": "a.png", "nome": "Ana Souza", "nascimento": "03/04/2002", "peso": "62"}],
        fields=FIELDS,
        ocr=FixedOcr("Paciente\nAna Souza"),
    )
    assert code == 0
    assert counts(report, "Por motor") == {"tesseract": ["0", "0", "3", "0"]}
    assert "a.png: No point of the template could be read" in report


@pytest.mark.parametrize(
    ("answers", "names", "message"),
    [
        ({"a.png": {}}, None, "O gabarito deve ser uma lista"),
        ([{"fuma": "Sim"}], None, "O item 1 do gabarito não tem 'arquivo'"),
        ([{"arquivo": "a.png"}, {"arquivo": "a.png"}], None, "'a.png' aparece mais de uma vez"),
        ([{"arquivo": "a.png", "x": {"fuma": "Sim"}, "y": {"fuma": "Sim"}}], None, "x.fuma, y.fuma"),
        ([{"arquivo": "a.png"}], {"fumo": "fuma"}, "Não há no template: fumo"),
    ],
)
def test_invalid_input_is_explained(measure: Measure, answers: Any, names: Any, message: str) -> None:
    code, report = measure({"a.png": png(draw_page({}))}, answers, questions=[question("fuma")], names=names)
    assert code == 2
    assert message in report


def test_invalid_template_is_explained(measure: Measure) -> None:
    code, report = measure({}, [], questions=[question("fuma", options=[])])
    assert code == 2
    assert "Question 'fuma'" in report
