"""Everything known about a job in one response, for whoever investigates a problem."""

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass

from ..kernel.audit import AuditRecorder
from ..kernel.observability import TelemetryEvent, TelemetryLogEvent, TelemetryMetricEvent
from ..kernel.records import AuditEventRecord, OutboxRecord
from ..kernel.serialization import to_json
from ..processing.models import AttemptRecord, DeadLetterRecord, JobRecord, ResultRecord
from ..processing.ports import (
    ArtifactRepository,
    AttemptRepository,
    AuditRepository,
    Clock,
    DeadLetterRepository,
    JobRepository,
    OutboxRepository,
    ResultRepository,
    TelemetryRepository,
)
from .artifact_preview import describe_artifact
from .authorization import ensure_can_read
from .operations import Operation, OperationRecorder, RequestContext
from .queries import load_job
from .responses import (
    AttemptSummary,
    AuditEvent,
    DeadLetter,
    JobSummary,
    OperationalContext,
    QueuePublication,
    ResultDetails,
    Telemetry,
    TimelineItem,
)

_OPERATION = Operation(
    name="get_job_operational_context",
    metric="orchestrator.job_operational_context",
    component="GetOperationalContext",
    failure_message="Operational context query failed",
)


@dataclass(frozen=True, slots=True)
class _History:
    audit_events: list[AuditEventRecord]
    dead_letters: list[DeadLetterRecord]
    telemetry: list[TelemetryEvent]
    trace_ids: list[str]


@dataclass(frozen=True, slots=True)
class GetOperationalContext:
    clock: Clock
    jobs: JobRepository
    attempts: AttemptRepository
    results: ResultRepository
    artifacts: ArtifactRepository
    dead_letters: DeadLetterRepository
    outbox: OutboxRepository
    audit_events: AuditRepository
    telemetry: TelemetryRepository
    audit: AuditRecorder
    operations: OperationRecorder

    async def execute(self, job_id: str, context: RequestContext) -> OperationalContext:
        async with self.operations.track(_OPERATION, context, {"jobId": job_id}, job_id=job_id):
            ensure_can_read(context.actor)
            job = await load_job(self.jobs, job_id)
            attempts, result, publication, artifacts = await asyncio.gather(
                self.attempts.list_by_job_id(job_id),
                self.results.find_by_job_id(job_id),
                self.outbox.find_latest_by_job_id(job_id),
                self.artifacts.list_by_job_id(job_id),
            )
            history = await self._history(job_id, attempts, publication)

            await self.audit.record(
                "JOB_OPERATIONAL_CONTEXT_QUERIED",
                aggregate_type="PROCESSING_JOB",
                aggregate_id=job_id,
                trace_id=context.trace_id,
                actor=context.actor,
                metadata={"jobId": job_id, "documentId": job.document_id, "operation": _OPERATION.name},
                created_at=self.clock.now(),
            )
            await self.operations.succeeded(
                _OPERATION,
                context,
                outcome="queried",
                message="Operational context queried",
                job_id=job_id,
                document_id=job.document_id,
            )
            return OperationalContext(
                summary=JobSummary.of(job),
                attempts=[AttemptSummary.of(attempt) for attempt in attempts],
                result=None if result is None else ResultDetails.of(result),
                queue_publication=None if publication is None else QueuePublication.of(publication),
                audit_events=[AuditEvent.of(event) for event in history.audit_events],
                dead_letters=[DeadLetter.of(record) for record in history.dead_letters],
                artifacts=[describe_artifact(artifact) for artifact in artifacts],
                telemetry_events=[Telemetry.of(event) for event in history.telemetry],
                trace_ids=history.trace_ids,
                timeline=_timeline(job, attempts, result, publication, history),
            )

    async def _history(
        self, job_id: str, attempts: list[AttemptRecord], publication: OutboxRecord | None
    ) -> _History:
        """Starts from the job and follows its trace ids: some events only know the trace."""
        audit_events, dead_letters, telemetry = await asyncio.gather(
            self.audit_events.list_by_job_id(job_id),
            self.dead_letters.list_by_job_id(job_id),
            self.telemetry.list_by_job_id(job_id),
        )
        trace_ids = {event.trace_id for event in audit_events}
        trace_ids |= {record.trace_id for record in dead_letters}
        trace_ids |= {event.trace_id for event in telemetry if event.trace_id is not None}
        if publication is not None:
            trace_ids.add(publication.message_base.trace_id)
        attempt_ids = [attempt.attempt_id for attempt in attempts]

        audit_events += await _collect(self.audit_events.list_by_trace_id, trace_ids)
        dead_letters += await _collect(self.dead_letters.list_by_trace_id, trace_ids)
        telemetry += await _collect(self.telemetry.list_by_trace_id, trace_ids)
        telemetry += await _collect(self.telemetry.list_by_attempt_id, attempt_ids)
        trace_ids |= {event.trace_id for event in telemetry if event.trace_id is not None}

        # The same event can be found more than once: each id is kept only once.
        return _History(
            audit_events=sorted(
                {event.event_id: event for event in audit_events}.values(),
                key=lambda event: event.created_at,
            ),
            dead_letters=sorted(
                {record.dlq_event_id: record for record in dead_letters}.values(),
                key=lambda record: record.first_seen_at,
            ),
            telemetry=sorted(
                {event.telemetry_event_id: event for event in telemetry}.values(),
                key=lambda event: event.occurred_at,
            ),
            trace_ids=sorted(trace_ids),
        )


