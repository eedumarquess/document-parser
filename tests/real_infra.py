"""Direct access to MongoDB, RabbitMQ and MinIO, to check and clean what the adapters did."""

import asyncio
import os
from typing import Any

import aio_pika
from minio import Minio
from pymongo import AsyncMongoClient

from document_parser.infrastructure.rabbitmq import dead_letter_queue_name, retry_queue_name
from document_parser.kernel.constants import MAX_RETRY_ATTEMPTS


def queue_name() -> str:
    return os.environ["RABBITMQ_QUEUE_PROCESSING_REQUESTED"]


def mongo_client() -> AsyncMongoClient[dict[str, Any]]:
    return AsyncMongoClient(os.environ["MONGODB_URI"])


def minio_client() -> Minio:
    return Minio(
        endpoint=f"{os.environ['MINIO_ENDPOINT']}:{os.environ['MINIO_PORT']}",
        access_key=os.environ["MINIO_ACCESS_KEY"],
        secret_key=os.environ["MINIO_SECRET_KEY"],
        secure=False,
    )


async def take_message(name: str, timeout_seconds: float = 10) -> bytes:
    """Waits for one message, removing it from the queue."""
    async with (
        await aio_pika.connect(os.environ["RABBITMQ_URL"]) as connection,
        connection.channel() as channel,
        asyncio.timeout(timeout_seconds),
    ):
        queue = await channel.get_queue(name)
        while (message := await queue.get(fail=False)) is None:  # noqa: ASYNC110
            await asyncio.sleep(0.05)
        await message.ack()
        return message.body


async def remove_real_data() -> None:
    async with mongo_client() as client:
        await client.drop_database(client.get_default_database())
    async with (
        await aio_pika.connect(os.environ["RABBITMQ_URL"]) as connection,
        connection.channel() as channel,
    ):
        main = queue_name()
        retries = [retry_queue_name(main, attempt) for attempt in range(1, MAX_RETRY_ATTEMPTS + 1)]
        for name in (main, dead_letter_queue_name(main), *retries):
            await channel.queue_delete(name)
    originals = os.environ["MINIO_BUCKET_ORIGINALS"]
    for bucket in (originals, f"{originals}-crops"):
        await asyncio.to_thread(_remove_bucket, bucket)


def _remove_bucket(bucket: str) -> None:
    client = minio_client()
    if client.bucket_exists(bucket_name=bucket):
        for item in client.list_objects(bucket_name=bucket, recursive=True):
            client.remove_object(bucket_name=bucket, object_name=item.object_name or "")
        client.remove_bucket(bucket_name=bucket)
