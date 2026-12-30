"""Image of a point that has to be checked. It cannot be masked, so every opening is audited."""

from dataclasses import dataclass

from ..kernel.audit import AuditRecorder
from ..kernel.errors import NotFoundError
from ..processing.models import ArtifactRecord, ResultRecord, StorageReference
from ..processing.ports import ArtifactRepository, BinaryStorage, Clock, JobRepository, ResultRepository
from .authorization import ensure_can_read
from .operations import Operation, OperationRecorder, RequestContext
from .queries import load_job

_OPERATION = Operation(
    name="get_point_crop",
    metric="orchestrator.point_crop",
    component="GetPointCrop",
    failure_message="Point crop query failed",
)


@dataclass(frozen=True, slots=True)
class PointCropImage:
    content: bytes
    mime_type: str


@dataclass(frozen=True, slots=True)
class GetPointCrop:
    clock: Clock
    jobs: JobRepository
    results: ResultRepository
    artifacts: ArtifactRepository
    storage: BinaryStorage
    audit: AuditRecorder
    operations: OperationRecorder

    async def execute(self, job_id: str, point_key: str, context: RequestContext) -> PointCropImage:
        details = {"jobId": job_id, "pointKey": point_key}
        async with self.operations.track(_OPERATION, context, details, job_id=job_id):
            ensure_can_read(context.actor)
            job = await load_job(self.jobs, job_id)
            result = await self.results.find_by_job_id(job_id)
            if result is None:
                raise NotFoundError("Processing result not available yet", {"jobId": job_id})
            artifact = await self._find(result, point_key)
            image = PointCropImage(await self._read(artifact, details), artifact.mime_type)
            await self.audit.record(
                "POINT_CROP_VIEWED",
                aggregate_type="PROCESSING_JOB",
                aggregate_id=job_id,
                trace_id=context.trace_id,
                actor=context.actor,
                metadata={**details, "documentId": job.document_id},
                created_at=self.clock.now(),
            )
            await self.operations.succeeded(
                _OPERATION,
                context,
                outcome="queried",
                message="Point crop queried",
                job_id=job_id,
                document_id=job.document_id,
                details={"pointKey": point_key},
            )
            return image

    async def _find(self, result: ResultRecord, point_key: str) -> ArtifactRecord:
        """A reused result points to the image of the job that did the reading."""
        details = {"jobId": result.job_id, "pointKey": point_key}
        points = (result.template_match and result.template_match.points) or []
        point = next((point for point in points if point.key == point_key), None)
        if point is None:
            raise NotFoundError("The result does not have this point", details)
        if point.crop_artifact_id is None:
            raise NotFoundError("This point has no image to check", details)
        artifact = await self.artifacts.find_by_id(point.crop_artifact_id)
        # MongoDB and the storage take a while to delete what has expired.
        if artifact is None or artifact.retention_until <= self.clock.now():
            raise NotFoundError("The image of this point no longer exists: it is kept for 30 days", details)
        return artifact

    async def _read(self, artifact: ArtifactRecord, details: dict[str, str]) -> bytes:
        try:
            return await self.storage.read(
                StorageReference(bucket=artifact.storage_bucket, object_key=artifact.storage_object_key)
            )
        except NotFoundError as error:
            # Also happens while the storage is down. The original error tells where the image is stored.
            raise NotFoundError("The image of this point could not be opened", details) from error
