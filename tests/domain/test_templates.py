from datetime import UTC, datetime
from typing import Any

import pytest

from document_parser.kernel.errors import ConflictError, ValidationError
from document_parser.kernel.records import TemplateFieldValue
from document_parser.templates.classifier import Candidate, classify_document_text
from document_parser.templates.field_extractor import ExtractedValues, extract_template_values
from document_parser.templates.template import (
    MatchingRules,
    TemplateRecord,
    TemplateVersion,
    archive_template,
    create_template,
    parse_template_definition,
    publish_template_version,
    save_draft_version,
)
from document_parser.templates.text_folding import fold_for_matching

T0, T1, T2 = (datetime(2026, 12, 17, hour, tzinfo=UTC) for hour in (10, 11, 12))


def question(**changes: Any) -> dict[str, Any]:
    options = [
        {"value": value, "position": {"page": 1, "box": [left, 0.1, left + 0.05, 0.12]}}
        for value, left in (("Sim", 0.1), ("Não", 0.3))
    ]
    return {"key": "smokes", "label": "Fuma?", "options": options} | changes


def option(value: str = "Sim", page: object = 1, box: object = None) -> dict[str, Any]:
    return {"value": value, "position": {"page": page, "box": box or [0.1, 0.1, 0.2, 0.2]}}


def definition(**changes: Any) -> dict[str, Any]:
    return {
        "matchingRules": {
            "requiredAnchors": ["Ficha Clinica"],
            "optionalAnchors": ["Paciente", "CRM"],
            "minScore": 0.5,
        },
        "fields": [{"key": "patient_name", "label": "Paciente", "type": "TEXT", "required": True}],
        "questions": [question()],
    } | changes


def new_template() -> TemplateRecord:
    return create_template(
        template_id="tpl-1", name="  Ficha clinica  ", document_type="clinical-record", now=T0
    )


def with_draft(**changes: Any) -> TemplateRecord:
    return save_draft_version(new_template(), definition(**changes), T1)


class TestTemplate:
    def test_starts_active_without_versions_and_with_a_trimmed_name(self) -> None:
        template = new_template()
        assert template.name == "Ficha clinica"
        assert template.document_type == "clinical-record"
        assert (template.status, template.versions, template.revision) == ("ACTIVE", [], 0)

    @pytest.mark.parametrize("name", ["", "   ", "x" * 121, None, 10])
    def test_rejects_invalid_names(self, name: object) -> None:
        with pytest.raises(ValidationError):
            create_template(template_id="tpl", name=name, now=T0)

    def test_second_draft_replaces_the_first(self) -> None:
        before = with_draft()
        template = save_draft_version(before, definition(questions=[]), T2)
        [version] = template.versions
        assert (version.version, version.status, version.questions) == (1, "DRAFT", [])
        assert (version.created_at, version.updated_at) == (T1, T2)
        assert len(before.versions[0].questions) == 1

    def test_publishing_deprecates_the_previous_version(self) -> None:
        template = publish_template_version(with_draft(), 1, T1)
        assert template.published is not None
        assert template.published.published_at == T1

        template = save_draft_version(template, definition(questions=[]), T1)
        assert [(v.version, v.status) for v in template.versions] == [(1, "PUBLISHED"), (2, "DRAFT")]
        template = publish_template_version(template, 2, T2)
        assert [(v.version, v.status) for v in template.versions] == [(1, "DEPRECATED"), (2, "PUBLISHED")]
        assert template.versions[0].deprecated_at == T2

    def test_only_an_existing_draft_can_be_published(self) -> None:
        with pytest.raises(ConflictError) as unknown:
            publish_template_version(new_template(), 7, T1)
        assert unknown.value.metadata == {"templateId": "tpl-1", "version": 7}
        with pytest.raises(ConflictError) as published:
            publish_template_version(publish_template_version(with_draft(), 1, T1), 1, T2)
        assert published.value.metadata is not None
        assert published.value.metadata["currentStatus"] == "PUBLISHED"

    def test_published_version_needs_an_anchor_and_something_to_extract(self) -> None:
        rules = {"requiredAnchors": [], "optionalAnchors": ["x"], "minScore": 0}
        with pytest.raises(ValidationError, match="required anchor"):
            publish_template_version(with_draft(matchingRules=rules), 1, T2)
        with pytest.raises(ValidationError, match="field or question"):
            publish_template_version(with_draft(fields=[], questions=[]), 1, T2)

    def test_archived_template_accepts_no_draft_and_has_no_published_version(self) -> None:
        archived = archive_template(publish_template_version(with_draft(), 1, T1), T2)
        assert (archived.status, archived.archived_at, archived.published) == ("ARCHIVED", T2, None)
        assert archive_template(archived, T2) is archived
        with pytest.raises(ConflictError):
            save_draft_version(archived, definition(), T2)


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        (
            {
                "fields": [{"key": "a", "label": "A", "type": "TEXT"}],
                "questions": [question(key="a")],
            },
            "questions[0].key",
        ),
        ({"fields": [{"key": "Patient Name", "label": "A", "type": "TEXT"}]}, "fields[0].key"),
        ({"fields": [{"key": "a\n", "label": "A", "type": "TEXT"}]}, "fields[0].key"),
        ({"fields": [{"key": "a", "label": " ", "type": "TEXT"}]}, "fields[0].label"),
        ({"fields": [{"key": "a", "label": "A", "type": "BOOLEAN"}]}, "fields[0].type"),
        ({"fields": ["a"]}, "fields[0].type"),
        ({"questions": [None]}, "questions[0].key"),
        ({"checkboxes": [{"key": "a", "label": "A"}]}, "checkboxes"),
        ({"matchingRules": {"minScore": 1.5}}, "matchingRules.minScore"),
        ({"matchingRules": {"minScore": True}}, "matchingRules.minScore"),
        ({"matchingRules": {"requiredAnchors": [" "]}}, "matchingRules.requiredAnchors[0]"),
        ({"matchingRules": {"optionalAnchors": None}}, "matchingRules.optionalAnchors"),
    ],
)
def test_invalid_definitions_name_the_field(changes: dict[str, Any], field: str) -> None:
    with pytest.raises(ValidationError) as error:
        parse_template_definition(definition(**changes))
    assert error.value.metadata == {"field": field}


