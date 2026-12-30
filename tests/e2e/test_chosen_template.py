"""Documents sent with a template: which version reads them, and what is rejected."""

import asyncio

import pytest

from document_parser.processing.models import DeadLetterRecord
from document_parser.worker.bootstrap import WorkerOptions

from ..support import (
    NOW,
)
from .server import (
    DRAFT,
    JOB_FIELDS,
    FailsOnce,
    RecordingLlm,
    Server,
    StartServer,
    TextRenderer,
)


class TestChosenTemplate:
    """The text never has the anchors of the template, so only the choice explains the fields."""

    TEXT = "Paciente: Ana Souza\nResponsavel: Bia Lima"

    @staticmethod
    async def publish(server: Server, label: str = "Paciente") -> str:
        """The label tells the versions apart: each one reads a different person."""
        draft = {**DRAFT, "fields": [{**DRAFT["fields"][0], "label": label}]}
        created = await server.http.post("/v1/templates", json={"name": "Ficha clinica", "draft": draft})
        template_id: str = created.json()["templateId"]
        await server.http.post(f"/v1/templates/{template_id}/versions/1/publish")
        return template_id

    @staticmethod
    async def publish_version_2(server: Server, template_id: str) -> None:
        path = f"/v1/templates/{template_id}"
        fields = [{**DRAFT["fields"][0], "label": "Responsavel"}]
        await server.http.put(f"{path}/draft", json={**DRAFT, "fields": fields})
        published = await server.http.post(f"{path}/versions/2/publish")
        assert published.status_code == 200

    @staticmethod
    async def value_read(server: Server, job_id: str) -> tuple[int, str]:
        match = (await server.result(job_id))["templateMatch"]
        return match["templateVersion"], match["points"][0]["value"]

    async def test_job_and_result_show_the_template_that_read_the_fields(self, start: StartServer) -> None:
        # In required mode, classifying this text would fail the job.
        options = WorkerOptions(renderer=TextRenderer(), template_mode="required")
        server: Server = await start(worker=options)
        template_id = await self.publish(server)
        response = await server.submit_with(template_id, self.TEXT)
        job = response.json()
        assert response.status_code == 202
        assert job["template"] == {"templateId": template_id, "templateVersion": 1}

        await server.wait_for(job["jobId"], "COMPLETED")
        status = (await server.http.get(f"/v1/parsing/jobs/{job['jobId']}")).json()
        assert status["template"] == job["template"]
        match = (await server.result(job["jobId"]))["templateMatch"]
        assert match.pop("points")[0]["value"] == "Ana Souza"
        assert match == {
            "status": "SELECTED",
            "templateId": template_id,
            "templateName": "Ficha clinica",
            "templateVersion": 1,
            "summary": {"total": 1, "certain": 1, "doubtful": 0, "unread": 0},
            "missingRequired": [],
            "classifiedAt": "2026-03-25T12:00:00.000Z",
        }

    async def test_missing_required_field_makes_the_result_partial(self, server: Server) -> None:
        created = await server.http.post("/v1/templates", json={"name": "Ficha", "draft": DRAFT})
        template_id = created.json()["templateId"]
        await server.http.post(f"/v1/templates/{template_id}/versions/1/publish")
        job = (await server.submit_with(template_id, "Nascimento: 04/01/2000")).json()
        await server.wait_for(job["jobId"], "PARTIAL")
        result = await server.result(job["jobId"])
        assert result["warnings"] == ["TEMPLATE_REQUIRED_FIELD_MISSING"]
        assert result["templateMatch"]["missingRequired"] == ["patient_name"]

    async def test_unusable_templates_are_rejected_before_anything_is_stored(self, server: Server) -> None:
        archived = await self.publish(server)
        await server.http.post(f"/v1/templates/{archived}/archive")
        created = await server.http.post("/v1/templates", json={"name": "Rascunho", "draft": DRAFT})
        unpublished = created.json()["templateId"]

        for template_id, status, code, message in (
            ("template-404", 404, "NOT_FOUND", "Template not found"),
            (archived, 409, "CONFLICT", "Template is archived"),
            (unpublished, 409, "CONFLICT", "Template has no published version"),
        ):
            response = await server.submit_with(template_id, self.TEXT)
            assert response.status_code == status
            assert response.json() == {
                "errorCode": code,
                "message": message,
                "metadata": {"templateId": template_id},
            }
        assert await server.deps.jobs.list_all() == []
        events = {event.event_type for event in await server.deps.audit.list_all()}
        assert "DOCUMENT_STORED" not in events

    async def test_llm_fallback_runs_only_without_a_template(self, start: StartServer) -> None:
        llm = RecordingLlm()
        server: Server = await start(worker=WorkerOptions(renderer=TextRenderer(), llm=llm))
        template_id = await self.publish(server)
        text = f"{self.TEXT}\n[[HANDWRITING:observacao]]"

        chosen = (await server.submit_with(template_id, text)).json()
        await server.wait_for(chosen["jobId"], "COMPLETED")
        result = await server.result(chosen["jobId"])
        assert llm.requests == []
        assert result["payload"].endswith("[manuscrito] [ilegivel]")
        assert await self.value_read(server, chosen["jobId"]) == (1, "Ana Souza")

        await server.completed_job(text)
        assert [request.target_type for request in llm.requests] == ["HANDWRITING"]

    async def test_result_is_reused_only_for_the_same_template_version(self, server: Server) -> None:
        template_id = await self.publish(server)
        first = (await server.submit_with(template_id, self.TEXT)).json()
        await server.wait_for(first["jobId"], "COMPLETED")

        again = await server.submit_with(template_id, self.TEXT)
        assert (again.status_code, again.json()["reusedResult"]) == (201, True)
        assert again.json()["template"] == first["template"]
        assert await self.value_read(server, again.json()["jobId"]) == (1, "Ana Souza")

        await self.publish_version_2(server, template_id)
        newer = await server.submit_with(template_id, self.TEXT)
        assert (newer.status_code, newer.json()["template"]["templateVersion"]) == (202, 2)
        await server.wait_for(newer.json()["jobId"], "COMPLETED")
        assert await self.value_read(server, newer.json()["jobId"]) == (2, "Bia Lima")

    async def test_submission_without_a_template_stays_as_it_was(self, server: Server) -> None:
        template_id = await self.publish(server)
        chosen = (await server.submit_with(template_id, self.TEXT)).json()
        await server.wait_for(chosen["jobId"], "COMPLETED")

        # An empty form field is the same as no choice.
        plain = await server.submit_with("", self.TEXT)
        assert plain.status_code == 202
        assert set(plain.json()) == JOB_FIELDS
        await server.wait_for(plain.json()["jobId"], "COMPLETED")
        assert "templateMatch" not in await server.result(plain.json()["jobId"])
        stored = await server.deps.results.find_by_job_id(plain.json()["jobId"])
        document = await server.deps.documents.find_by_id(plain.json()["documentId"])
        assert stored is not None
        assert document is not None
        assert stored.compatibility_key == f"{document.hash}:STANDARD:dev-sha:2.1.0"

    async def test_automatic_retry_keeps_the_version_of_the_submission(self, start: StartServer) -> None:
        server: Server = await start(worker=WorkerOptions(renderer=FailsOnce()))
        template_id = await self.publish(server)
        job = (await server.submit_with(template_id, self.TEXT)).json()
        async with asyncio.timeout(5):
            while len(await server.deps.attempts.list_by_job_id(job["jobId"])) < 2:  # noqa: ASYNC110
                await asyncio.sleep(0.005)

        await self.publish_version_2(server, template_id)
        server.clock.advance(minutes=1)
        await server.worker.dispatcher.dispatch_available()
        await server.wait_for(job["jobId"], "COMPLETED")
        assert await self.value_read(server, job["jobId"]) == (1, "Ana Souza")

    @pytest.mark.parametrize("flow", ["reprocess", "replay"])
    async def test_reprocess_and_replay_use_the_version_published_now(
        self, server: Server, flow: str
    ) -> None:
        template_id = await self.publish(server)
        original = (await server.submit_with(template_id, self.TEXT)).json()
        await server.wait_for(original["jobId"], "COMPLETED")
        await server.deps.dead_letters.save(
            DeadLetterRecord(
                dlq_event_id="dlq-1",
                job_id=original["jobId"],
                attempt_id="attempt-1",
                trace_id="trace-dlq",
                queue_name="document-processing.requested",
                reason_code="DLQ_ERROR",
                reason_message="retries exhausted",
                retry_count=3,
                payload_snapshot={},
                first_seen_at=NOW,
                last_seen_at=NOW,
                retention_until=NOW,
            )
        )
        path = {
            "reprocess": f"/v1/parsing/jobs/{original['jobId']}/reprocess",
            "replay": "/v1/parsing/dead-letters/dlq-1/replay",
        }[flow]
        await self.publish_version_2(server, template_id)

        response = await server.http.post(path, json={"reason": "template corrigido"})
        assert response.json()["template"] == {"templateId": template_id, "templateVersion": 2}
        await server.wait_for(response.json()["jobId"], "COMPLETED")
        assert await self.value_read(server, response.json()["jobId"]) == (2, "Bia Lima")
        assert await self.value_read(server, original["jobId"]) == (1, "Ana Souza")

    async def test_reprocess_is_rejected_when_the_template_was_archived(self, server: Server) -> None:
        template_id = await self.publish(server)
        job = (await server.submit_with(template_id, self.TEXT)).json()
        await server.wait_for(job["jobId"], "COMPLETED")
        await server.http.post(f"/v1/templates/{template_id}/archive")
        response = await server.http.post(
            f"/v1/parsing/jobs/{job['jobId']}/reprocess", json={"reason": "de novo"}
        )
        assert (response.status_code, response.json()["message"]) == (409, "Template is archived")

    async def test_operations_show_the_template(self, server: Server) -> None:
        template_id = await self.publish(server)
        job = (await server.submit_with(template_id, self.TEXT)).json()
        await server.wait_for(job["jobId"], "COMPLETED")
        context = (await server.http.get(f"/v1/ops/jobs/{job['jobId']}/context")).json()
        assert context["summary"]["template"] == job["template"]
        [accepted] = [event for event in context["auditEvents"] if event["eventType"] == "DOCUMENT_ACCEPTED"]
        assert accepted["metadata"]["template"] == job["template"]
        panel = await server.http.get(f"/ops/jobs/{job['jobId']}")
        assert f"{template_id} v1" in panel.text
