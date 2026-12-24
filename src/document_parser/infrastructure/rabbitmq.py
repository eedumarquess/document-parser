"""RabbitMQ topology, publisher and consumer.

Main queue -> <queue>.dlq when a message is rejected; <queue>.retry.N holds a message for its
delay (TTL) and then dead-letters it back to the main queue.
"""

import asyncio
from collections.abc import Awaitable, Callable

import aio_pika
from aio_pika.abc import (
    AbstractChannel,
    AbstractIncomingMessage,
    AbstractQueue,
    AbstractRobustConnection,
    FieldValue,
)
from aio_pika.exceptions import AMQPError, DeliveryError

from ..kernel.constants import RETRY_DELAYS_MS
from ..kernel.errors import TransientFailureError
from ..kernel.records import JobRequestedMessage
from ..kernel.serialization import to_json

_PUBLISH_TIMEOUT_SECONDS = 10


def dead_letter_queue_name(queue_name: str) -> str:
    return f"{queue_name}.dlq"


def retry_queue_name(queue_name: str, retry_attempt: int) -> str:
    return f"{queue_name}.retry.{retry_attempt}"


async def declare_topology(channel: AbstractChannel, queue_name: str) -> AbstractQueue:
    """Declares every queue and returns the main one."""

    def dead_letter_to(routing_key: str) -> dict[str, FieldValue]:
        return {"x-dead-letter-exchange": "", "x-dead-letter-routing-key": routing_key}

    dead_letter_queue = dead_letter_queue_name(queue_name)
    await channel.declare_queue(dead_letter_queue, durable=True)
    queue = await channel.declare_queue(queue_name, durable=True, arguments=dead_letter_to(dead_letter_queue))
    for attempt, delay_ms in enumerate(RETRY_DELAYS_MS, start=1):
        await channel.declare_queue(
            retry_queue_name(queue_name, attempt),
            durable=True,
            arguments={"x-message-ttl": delay_ms, **dead_letter_to(queue_name)},
        )
    return queue


class RabbitMqJobPublisher:
    def __init__(self, url: str, queue_name: str) -> None:
        self._url = url
        self._queue_name = queue_name
        self._connection: AbstractRobustConnection | None = None
        self._channel: AbstractChannel | None = None

    async def publish_requested(self, message: JobRequestedMessage) -> None:
        await self._publish(self._queue_name, message)

    async def publish_retry(self, message: JobRequestedMessage, retry_attempt: int) -> None:
        await self._publish(retry_queue_name(self._queue_name, retry_attempt), message)

    async def close(self) -> None:
        if self._connection is not None:
            await self._connection.close()
        self._connection = None
        self._channel = None

    async def _publish(self, queue_name: str, message: JobRequestedMessage) -> None:
        channel = await self._get_channel()
        try:
            await channel.default_exchange.publish(
                aio_pika.Message(
                    to_json(message).encode(),
                    content_type="application/json",
                    delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                ),
                routing_key=queue_name,
                timeout=_PUBLISH_TIMEOUT_SECONDS,
            )
        except (DeliveryError, AMQPError, TimeoutError) as error:
            raise TransientFailureError(
                "Failed to confirm RabbitMQ publication", {"queueName": queue_name}
            ) from error

    async def _get_channel(self) -> AbstractChannel:
        if self._channel is None:
            connection = await aio_pika.connect_robust(self._url)
            try:
                channel = await connection.channel(publisher_confirms=True)
                await declare_topology(channel, self._queue_name)
            except BaseException:
                await connection.close()
                raise
            self._connection, self._channel = connection, channel
        return self._channel


class RabbitMqJobListener:
    """Consumes one message at a time: ack on success, reject to the DLQ on error.

    The handler also learns whether the message had been delivered before without an ack.
    """

    def __init__(
        self, url: str, queue_name: str, handler: Callable[[JobRequestedMessage, bool], Awaitable[None]]
    ) -> None:
        self._url = url
        self._queue_name = queue_name
        self._handler = handler
        self._connection: AbstractRobustConnection | None = None
        self._stop_consuming: Callable[[], Awaitable[object]] | None = None
        self._processing = asyncio.Lock()

    async def start(self) -> None:
        if self._connection is not None:
            return
        connection = await aio_pika.connect_robust(self._url)
        try:
            channel = await connection.channel()
            await channel.set_qos(prefetch_count=1)
            queue = await declare_topology(channel, self._queue_name)
            consumer_tag = await queue.consume(self._on_message)
        except BaseException:
            await connection.close()
            raise
        self._connection = connection
        self._stop_consuming = lambda: queue.cancel(consumer_tag)

    async def close(self) -> None:
        """Waits for the message in progress: a job interrupted halfway loses the attempt."""
        if self._connection is None or self._stop_consuming is None:
            return
        await self._stop_consuming()
        async with self._processing:
            await self._connection.close()
        self._connection = None
        self._stop_consuming = None

    async def _on_message(self, incoming: AbstractIncomingMessage) -> None:
        async with self._processing:
            try:
                message = JobRequestedMessage.model_validate_json(incoming.body)
                await self._handler(message, bool(incoming.redelivered))
            except Exception:
                await incoming.reject(requeue=False)
            else:
                await incoming.ack()