def test_definition_limits() -> None:
    with pytest.raises(ValidationError, match="definition is required"):
        parse_template_definition(None)
    questions = [question(key=f"q{index}") for index in range(101)]
    with pytest.raises(ValidationError, match="at most 100 items in total"):
        parse_template_definition(definition(questions=questions))


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"multiple": "sim"}, "multiple"),
        ({"options": [option()]}, "options"),
        ({"options": [option(), option()]}, "options[1].value"),
        ({"options": [option(), option(" ")]}, "options[1].value"),
        ({"options": [option(page=0), option("b")]}, "options[0].position.page"),
        ({"options": [option(page=11), option("b")]}, "options[0].position.page"),
        ({"options": [option(), {"value": "b"}]}, "options[1].position.page"),
        ({"options": [option(box=[0.1, 0.1, 0.2]), option("b")]}, "options[0].position.box"),
        ({"options": [option(box=[0.1, 0.1, 0.2, "1"]), option("b")]}, "options[0].position.box"),
        ({"options": [option(box=[0.2, 0.1, 0.1, 0.2]), option("b")]}, "options[0].position.box"),
        ({"options": [option(box=[100, 100, 200, 200]), option("b")]}, "options[0].position.box"),
        ({"options": [option(box=[0, 0, float("nan"), 1]), option("b")]}, "options[0].position.box"),
        ({"options": [option(box=[0.1, 0.1, 0.101, 0.2]), option("b")]}, "options[0].position.box"),
        ({"read": []}, "read"),
        ({"read": [{"engine": "magic"}]}, "read[0].engine"),
        ({"read": [{"engine": "ink", "params": {"limite": 1}}]}, "read[0].params.limite"),
        ({"read": [{"engine": "ink", "params": {"threshold": 6}}]}, "read[0].params.threshold"),
        ({"read": [{"engine": "ink", "params": {"threshold": None}}]}, "read[0].params.threshold"),
        ({"read": [{"engine": "ink", "params": {"around": 0.6}}]}, "read[0].params.around"),
        ({"read": [{"engine": "ink", "params": {"around": -0.1}}]}, "read[0].params.around"),
    ],
)
def test_invalid_questions_name_the_question_and_the_field(changes: dict[str, Any], field: str) -> None:
    with pytest.raises(ValidationError, match="Question 'smokes'") as error:
        parse_template_definition(definition(questions=[question(**changes)]))
    assert error.value.metadata == {"field": f"questions[0].{field}", "key": "smokes"}


