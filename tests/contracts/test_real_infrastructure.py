"""What only the real services can prove: transactions, indexes, queue topology and the full flow."""

import asyncio
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from document_parser.api.bootstrap import ApiOptions, api_from_env, build_api
from document_parser.api.http.app import create_app
from document_parser.infrastructure.dependencies import Dependencies
from document_parser.infrastructure.rabbitmq import (
    RabbitMqJobListener,
    dead_letter_queue_name,
    retry_queue_name,
)
from document_parser.kernel.constants import AttemptStatus, JobStatus
from document_parser.kernel.errors import NotFoundError, TransientFailureError
from document_parser.kernel.records import JobRequestedMessage
from document_parser.worker.bootstrap import Worker, WorkerOptions, build_worker

from ..e2e.server import EchoExtraction
from ..real_infra import minio_client, mongo_client, queue_name, take_message
from ..support import (
    FixedClock,
    build_attempt,
    build_document,
    build_message,
    count_fake_pages,
    pdf_bytes,
    queued_job,
    text_worker_options,
)

pytestmark = pytest.mark.real_infra

PDF_FIXTURE = Path(__file__).parents[1] / "fixtures" / "clinical-one-page.pdf"


async def test_failed_transaction_leaves_nothing(real_deps: Dependencies) -> None:
    async def work() -> None:
        await real_deps.jobs.save(queued_job())
        await real_deps.documents.save(build_document())
        raise RuntimeError("rollback")

    with pytest.raises(RuntimeError, match="rollback"):
        await real_deps.unit_of_work.run_in_transaction(work)
    assert await real_deps.jobs.find_by_id("job-1") is None
    assert await real_deps.documents.find_by_id("doc-1") is None


async def test_collections_and_ttl_indexes(real_deps: Dependencies) -> None:
    await real_deps.documents.find_by_id("x")
    await real_deps.jobs.find_by_id("x")
    await real_deps.attempts.find_by_id("x")
    await real_deps.results.find_by_job_id("x")
    await real_deps.artifacts.list_by_job_id("x")
    await real_deps.dead_letters.find_by_id("x")
    await real_deps.audit.list_all()
    await real_deps.outbox.find_by_id("x")
    await real_deps.templates.find_by_id("x")

    expiring = set()
    async with mongo_client() as client:
        database = client.get_default_database()
        names = set(await database.list_collection_names())
        for name in names:
            indexes = await database[name].index_information()
            if any(index.get("expireAfterSeconds") == 0 for index in indexes.values()):
                expiring.add(name)
    assert names - expiring == {"documents", "processing_jobs", "job_attempts", "templates"}
    assert expiring == {
        "processing_results",
        "page_artifacts",
        "dead_letter_events",
        "audit_events",
        "queue_publication_outbox",
    }


async def test_only_the_images_of_points_expire_in_the_storage(real_deps: Dependencies) -> None:
    original = await real_deps.storage.store_original(
        document_id="doc-1", mime_type="image/png", content=b"png"
    )
    crop = await real_deps.storage.store_crop(job_id="job-1", name="fuma", content=b"png")
    client = minio_client()
    assert client.get_bucket_lifecycle(bucket_name=original.bucket) is None
    lifecycle = client.get_bucket_lifecycle(bucket_name=crop.bucket)
    assert lifecycle is not None
    (rule,) = lifecycle.rules
    assert (rule.status, rule.expiration and rule.expiration.days) == ("Enabled", 30)
    assert not (rule.rule_filter and rule.rule_filter.prefix)


async def test_messages_and_retries_reach_the_queue(real_deps: Dependencies) -> None:
    message = build_message()
    await real_deps.publisher.publish_requested(message)
    assert json.loads(await take_message(queue_name())) == message.to_document()

    await real_deps.publisher.publish_retry(message, 1)
    # Held by the retry queue for 2 seconds, then delivered to the main one.
    assert json.loads(await take_message(queue_name())) == message.to_document()
    assert retry_queue_name(queue_name(), 1).endswith(".retry.1")


async def test_rejected_message_goes_to_the_broker_dead_letter_queue(real_deps: Dependencies) -> None:
    async def fail(_: JobRequestedMessage, redelivered: bool) -> None:
        raise RuntimeError("terminal failure")

    listener = RabbitMqJobListener(os.environ["RABBITMQ_URL"], queue_name(), fail)
    await listener.start()
    try:
        await real_deps.publisher.publish_requested(build_message())
        body = await take_message(dead_letter_queue_name(queue_name()))
    finally:
        await listener.close()
    assert json.loads(body)["jobId"] == "job-1"


