"""Original documents in MinIO/S3. The client is synchronous, so calls run in a thread."""

import asyncio
import re
from io import BytesIO

from minio import Minio

from ..kernel.errors import NotFoundError
from ..processing.models import StorageReference


class MinioBinaryStorage:
    def __init__(
        self, *, end_point: str, port: int, use_ssl: bool, access_key: str, secret_key: str, bucket: str
    ) -> None:
        self._client = Minio(
            endpoint=f"{end_point}:{port}", access_key=access_key, secret_key=secret_key, secure=use_ssl
        )
        self._bucket = bucket
        self._bucket_ready = False

    async def store_original(
        self, *, document_id: str, mime_type: str, original_name: str, content: bytes
    ) -> StorageReference:
        safe_name = re.sub(r"[\\/]", "_", original_name)
        object_key = f"original/{document_id}/{safe_name}"

        def store() -> None:
            self._ensure_bucket()
            self._client.put_object(
                bucket_name=self._bucket,
                object_name=object_key,
                data=BytesIO(content),
                length=len(content),
                content_type=mime_type,
            )

        await asyncio.to_thread(store)
        return StorageReference(bucket=self._bucket, object_key=object_key)

    async def read(self, reference: StorageReference) -> bytes:
        def read() -> bytes:
            try:
                response = self._client.get_object(
                    bucket_name=reference.bucket, object_name=reference.object_key
                )
                try:
                    return bytes(response.read())
                finally:
                    response.close()
                    response.release_conn()
            except Exception as error:
                raise NotFoundError(
                    "Stored binary not found",
                    {"bucket": reference.bucket, "objectKey": reference.object_key, "message": str(error)},
                ) from error

        return await asyncio.to_thread(read)

    async def delete(self, reference: StorageReference) -> None:
        await asyncio.to_thread(
            self._client.remove_object, bucket_name=reference.bucket, object_name=reference.object_key
        )

    def _ensure_bucket(self) -> None:
        if self._bucket_ready:
            return
        if not self._client.bucket_exists(bucket_name=self._bucket):
            self._client.make_bucket(bucket_name=self._bucket)
        self._bucket_ready = True