def positioned(**changes: Any) -> dict[str, Any]:
    position = {"page": 1, "box": [0.1, 0.1, 0.5, 0.12]}
    return {"key": "name", "label": "Nome", "type": "TEXT", "position": position} | changes


def tesseract(**params: Any) -> list[dict[str, Any]]:
    return [{"engine": "tesseract", "params": params}]


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"position": {"page": 11, "box": [0.1, 0.1, 0.5, 0.12]}}, "position.page"),
        ({"position": {"page": 1, "box": [0.5, 0.1, 0.1, 0.12]}}, "position.box"),
        ({"position": "topo"}, "position.page"),
        ({"position": None, "read": tesseract()}, "read"),  # there is no place to read
        ({"read": []}, "read"),
        ({"read": [*tesseract(), *tesseract()]}, "read"),
        ({"read": [{"engine": "ink"}]}, "read[0].engine"),
        ({"read": [{"engine": "magic"}]}, "read[0].engine"),
        ({"read": [{"engine": "tesseract", "params": "--psm 7"}]}, "read[0].params"),
        ({"read": tesseract(psm=7)}, "read[0].params.psm"),
        ({"read": tesseract(threshold=0.1)}, "read[0].params.threshold"),
        ({"read": tesseract(language="por+osd")}, "read[0].params.language"),
        ({"read": tesseract(language="../por")}, "read[0].params.language"),
        ({"read": tesseract(language=["por"])}, "read[0].params.language"),
        ({"read": tesseract(singleLine="sim")}, "read[0].params.singleLine"),
        ({"read": tesseract(allowedCharacters="")}, "read[0].params.allowedCharacters"),
        ({"read": tesseract(allowedCharacters=123)}, "read[0].params.allowedCharacters"),
        ({"read": tesseract(allowedCharacters="0 9")}, "read[0].params.allowedCharacters"),
        (
            {"read": tesseract(allowedCharacters="09\ntessedit_create_pdf 1")},
            "read[0].params.allowedCharacters",
        ),
        ({"read": tesseract(allowedCharacters="a\x00b")}, "read[0].params.allowedCharacters"),
        ({"read": tesseract(allowedCharacters="\ud800")}, "read[0].params.allowedCharacters"),
        ({"read": tesseract(allowedCharacters="a" * 201)}, "read[0].params.allowedCharacters"),
    ],
)
def test_invalid_positioned_fields_name_the_field(changes: dict[str, Any], field: str) -> None:
    with pytest.raises(ValidationError, match="Field 'name'") as error:
        parse_template_definition(definition(fields=[positioned(**changes)]))
    assert error.value.metadata == {"field": f"fields[0].{field}", "key": "name"}


@pytest.mark.parametrize(
    ("default", "field"),
    [
        ("tesseract", "defaultRead"),
        ([*tesseract(), {"engine": "ink"}], "defaultRead"),
        ([{"engine": "magic"}], "defaultRead[0].engine"),
        (tesseract(psm=7), "defaultRead[0].params.psm"),
        ([{"engine": "ink", "params": {"language": "por"}}], "defaultRead[0].params.language"),
    ],
)
def test_invalid_default_engine(default: object, field: str) -> None:
    with pytest.raises(ValidationError) as error:
        parse_template_definition(definition(defaultRead=default))
    assert error.value.metadata == {"field": field}


def test_engine_of_each_point() -> None:
    """The one of the point, the default that can read it, or the usual one of its kind."""
    own_ink = {"engine": "ink", "params": {"threshold": 0.1, "around": 0}}
    fields = [positioned(), positioned(key="age", read=tesseract(allowedCharacters="0123", singleLine=True))]
    questions = [question(), question(key="drinks", read=[own_ink])]

    def engines(**changes: Any) -> list[dict[str, Any]]:
        parsed = parse_template_definition(definition(fields=fields, questions=questions, **changes))
        return [parsed.engine_for(point).to_document() for point in parsed.points]

    usual_text = {"engine": "tesseract", "params": {"language": "por", "singleLine": False}}
    usual_ink = {"engine": "ink", "params": {"threshold": 0.12, "around": 0.25}}
    digits = {"language": "por", "singleLine": True, "allowedCharacters": "0123"}
    own_text = {"engine": "tesseract", "params": digits}
    assert engines() == [usual_text, own_text, usual_ink, own_ink]
    english = {"engine": "tesseract", "params": {"language": "eng", "singleLine": False}}
    assert engines(defaultRead=tesseract(language="eng")) == [english, own_text, usual_ink, own_ink]
    strict = {"engine": "ink", "params": {"threshold": 0.2, "around": 0.25}}
    assert engines(defaultRead=[{"engine": "ink", "params": {"threshold": 0.2}}]) == [
        usual_text,
        own_text,
        strict,
        own_ink,
    ]