async def _collect[T](find: Callable[[str], Awaitable[list[T]]], keys: Iterable[str]) -> list[T]:
    return [item for items in await asyncio.gather(*map(find, keys)) for item in items]


def _timeline(
    job: JobRecord,
    attempts: list[AttemptRecord],
    result: ResultRecord | None,
    publication: OutboxRecord | None,
    history: _History,
) -> list[TimelineItem]:
    items = [
        TimelineItem(
            source="job",
            occurred_at=transition.at,
            title=f"Job {transition.status}",
            detail=f"Transitioned to {transition.status}",
        )
        for transition in job.ingestion_transitions
    ]
    items += [
        TimelineItem(
            source="attempt",
            occurred_at=attempt.finished_at or attempt.started_at or attempt.created_at,
            title=f"Attempt {attempt.attempt_number} {attempt.status}",
            detail=f"Attempt {attempt.attempt_id}",
            attempt_id=attempt.attempt_id,
        )
        for attempt in attempts
    ]
    if result is not None:
        items.append(
            TimelineItem(
                source="result",
                occurred_at=result.created_at,
                title=f"Result {result.status}",
                detail=f"Engine {result.engine_used} with confidence {result.confidence:.2f}",
            )
        )
    if publication is not None:
        items.append(
            TimelineItem(
                source="outbox",
                occurred_at=publication.published_at or publication.updated_at,
                title=f"Queue publication {publication.status}",
                detail=f"{publication.owner_service} {publication.flow_type} via {publication.dispatch_kind}",
                trace_id=publication.message_base.trace_id,
                attempt_id=publication.attempt_id,
                service_name=publication.owner_service,
            )
        )
    items += [
        TimelineItem(
            source="audit",
            occurred_at=event.created_at,
            title=event.event_type,
            detail=event.aggregate_id or event.aggregate_type or "audit_event",
            trace_id=event.trace_id,
        )
        for event in history.audit_events
    ]
    items += [
        TimelineItem(
            source="dead_letter",
            occurred_at=record.last_seen_at,
            title=f"DLQ {record.reason_code}",
            detail=record.reason_message,
            trace_id=record.trace_id,
            attempt_id=record.attempt_id,
        )
        for record in history.dead_letters
    ]
    items += [
        TimelineItem(
            source="telemetry",
            occurred_at=event.occurred_at,
            title=f"{event.service_name} {event.kind}",
            detail=_describe(event),
            trace_id=event.trace_id,
            attempt_id=event.attempt_id,
            service_name=event.service_name,
        )
        for event in history.telemetry
    ]
    return sorted(items, key=lambda item: item.occurred_at)


def _describe(event: TelemetryEvent) -> str:
    if isinstance(event, TelemetryLogEvent):
        return f"{event.level}: {event.message}"
    if isinstance(event, TelemetryMetricEvent):
        return f"{event.name}={to_json(event.value)}"
    return f"{event.span_name} ({event.status})"
