from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException

from ...kernel.errors import ApplicationError
from ..bootstrap import Api
from ..responses import ErrorResponse
from .jobs import dev_convenience_router, jobs_router
from .operations_api import operations_router
from .rendering import handle_application_error, handle_http_exception, handle_invalid_request, render_error
from .request_context import TRACE_ID_HEADER
from .templates_api import templates_router
from .web_interface import add_web_interface

_TAGS = ["Jobs", "Results", "Operations", "Dead Letters", "Templates", "System"]


def create_app(api: Api) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            await api.start()
            yield
        finally:
            await api.stop()

    app = FastAPI(
        title="Document Parser API",
        description="HTTP API for document submission, status, results, advanced operations and "
        "local DX helpers.",
        version="1.0.0",
        openapi_tags=[{"name": tag} for tag in _TAGS],
        openapi_url="/docs-json",
        docs_url="/docs",
        redoc_url=None,
        lifespan=lifespan,
        responses={"4XX": {"model": ErrorResponse, "description": "Error envelope"}},
    )
    app.add_exception_handler(ApplicationError, handle_application_error)
    app.add_exception_handler(RequestValidationError, handle_invalid_request)
    app.add_exception_handler(HTTPException, handle_http_exception)

    @app.middleware("http")
    async def trace_request(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Every response carries the trace id, errors included."""
        trace_id = request.headers.get(TRACE_ID_HEADER) or str(uuid4())
        request.state.trace_id = trace_id
        try:
            response = await call_next(request)
        except Exception as error:
            await api.unexpected_errors.record(error, trace_id, f"{request.method} {request.url.path}")
            response = render_error(error)
        response.headers[TRACE_ID_HEADER] = trace_id
        return response

    app.include_router(jobs_router(api))
    if api.submit_and_wait is not None:
        app.include_router(dev_convenience_router(api.submit_and_wait))
    app.include_router(operations_router(api))
    app.include_router(templates_router(api))
    add_web_interface(app)
    return app
