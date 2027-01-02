"""Fixtures of the end-to-end tests."""

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from typing import Any

import httpx
import pytest

from document_parser.api.bootstrap import Api, ApiOptions, build_api
from document_parser.api.http.app import create_app
from document_parser.infrastructure.dependencies import Dependencies
from document_parser.infrastructure.memory_adapters import InMemoryJobPublisher
from document_parser.kernel.observability import InMemoryLogging
from document_parser.processing.outbox import DispatcherSettings
from document_parser.worker.bootstrap import WorkerOptions, build_worker

from ..support import (
    FixedClock,
    IncrementalIds,
    count_fake_pages,
    text_worker_options,
)
from .server import EchoExtraction, Server, StartServer


@pytest.fixture
async def start() -> AsyncIterator[StartServer]:
    async with AsyncExitStack() as stack:

        async def start_server(
            *, publisher: Any = None, worker: WorkerOptions | None = None, **options: Any
        ) -> Server:
            queue = InMemoryJobPublisher()
            clock = FixedClock()
            deps = Dependencies(
                clock=clock,
                ids=IncrementalIds(),
                publisher=publisher or queue,
                logging=InMemoryLogging(),
                dispatcher=DispatcherSettings(poll_interval_ms=5),
            )
            worker_options = worker or text_worker_options(extraction=EchoExtraction())
            built_worker = build_worker(deps, worker_options)
            queue.subscribe(built_worker.process_job.execute)
            api: Api = build_api(deps, ApiOptions(**({"count_pdf_pages": count_fake_pages} | options)))
            await api.start()
            stack.push_async_callback(api.stop)
            http = await stack.enter_async_context(
                httpx.AsyncClient(transport=httpx.ASGITransport(create_app(api)), base_url="http://api")
            )
            return Server(deps, http, built_worker, clock)

        yield start_server


@pytest.fixture
async def server(start: StartServer) -> Server:
    result: Server = await start()
    return result