async def test_messages_already_waiting_are_consumed_on_start(real_deps: Dependencies) -> None:
    """The TypeScript worker never acknowledged them and stopped consuming."""
    received: list[str] = []
    both = asyncio.Event()

    async def collect(message: JobRequestedMessage, redelivered: bool) -> None:
        received.append(message.job_id)
        if len(received) == 2:
            both.set()

    for job_id in ("job-1", "job-2"):
        await real_deps.publisher.publish_requested(build_message().evolve(job_id=job_id))
    listener = RabbitMqJobListener(os.environ["RABBITMQ_URL"], queue_name(), collect)
    await listener.start()
    try:
        await asyncio.wait_for(both.wait(), 5)
    finally:
        await listener.close()
    assert received == ["job-1", "job-2"]


async def test_shutdown_waits_for_the_message_in_progress(real_deps: Dependencies) -> None:
    started, finished = asyncio.Event(), asyncio.Event()

    async def slow(_: JobRequestedMessage, redelivered: bool) -> None:
        started.set()
        await asyncio.sleep(0.3)
        finished.set()

    listener = RabbitMqJobListener(os.environ["RABBITMQ_URL"], queue_name(), slow)
    await listener.start()
    await real_deps.publisher.publish_requested(build_message())
    await asyncio.wait_for(started.wait(), 5)
    await listener.close()
    assert finished.is_set()
    with pytest.raises(TimeoutError):
        await take_message(queue_name(), timeout_seconds=0.5)


KILLED_WORKER = """
import asyncio, os
from document_parser.infrastructure.dependencies import dependencies_from_env
from document_parser.infrastructure.rabbitmq import RabbitMqJobListener
from document_parser.infrastructure.runtime import RuntimeResources
from document_parser.worker.bootstrap import WorkerOptions, build_worker

class Kill:
    async def extract(self, context, original):
        os._exit(9)

async def main():
    deps = dependencies_from_env("real", RuntimeResources())
    worker = build_worker(deps, WorkerOptions(extraction=Kill()))
    url, queue = os.environ["RABBITMQ_URL"], os.environ["RABBITMQ_QUEUE_PROCESSING_REQUESTED"]
    await RabbitMqJobListener(url, queue, worker.process_job.execute).start()
    await asyncio.sleep(30)

asyncio.run(main())
"""


async def test_job_of_a_killed_worker_is_finished_by_the_next_one(real_deps: Dependencies) -> None:
    reference = await real_deps.storage.store_original(
        document_id="doc-1", mime_type="text/plain", content=b"conteudo extraido"
    )
    await real_deps.documents.save(build_document(mime_type="text/plain", storage_reference=reference))
    await real_deps.jobs.save(queued_job())
    await real_deps.attempts.save(build_attempt())
    await real_deps.publisher.publish_requested(build_message())

    killed = await asyncio.create_subprocess_exec(sys.executable, "-c", KILLED_WORKER)
    assert await asyncio.wait_for(killed.wait(), 30) == 9
    job = await real_deps.jobs.find_by_id("job-1")
    assert job is not None and job.status == JobStatus.PROCESSING

    # The document is text, which only the renderer of the tests reads.
    built = build_worker(real_deps, text_worker_options())
    listener = RabbitMqJobListener(os.environ["RABBITMQ_URL"], queue_name(), built.process_job.execute)
    worker = Worker(built.process_job, built.dispatcher, built.original_cleanup, listener=listener)
    await worker.start()
    try:
        async with asyncio.timeout(20):
            while job is None or job.status != JobStatus.COMPLETED:
                await asyncio.sleep(0.1)
                job = await real_deps.jobs.find_by_id("job-1")
    finally:
        await worker.stop()
    attempts = await real_deps.attempts.list_by_job_id("job-1")
    assert [attempt.status for attempt in attempts] == [AttemptStatus.FAILED, AttemptStatus.COMPLETED]


