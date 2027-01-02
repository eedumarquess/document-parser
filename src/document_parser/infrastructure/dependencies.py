"""Outside world shared by the API and the worker: in memory by default, or the real services."""

from dataclasses import dataclass, field

from ..kernel.observability import Observability
from ..processing.outbox import DispatcherSettings
from ..processing.ports import (
    ArtifactRepository,
    AttemptRepository,
    AuditRepository,
    BinaryStorage,
    Clock,
    DeadLetterRepository,
    DocumentRepository,
    IdGenerator,
    JobPublisher,
    JobRepository,
    OutboxRepository,
    ResultRepository,
    TelemetryRepository,
    UnitOfWork,
)
from ..templates.ports import TemplateRepository
from ..templates.repositories import InMemoryTemplateRepository, MongoTemplateRepository
from . import memory_repositories as memory
from . import mongo_repositories as mongodb
from .clock import RandomIdGenerator, SystemClock
from .memory_adapters import InMemoryBinaryStorage, InMemoryJobPublisher
from .minio_storage import MinioBinaryStorage
from .mongo import MongoProvider, MongoUnitOfWork
from .rabbitmq import RabbitMqJobPublisher
from .runtime import (
    RuntimeMode,
    RuntimeResources,
    bool_env,
    build_observability,
    console_observability,
    int_env,
    required_env,
    service_name,
)

_HOUR_MS = 60 * 60 * 1000


@dataclass(slots=True, kw_only=True)
class Dependencies:
    service_name: str = "document-parser"
    clock: Clock = field(default_factory=SystemClock)
    ids: IdGenerator = field(default_factory=RandomIdGenerator)
    storage: BinaryStorage = field(default_factory=InMemoryBinaryStorage)
    documents: DocumentRepository = field(default_factory=memory.InMemoryDocumentRepository)
    jobs: JobRepository = field(default_factory=memory.InMemoryJobRepository)
    attempts: AttemptRepository = field(default_factory=memory.InMemoryAttemptRepository)
    results: ResultRepository = field(default_factory=memory.InMemoryResultRepository)
    artifacts: ArtifactRepository = field(default_factory=memory.InMemoryArtifactRepository)
    dead_letters: DeadLetterRepository = field(default_factory=memory.InMemoryDeadLetterRepository)
    outbox: OutboxRepository = field(default_factory=memory.InMemoryOutboxRepository)
    audit: AuditRepository = field(default_factory=memory.InMemoryAuditRepository)
    telemetry: TelemetryRepository = field(default_factory=memory.InMemoryTelemetryRepository)
    templates: TemplateRepository = field(default_factory=InMemoryTemplateRepository)
    publisher: JobPublisher = field(default_factory=InMemoryJobPublisher)
    unit_of_work: UnitOfWork = field(default_factory=memory.InMemoryUnitOfWork)
    observability: Observability = field(default_factory=console_observability)
    dispatcher: DispatcherSettings = field(default_factory=DispatcherSettings)
    cleanup_interval_ms: int = _HOUR_MS
    """How often the worker looks for originals past their deadline."""


def dependencies_from_env(
    mode: RuntimeMode, default_service_name: str, resources: RuntimeResources
) -> Dependencies:
    """Nothing connects here: MongoDB, RabbitMQ and MinIO are only contacted on first use."""
    name = service_name(default_service_name)
    deps = Dependencies(
        service_name=name,
        observability=build_observability(name, resources),
        dispatcher=_dispatcher_settings_from_env(),
        cleanup_interval_ms=int_env("ORIGINAL_CLEANUP_INTERVAL_MS", _HOUR_MS),
    )
    if mode == "memory":
        return deps

    mongo = MongoProvider(required_env("MONGODB_URI"))
    resources.on_close(mongo.close)
    publisher = RabbitMqJobPublisher(
        required_env("RABBITMQ_URL"), required_env("RABBITMQ_QUEUE_PROCESSING_REQUESTED")
    )
    resources.on_close(publisher.close)

    deps.publisher = publisher
    deps.storage = MinioBinaryStorage(
        end_point=required_env("MINIO_ENDPOINT"),
        port=int_env("MINIO_PORT"),
        use_ssl=bool_env("MINIO_USE_SSL"),
        access_key=required_env("MINIO_ACCESS_KEY"),
        secret_key=required_env("MINIO_SECRET_KEY"),
        bucket=required_env("MINIO_BUCKET_ORIGINALS"),
    )
    deps.documents = mongodb.MongoDocumentRepository(mongo)
    deps.jobs = mongodb.MongoJobRepository(mongo)
    deps.attempts = mongodb.MongoAttemptRepository(mongo)
    deps.results = mongodb.MongoResultRepository(mongo)
    deps.artifacts = mongodb.MongoArtifactRepository(mongo)
    deps.dead_letters = mongodb.MongoDeadLetterRepository(mongo)
    deps.outbox = mongodb.MongoOutboxRepository(mongo)
    deps.audit = mongodb.MongoAuditRepository(mongo)
    deps.telemetry = mongodb.MongoTelemetryRepository(mongo)
    deps.templates = MongoTemplateRepository(mongo)
    deps.unit_of_work = MongoUnitOfWork(mongo)
    return deps


def _dispatcher_settings_from_env() -> DispatcherSettings:
    defaults = DispatcherSettings()
    return DispatcherSettings(
        poll_interval_ms=int_env("OUTBOX_POLL_INTERVAL_MS", defaults.poll_interval_ms),
        batch_size=int_env("OUTBOX_BATCH_SIZE", defaults.batch_size),
        lease_ms=int_env("OUTBOX_LEASE_MS", defaults.lease_ms),
    )
