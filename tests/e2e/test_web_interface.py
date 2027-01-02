"""The web interface is served by the API, closed to the outside, and knows every code of the contract."""

import ast
import json
import re
from pathlib import Path
from typing import Any, get_args

import pytest

from document_parser.api.http import web_interface
from document_parser.kernel.constants import ExtractionWarning, JobStatus, PointReason
from document_parser.templates import engine_calls, stages, template
from document_parser.templates.classifier import Classification
from document_parser.templates.points import REQUIRED_BLANK

from .server import Server

SOURCE = Path(web_interface.__file__).parents[2]
WEB = Path(web_interface.__file__).parent / "web"
FILES = sorted(path.name for path in WEB.iterdir())
MEDIA_TYPES = {".css": "text/css", ".html": "text/html", ".js": "text/javascript", ".svg": "image/svg+xml"}
# Steps inside the submission: no answer of the API has them.
INTERNAL_STATUSES = {"RECEIVED", "VALIDATED", "STORED", "DEDUPLICATED", "REPROCESSED"}
EXAMPLE = Path(__file__).parents[2] / "examples" / "ficha-clinica.json"


def table(name: str) -> set[str]:
    """Keys of one of the translation tables."""
    messages = (WEB / "messages.js").read_text(encoding="utf-8")
    found = re.search(rf"^export const {name} = {{(.*?)^}};", messages, re.DOTALL | re.MULTILINE)
    assert found is not None, name
    return {quoted or bare for quoted, bare in re.findall(r'^  (?:"(.+?)"|(\w+)):', found[1], re.MULTILINE)}


async def test_the_page_is_at_the_root(server: Server) -> None:
    response = await server.http.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert '<html lang="pt-BR">' in response.text
    assert response.headers["x-trace-id"]


@pytest.mark.parametrize("name", FILES)
async def test_every_file_is_served_with_its_type(server: Server, name: str) -> None:
    response = await server.http.get(f"/static/{name}")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(MEDIA_TYPES[Path(name).suffix])
    assert response.content == (WEB / name).read_bytes()


@pytest.mark.parametrize("path", ["/", "/static/app.js"])
async def test_the_browser_only_talks_to_the_api_and_checks_for_updates(server: Server, path: str) -> None:
    response = await server.http.get(path)
    policy = response.headers["content-security-policy"]
    assert policy.startswith("default-src 'none'; script-src 'self'; style-src 'self';")
    assert "http" not in policy and "unsafe" not in policy
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-cache"
    again = await server.http.get(path, headers={"if-none-match": response.headers["etag"]})
    assert again.status_code == 304


async def test_the_other_routes_answer_as_before(server: Server) -> None:
    for path in ("/docs", "/docs-json", "/health", "/v1/templates"):
        assert (await server.http.get(path)).status_code == 200, path
    for path in ("/nothing", "/static/nothing.js", "/static/../app.py", "/v1/nothing"):
        missing = await server.http.get(path)
        assert (missing.status_code, missing.json()["errorCode"]) == (404, "NOT_FOUND"), path
    wrong_method = await server.http.get("/v1/parsing/dead-letters/dlq-1/replay")
    assert wrong_method.status_code == 405
    assert "/" not in (await server.http.get("/docs-json")).json()["paths"]


@pytest.mark.parametrize("name", FILES)
def test_nothing_comes_from_outside_and_text_never_becomes_html(name: str) -> None:
    content = (WEB / name).read_text(encoding="utf-8").replace("http://www.w3.org/2000/svg", "")
    assert re.findall(r"https?://|url\(|@import", content) == []
    assert re.findall(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|localStorage", content) == []


def test_every_code_of_the_contract_has_a_translation() -> None:
    assert table("REASONS") == set(PointReason)
    assert table("WARNINGS") == {*ExtractionWarning, REQUIRED_BLANK}
    assert table("JOB_STATUS") == set(JobStatus) - INTERNAL_STATUSES
    assert table("VERSION_STATUS") == set(get_args(template.TemplateVersionStatus.__value__))
    reasons = set(get_args(get_args(Classification.__annotations__["reason"])[0]))
    assert table("MATCH_REASONS") == table("TEST_REASONS") == reasons


@pytest.mark.parametrize("name", ["ERRORS", "FAILURES"])
def test_every_translated_error_still_exists_in_the_code(name: str) -> None:
    source = "\n".join(path.read_text(encoding="utf-8") for path in SOURCE.rglob("*.py"))
    errors = table(name)
    assert errors
    assert [message for message in sorted(errors) if f'"{message}"' not in source] == []


def definition_problems() -> set[str]:
    """What the domain says about a broken definition, without the place, with 1 for each value."""
    problems: set[str] = set()
    for module in (template, stages, engine_calls):
        for call in ast.walk(ast.parse(Path(module.__file__).read_text(encoding="utf-8"))):
            if not (isinstance(call, ast.Call) and ast.unparse(call.func) == "ValidationError"):
                continue
            message = call.args[0]
            if isinstance(message, ast.JoinedStr):  # the constant ones are in ERRORS
                parts = [part.value if isinstance(part, ast.Constant) else "1" for part in message.values]
                problem = re.sub(r"^(Anchor|Stage) '1': ", "", "".join(map(str, parts)))
                problems.add(re.sub(r"^(1[.\w]*|matchingRules\.\w+|stages) (?=must|is |needs)", "", problem))
    return problems - {"Field '1': 1", "Question '1': 1"}  # these wrap the others


def test_every_problem_of_a_definition_has_a_translation() -> None:
    problems, rules = definition_problems(), table("TEMPLATE_RULES")
    assert len(problems) > 20
    # "must be 1" accepts almost anything: a new message should have its own sentence.
    specific = rules - {"^must be (.+)$"}
    assert [rule for rule in sorted(rules) if not any(re.search(rule, problem) for problem in problems)] == []
    assert {problem for problem in problems if not any(re.search(rule, problem) for rule in specific)} == {
        "must be 1"  # engines, languages and sizes
    }


FIELDS_ONLY = {
    "name": "Ficha de atendimento",
    "draft": {"fields": [{"key": "paciente", "label": "Paciente", "type": "TEXT", "required": True}]},
}


@pytest.mark.parametrize("body", [json.loads(EXAMPLE.read_text(encoding="utf-8")), FIELDS_ONLY])
async def test_a_draft_goes_back_as_it_came(server: Server, body: dict[str, Any]) -> None:
    """The editor shows what the API returned, without what belongs to the version, and sends it back."""
    created = await server.http.post("/v1/templates", json=body)
    assert created.status_code == 201
    record = created.json()
    written_by_the_system = {"version", "status", "createdAt", "updatedAt"}
    draft = {key: value for key, value in record["versions"][0].items() if key not in written_by_the_system}
    assert set(draft) == {"matchingRules", "stages", "defaultRead", "fields", "questions"}
    if not draft["defaultRead"]:  # the only part that the API returns and does not take back
        del draft["defaultRead"]
    saved = await server.http.put(f"/v1/templates/{record['templateId']}/draft", json=draft)
    assert saved.status_code == 200
    version = saved.json()["versions"][0]
    assert {key: version[key] for key in draft} == draft
