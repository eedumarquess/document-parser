"""In-memory storage and queue."""

from collections.abc import Awaitable, Callable

from ..kernel.errors import NotFoundError
from ..kernel.records import JobRequestedMessage
from ..processing.models import StorageReference


class InMemoryBinaryStorage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    async def store_original(
        self, *, document_id: str, mime_type: str, original_name: str, content: bytes
    ) -> StorageReference:
        object_key = f"original/{document_id}/{original_name}"
        self.objects[object_key] = bytes(content)
        return StorageReference(bucket="documents", object_key=object_key)

    async def store_crop(self, *, job_id: str, name: str, content: bytes) -> StorageReference:
        """Nothing expires here: the objects end with the process."""
        object_key = f"crops/{job_id}/{name}.png"
        self.objects[object_key] = bytes(content)
        return StorageReference(bucket="crops", object_key=object_key)

    async def read(self, reference: StorageReference) -> bytes:
        content = self.objects.get(reference.object_key)
        if content is None:
            raise NotFoundError("Stored binary not found", reference.to_document())
        return content

    async def delete(self, reference: StorageReference) -> None:
        self.objects.pop(reference.object_key, None)


class InMemoryJobPublisher:
    """Keeps the messages and delivers them to subscribers right away, ignoring retry delays."""

    def __init__(self) -> None:
        self.messages: list[JobRequestedMessage] = []
        self.retry_messages: list[tuple[JobRequestedMessage, int]] = []
        self._subscribers: list[Callable[[JobRequestedMessage], Awaitable[None]]] = []

    async def publish_requested(self, message: JobRequestedMessage) -> None:
        self.messages.append(message)
        for subscriber in self._subscribers:
            await subscriber(message)

    async def publish_retry(self, message: JobRequestedMessage, retry_attempt: int) -> None:
        self.retry_messages.append((message, retry_attempt))
        await self.publish_requested(message)

    def subscribe(self, subscriber: Callable[[JobRequestedMessage], Awaitable[None]]) -> None:
        self._subscribers.append(subscriber)
