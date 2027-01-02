"""The original document is deleted after its deadline; the record and the result stay (issue #41)."""

import asyncio

import pytest

from document_parser.processing.models import DeadLetterRecord, StorageReference

from ..support import NOW, RecordingPublisher
from .server import Server, StartServer, pdf_upload


def dead_letter_of(job_id: str) -> DeadLetterRecord:
    return DeadLetterRecord(
        dlq_event_id="dlq-1",
        job_id=job_id,
        attempt_id="attempt-1",
        trace_id="trace-1",
        queue_name="document-processing.requested",
        reason_code="FATAL_FAILURE",
        reason_message="broken",
        retry_count=3,
        payload_snapshot={},
        first_seen_at=NOW,
        last_seen_at=NOW,
        retention_until=NOW,
    )


async def deletions(server: Server) -> int:
    events = await server.deps.audit.list_all()
    return sum(event.event_type == "ORIGINAL_DELETED" for event in events)


def originals(server: Server) -> dict[str, bytes]:
    objects: dict[str, bytes] = server.deps.storage.objects  # type: ignore[attr-defined]
    return {key: content for key, content in objects.items() if key.startswith("original/")}


async def clean_after(server: Server, **delta: float) -> None:
    server.clock.advance(**delta)
    await server.worker.original_cleanup.run_once()


async def test_the_original_is_deleted_after_the_deadline(server: Server) -> None:
    job = await server.completed_job()

    await clean_after(server, days=29)
    assert len(originals(server)) == 1

    await clean_after(server, days=1)

    assert originals(server) == {}
    assert (await server.result(job["jobId"]))["payload"].endswith("conteudo")
    listed = (await server.http.get("/v1/parsing/jobs")).json()["jobs"]
    assert "fileName" not in listed[0] or listed[0]["fileName"] is None
    record = await server.deps.documents.find_by_id(job["documentId"])
    assert record is not None
    assert record.original_deleted_at == server.clock.now()
    assert record.original_file_name is None


async def test_sending_the_file_again_starts_the_deadline_over(server: Server) -> None:
    await server.completed_job()
    server.clock.advance(days=29)
    await server.completed_job()

    await clean_after(server, days=29)
    assert len(originals(server)) == 1

    await clean_after(server, days=1)
    assert originals(server) == {}


async def test_a_document_with_an_unfinished_job_waits(start: StartServer) -> None:
    publisher = RecordingPublisher()
    server: Server = await start(publisher=publisher)
    job = (await server.submit()).json()

    await clean_after(server, days=31)
    assert len(originals(server)) == 1

    await server.wait_for(job["jobId"], "QUEUED")
    await server.worker.process_job.execute(publisher.messages[0])
    await server.wait_for(job["jobId"], "COMPLETED")
    await server.worker.original_cleanup.run_once()

    assert originals(server) == {}


@pytest.mark.parametrize("data", [{}, {"forceReprocess": "true"}])
async def test_a_deleted_original_is_stored_again(server: Server, data: dict[str, str]) -> None:
    first = await server.completed_job()
    await clean_after(server, days=30)

    response = await server.http.post("/v1/parsing/jobs", files=pdf_upload("conteudo"), data=data)
    again = response.json()
    await server.wait_for(again["jobId"], "COMPLETED")

    assert again["documentId"] == first["documentId"]
    assert again["reusedResult"] is not bool(data)
    assert len(originals(server)) == 1
    listed = (await server.http.get("/v1/parsing/jobs")).json()["jobs"]
    assert {job["fileName"] for job in listed} == {"sample.pdf"}

    await clean_after(server, days=30)
    assert originals(server) == {}


async def test_reprocessing_without_the_original_creates_no_job(server: Server) -> None:
    job = await server.completed_job()
    await server.deps.dead_letters.save(dead_letter_of(job["jobId"]))
    await clean_after(server, days=30)

    refused = [
        await server.http.post(f"/v1/parsing/jobs/{job['jobId']}/reprocess", json={"reason": "again"}),
        await server.http.post("/v1/parsing/dead-letters/dlq-1/replay", json={"reason": "again"}),
    ]

    for response in refused:
        assert response.status_code == 409
        assert response.json()["message"] == "Original document is no longer available"
    assert len(await server.deps.jobs.list_all()) == 1
    dead_letter = await server.deps.dead_letters.find_by_id("dlq-1")
    assert dead_letter is not None and dead_letter.replayed_at is None


async def test_a_file_sent_during_the_cleanup_is_not_lost(server: Server) -> None:
    await server.completed_job()
    server.clock.advance(days=30)
    has_unfinished = server.deps.jobs.has_unfinished

    async def submit_meanwhile(document_id: str) -> bool:
        answer = await has_unfinished(document_id)
        await server.completed_job()
        return answer

    server.deps.jobs.has_unfinished = submit_meanwhile  # type: ignore[method-assign]
    await server.worker.original_cleanup.run_once()

    assert len(originals(server)) == 1


async def test_a_file_sent_while_the_old_one_is_being_deleted_stays(server: Server) -> None:
    await server.completed_job()
    server.clock.advance(days=30)
    delete = server.deps.storage.delete

    async def submit_meanwhile(reference: StorageReference) -> None:
        server.deps.storage.delete = delete  # type: ignore[method-assign]
        await server.completed_job()
        await delete(reference)

    server.deps.storage.delete = submit_meanwhile  # type: ignore[method-assign]
    await server.worker.original_cleanup.run_once()

    assert len(originals(server)) == 1
    assert await deletions(server) == 1


async def test_the_next_run_finishes_a_deletion_that_failed(server: Server) -> None:
    await server.completed_job()
    server.clock.advance(days=30)
    delete = server.deps.storage.delete

    async def fail(reference: StorageReference) -> None:
        raise OSError(f"cannot delete {reference.object_key}")

    server.deps.storage.delete = fail  # type: ignore[method-assign]
    await server.worker.original_cleanup.run_once()
    assert len(originals(server)) == 1
    assert await deletions(server) == 0
    logged = server.deps.observability.logging.entries  # type: ignore[attr-defined]
    assert "original/" not in str([entry for entry in logged if entry.context == "OriginalCleanup"])

    server.deps.storage.delete = delete  # type: ignore[method-assign]
    await server.worker.original_cleanup.run_once()
    assert originals(server) == {}
    assert await deletions(server) == 1


async def test_two_cleanups_at_once_delete_and_audit_once(server: Server) -> None:
    await server.completed_job()
    server.clock.advance(days=30)
    cleanup = server.worker.original_cleanup

    await asyncio.gather(cleanup.run_once(), cleanup.run_once())

    assert originals(server) == {}
    assert await deletions(server) == 1


async def test_the_audit_of_a_deletion_has_no_name_or_place_of_the_file(server: Server) -> None:
    job = await server.completed_job()
    await clean_after(server, days=30)

    events = await server.deps.audit.list_all()
    (event,) = [event for event in events if event.event_type == "ORIGINAL_DELETED"]
    assert event.aggregate_id == job["documentId"]
    assert event.metadata == {"documentId": job["documentId"]}
    for hidden in ("sample.pdf", "original/", "bucket"):
        assert hidden not in str(event.to_document())


async def test_the_started_worker_deletes_what_is_already_expired(server: Server) -> None:
    await server.completed_job()
    server.clock.advance(days=400)

    await server.worker.start()
    try:
        async with asyncio.timeout(5):
            while originals(server):  # noqa: ASYNC110
                await asyncio.sleep(0.005)
    finally:
        await server.worker.stop()