async def submit_and_finish(
    real_deps: Dependencies, content: bytes, options: WorkerOptions
) -> dict[str, Any]:
    """Uploads through HTTP and lets a worker connected to the real queue process the job."""
    built = build_worker(real_deps, options)
    listener = RabbitMqJobListener(os.environ["RABBITMQ_URL"], queue_name(), built.process_job.execute)
    worker = Worker(built.process_job, built.dispatcher, built.original_cleanup, listener=listener)
    api = api_from_env()
    await worker.start()
    await api.start()
    try:
        transport = httpx.ASGITransport(create_app(api))
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as http:
            created = await http.post(
                "/v1/parsing/jobs", files={"file": ("clinical.pdf", content, "application/pdf")}
            )
            assert created.status_code == 202, created.text
            path = f"/v1/parsing/jobs/{created.json()['jobId']}"
            async with asyncio.timeout(60):
                while (status := (await http.get(path)).json()["status"]) not in (  # noqa: ASYNC110
                    "COMPLETED",
                    "PARTIAL",
                    "FAILED",
                ):
                    await asyncio.sleep(0.1)
            body: dict[str, Any] = (await http.get(path)).json()
            assert body["status"] == status
            if status != "FAILED":
                body["result"] = (await http.get(f"{path}/result")).json()
            return body
    finally:
        await api.stop()
        await worker.stop()


async def test_the_original_leaves_the_storage_after_the_deadline(real_deps: Dependencies) -> None:
    # The real date: MongoDB removes by itself whatever already expired.
    clock = real_deps.clock = FixedClock(datetime.now(UTC))
    worker = build_worker(real_deps, WorkerOptions(extraction=EchoExtraction()))
    listener = RabbitMqJobListener(os.environ["RABBITMQ_URL"], queue_name(), worker.process_job.execute)
    api = build_api(real_deps, ApiOptions(count_pdf_pages=count_fake_pages))
    await listener.start()
    await api.start()

    def stored() -> list[str]:
        bucket = os.environ["MINIO_BUCKET_ORIGINALS"]
        return [item.object_name or "" for item in minio_client().list_objects(bucket, recursive=True)]

    try:
        transport = httpx.ASGITransport(create_app(api))
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as http:

            async def submit_and_complete() -> dict[str, Any]:
                files = {"file": ("maria.pdf", pdf_bytes(), "application/pdf")}
                job: dict[str, Any] = (await http.post("/v1/parsing/jobs", files=files)).json()
                async with asyncio.timeout(20):
                    path = f"/v1/parsing/jobs/{job['jobId']}"
                    while (await http.get(path)).json()["status"] != "COMPLETED":  # noqa: ASYNC110
                        await asyncio.sleep(0.1)
                return job

            job = await submit_and_complete()
            (key,) = stored()
            assert "maria" not in key

            clock.advance(days=30)
            await worker.original_cleanup.run_once()

            assert stored() == []
            record = await real_deps.documents.find_by_id(job["documentId"])
            assert record is not None and record.original_deleted_at is not None
            assert (record.original_file_name, record.storage_reference) == (None, None)
            assert (await http.get(f"/v1/parsing/jobs/{job['jobId']}/result")).status_code == 200

            await submit_and_complete()
            assert len(stored()) == 1
    finally:
        await api.stop()
        await listener.close()


@pytest.mark.native_pdf
async def test_real_pdf_from_upload_to_result(real_deps: Dependencies) -> None:
    context = await submit_and_finish(real_deps, PDF_FIXTURE.read_bytes(), WorkerOptions())
    assert context["result"]["payload"].strip()
    assert [attempt["attemptNumber"] for attempt in context["attempts"]] == [1]


class UnavailableExtraction:
    async def extract(self, *_: object) -> Any:
        raise TransientFailureError("ocr unavailable")


@pytest.mark.native_pdf
async def test_retries_are_exhausted_into_the_dead_letters(
    real_deps: Dependencies, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("document_parser.infrastructure.rabbitmq.RETRY_DELAYS_MS", (50, 100, 150))
    context = await submit_and_finish(
        real_deps, PDF_FIXTURE.read_bytes(), WorkerOptions(extraction=UnavailableExtraction())
    )
    assert context["status"] == "FAILED"
    assert [attempt["attemptNumber"] for attempt in context["attempts"]][-1] >= 3
    assert context["attempts"][-1]["status"] == "MOVED_TO_DLQ"
    assert len(context["deadLetters"]) == 1


async def test_a_document_saved_before_the_cleanup_existed_is_deleted_too(real_deps: Dependencies) -> None:
    reference = await real_deps.storage.store_original(
        document_id="doc-1", mime_type="image/png", content=b"png"
    )
    await real_deps.documents.save(build_document(storage_reference=reference))
    async with mongo_client() as client:
        documents = client.get_default_database()["documents"]
        await documents.update_one({"documentId": "doc-1"}, {"$unset": {"revision": ""}})

    await build_worker(real_deps).original_cleanup.run_once()

    record = await real_deps.documents.find_by_id("doc-1")
    assert record is not None and record.storage_reference is None
    with pytest.raises(NotFoundError):
        await real_deps.storage.read(reference)
