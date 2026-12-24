import os
from collections.abc import AsyncIterator
from uuid import uuid4

import pytest

from document_parser.infrastructure.dependencies import Dependencies, dependencies_from_env
from document_parser.infrastructure.runtime import RuntimeResources

from .real_infra import remove_real_data

_OPT_IN = {"real_infra": "RUN_REAL_INFRA_TESTS", "native_pdf": "RUN_NATIVE_PDF_TESTS"}


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for marker, variable in _OPT_IN.items():
        if os.environ.get(variable) == "true":
            continue
        skip = pytest.mark.skip(reason=f"set {variable}=true to run")
        for item in items:
            if marker in item.keywords:
                item.add_marker(skip)


@pytest.fixture
def real_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configuration of the `real` mode for the services of docker-compose.yml.

    The database, queue and bucket are unique, so tests never touch local data nor each other.
    """
    name = f"test-{uuid4().hex[:12]}"
    mongodb_port = os.environ.get("MONGODB_PORT", "27017")
    rabbitmq_port = os.environ.get("RABBITMQ_PORT", "5672")
    for variable, value in {
        "DOCUMENT_PARSER_RUNTIME_MODE": "real",
        "MONGODB_URI": f"mongodb://localhost:{mongodb_port}/{name}?directConnection=true",
        "RABBITMQ_URL": f"amqp://guest:guest@localhost:{rabbitmq_port}",
        "RABBITMQ_QUEUE_PROCESSING_REQUESTED": name,
        "MINIO_ENDPOINT": "localhost",
        "MINIO_PORT": os.environ.get("MINIO_HOST_PORT", "9000"),
        "MINIO_USE_SSL": "false",
        "MINIO_ACCESS_KEY": "minio",
        "MINIO_SECRET_KEY": "minio123",
        "MINIO_BUCKET_ORIGINALS": name,
        "OUTBOX_POLL_INTERVAL_MS": "50",
    }.items():
        monkeypatch.setenv(variable, value)


@pytest.fixture
async def real_deps(real_env: None) -> AsyncIterator[Dependencies]:
    resources = RuntimeResources()
    yield dependencies_from_env("real", "document-parser-test", resources)
    await remove_real_data()
    await resources.close_all()