def test_engines_survive_the_database() -> None:
    raw = definition(
        fields=[positioned(read=tesseract(allowedCharacters="áé"))],
        questions=[question(read=[{"engine": "ink"}])],
        defaultRead=tesseract(language="eng"),
    )
    draft = save_draft_version(new_template(), raw, T1)
    assert TemplateRecord.model_validate(draft.to_document()) == draft


def test_page_with_fields_needs_anchors() -> None:
    anchors = [
        {"text": f"Rótulo {name}", "page": 1, "at": [0.1, index / 10]} for index, name in enumerate("abcde")
    ]
    stages = [{"stage": "align", "engine": "anchor-alignment", "params": {"anchors": anchors}}]
    field = positioned(position={"page": 2, "box": [0.1, 0.1, 0.5, 0.12]})
    with pytest.raises(ValidationError, match="Page 2 has 0 anchors"):
        parse_template_definition(definition(fields=[field], stages=stages))


@pytest.mark.parametrize("stages", [None, [], "align"])
def test_version_stored_before_the_list_of_stages_is_still_read(stages: object) -> None:
    """Published versions do not change: these documents are in MongoDB as they are here."""
    align = {
        "stage": "align",
        "engine": "anchor-alignment",
        "params": {"minAnchors": 5, "anchors": [{"text": "FICHA", "page": 1, "at": [0.5, 0.05]}]},
    }
    stored = with_draft().versions[0].to_document() | {"stages": [align] if stages == "align" else stages}
    if stages is None:
        del stored["stages"]
    version = TemplateVersion.model_validate(stored)
    preparation = version.preparation
    assert (preparation.dpi, preparation.cleans) == (150, False)
    assert (version.alignment is not None) == (stages == "align")
    assert version.to_document() == stored | {"stages": stored.get("stages", [])}


def test_question_defaults() -> None:
    [parsed] = parse_template_definition(definition()).questions
    assert (parsed.required, parsed.multiple, parsed.read) == (False, False, None)


def candidate(
    template_id: str, required: list[str], optional: list[str] | None = None, min_score: float = 0
) -> Candidate:
    rules = MatchingRules(required_anchors=required, optional_anchors=optional or [], min_score=min_score)
    return Candidate(template_id, template_id.upper(), 3, rules)


class TestClassifier:
    TEXT = "FICHA CLÍNICA\nPaciente: João\nCRM: 1234\nfebre: [marcado]"

    def test_folding(self) -> None:
        assert fold_for_matching("  FICHA   Clínica\n\tAção ") == "ficha clinica acao"

    def test_unknown_without_published_templates(self) -> None:
        result = classify_document_text(self.TEXT, [])
        assert (result.status, result.reason) == ("UNKNOWN", "NO_PUBLISHED_TEMPLATES")

    def test_matches_ignoring_case_and_accents(self) -> None:
        result = classify_document_text(self.TEXT, [candidate("clinic", ["ficha clinica"])])
        assert result.status == "MATCHED"
        assert result.match is not None
        assert (result.match.score, result.match.matched_anchors) == (1, ["ficha clinica"])

    def test_missing_required_anchor_disqualifies(self) -> None:
        result = classify_document_text(self.TEXT, [candidate("rx", ["laudo radiologico"])])
        assert (result.status, result.reason) == ("UNKNOWN", "NO_TEMPLATE_MATCHED")
        assert result.evaluations[0].missing_required_anchors == ["laudo radiologico"]

    def test_score_counts_optional_anchors(self) -> None:
        optional = ["paciente", "crm", "convenio", "leito"]
        passing = classify_document_text(self.TEXT, [candidate("a", ["ficha clinica"], optional, 0.5)])
        assert passing.match is not None
        assert passing.match.score == 0.5
        failing = classify_document_text(self.TEXT, [candidate("a", ["ficha clinica"], optional[1:], 0.5)])
        assert failing.status == "UNKNOWN"

    def test_best_score_wins(self) -> None:
        result = classify_document_text(
            self.TEXT,
            [
                candidate("generic", ["paciente"], ["convenio", "crm"]),
                candidate("clinic", ["ficha clinica"], ["paciente", "crm"]),
            ],
        )
        assert [item.candidate.template_id for item in result.evaluations] == ["clinic", "generic"]
        assert result.status == "MATCHED"

    def test_tie_is_ambiguous(self) -> None:
        result = classify_document_text(self.TEXT, [candidate("a", ["paciente"]), candidate("b", ["crm"])])
        assert (result.status, result.reason, result.match) == ("AMBIGUOUS", "TIED_TEMPLATES", None)

    def test_anchors_match_whole_words(self) -> None:
        assert classify_document_text("Rx de torax", [candidate("a", ["rx de tora"])]).status == "UNKNOWN"


