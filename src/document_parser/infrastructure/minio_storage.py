"""Original documents and images of points in MinIO/S3. The client is synchronous: calls run in a thread."""

import asyncio
import re
from io import BytesIO

from minio import Minio
from minio.commonconfig import ENABLED, Filter
from minio.lifecycleconfig import Expiration, LifecycleConfig, Rule

from ..kernel.errors import NotFoundError
from ..kernel.retention import POINT_CROP_RETENTION_DAYS
from ..processing.models import StorageReference


class MinioBinaryStorage:
    def __init__(
        self, *, end_point: str, port: int, use_ssl: bool, access_key: str, secret_key: str, bucket: str
    ) -> None:
        self._client = Minio(
            endpoint=f"{end_point}:{port}", access_key=access_key, secret_key=secret_key, secure=use_ssl
        )
        self._bucket = bucket
        self._crops_bucket = f"{bucket}-crops"
        """Apart from the originals, because everything in it expires."""
        self._ready_buckets: set[str] = set()

    async def store_original(
        self, *, document_id: str, mime_type: str, original_name: str, content: bytes
    ) -> StorageReference:
        safe_name = re.sub(r"[\\/]", "_", original_name)
        object_key = f"original/{document_id}/{safe_name}"

        return await self._store(self._bucket, object_key, mime_type, content)

    async def store_crop(self, *, job_id: str, name: str, content: bytes) -> StorageReference:
        return await self._store(self._crops_bucket, f"crops/{job_id}/{name}.png", "image/png", content)

    async def _store(self, bucket: str, object_key: str, mime_type: str, content: bytes) -> StorageReference:
        def store() -> None:
            self._ensure_bucket(bucket)
            self._client.put_object(
                bucket_name=bucket,
                object_name=object_key,
                data=BytesIO(content),
                length=len(content),
                content_type=mime_type,
            )

        await asyncio.to_thread(store)
        return StorageReference(bucket=bucket, object_key=object_key)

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

    def _ensure_bucket(self, bucket: str) -> None:
        if bucket in self._ready_buckets:
            return
        if not self._client.bucket_exists(bucket_name=bucket):
            self._client.make_bucket(bucket_name=bucket)
        if bucket == self._crops_bucket:
            # Without the rule nothing is stored: the images would stay forever.
            self._client.set_bucket_lifecycle(bucket_name=bucket, config=_expires_after_retention())
        self._ready_buckets.add(bucket)


def _expires_after_retention() -> LifecycleConfig:
    expiration = Expiration(days=POINT_CROP_RETENTION_DAYS)
    return LifecycleConfig(
        [Rule(ENABLED, rule_filter=Filter(prefix=""), rule_id="expire-crops", expiration=expiration)]
    )