class TestFieldExtractor:
    DEFINITION = parse_template_definition(
        {
            "fields": [
                {
                    "key": "patient_name",
                    "label": "Paciente",
                    "aliases": ["Nome do paciente"],
                    "type": "TEXT",
                    "required": True,
                },
                {"key": "birth_date", "label": "Data de nascimento", "type": "DATE", "required": True},
                {"key": "weight", "label": "Peso", "type": "NUMBER"},
                {"key": "doctor", "label": "Médico", "type": "TEXT"},
                {"key": "notes", "label": "Observações", "type": "TEXT"},
            ],
        }
    )
    TEXT = "\n".join(
        [
            "FICHA CLÍNICA",
            "Nome do paciente: José da Silva   Data de nascimento: 04/01/2000",
            "PESO: 72,5 kg?",
            "medico: [manuscrito] Dra. Ana",
            "Observações: [ilegivel]",
        ]
    )

    def extract(self, text: str) -> ExtractedValues:
        return extract_template_values(text, self.DEFINITION)

    def field(self, key: str, text: str = TEXT) -> TemplateFieldValue:
        return next(item for item in self.extract(text).fields if item.key == key)

    def test_text_keeps_accents_and_stops_at_the_next_label(self) -> None:
        field = self.field("patient_name")
        assert (field.status, field.value, field.handwritten) == ("FOUND", "José da Silva", False)

    @pytest.mark.parametrize("value", ["Rua A - bloco 2: fundos", "10-20", "2026-01-04"])
    def test_only_label_of_the_template_reads_the_whole_line(self, value: str) -> None:
        single = parse_template_definition(
            {
                "matchingRules": {"requiredAnchors": ["Ficha"]},
                "fields": [{"key": "address", "label": "Endereço", "aliases": ["End."], "type": "TEXT"}],
            }
        )
        [field] = extract_template_values(f"Endereço: {value}\nOutra linha", single).fields
        assert (field.status, field.value) == ("FOUND", value)

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [("04/01/2000", "2000-01-04"), ("2000-01-04", "2000-01-04"), ("4.1.26", "2026-01-04")],
    )
    def test_dates_become_iso(self, raw: str, expected: str) -> None:
        field = self.field("birth_date", f"Data de nascimento: {raw}")
        assert (field.status, field.value, field.raw_value) == ("FOUND", expected, raw)

    @pytest.mark.parametrize(
        ("raw", "expected"), [("1.072,50", 1072.5), ("72.5", 72.5), ("-10", -10), ("1 072", 1072)]
    )
    def test_numbers(self, raw: str, expected: float) -> None:
        assert self.field("weight", f"Peso: {raw}").value == expected

    def test_invalid_values_keep_the_raw_text(self) -> None:
        field = self.field("weight")
        assert (field.status, field.value, field.raw_value) == ("INVALID", None, "72,5 kg?")

    def test_handwritten_and_illegible_markers(self) -> None:
        doctor = self.field("doctor")
        assert (doctor.status, doctor.value, doctor.handwritten) == ("FOUND", "Dra. Ana", True)
        notes = self.field("notes")
        assert (notes.status, notes.value) == ("ILLEGIBLE", None)

    def test_lists_required_items_that_could_not_be_read(self) -> None:
        result = self.extract("Paciente: Maria\nData de nascimento: 31/02/2000")
        assert result.missing_required == ["birth_date"]
        nothing = self.extract("texto sem rotulos")
        assert {field.status for field in nothing.fields} == {"MISSING"}
        assert nothing.missing_required == ["patient_name", "birth_date"]

    def test_label_inside_another_word_does_not_count(self) -> None:
        assert self.field("weight", "Superpeso: 10").status == "MISSING"
