"""Health check and the operational view of a job, as JSON and as an HTML panel."""

from fastapi import APIRouter
from starlette.responses import HTMLResponse

from ...kernel.serialization import utc_now
from ..bootstrap import Api
from ..responses import HealthResponse, OperationalContext
from .panel import render_operational_panel
from .rendering import JsonResponse
from .request_context import Context


def operations_router(api: Api) -> APIRouter:
    router = APIRouter()

    @router.get("/health", tags=["System"], summary="Liveness", response_model=HealthResponse)
    async def health() -> JsonResponse:
        body = HealthResponse(
            service="document-parser-orchestrator-api",
            runtime_mode=api.runtime_mode,
            timestamp=utc_now(),
        )
        return JsonResponse(body)

    @router.get(
        "/v1/ops/jobs/{jobId}/context",
        tags=["Operations"],
        summary="Get the aggregated operational context for a job",
        response_model=OperationalContext,
    )
    async def get_context(jobId: str, context: Context) -> JsonResponse:
        return JsonResponse(await api.get_context.execute(jobId, context))

    @router.get("/ops/jobs/{jobId}", include_in_schema=False)
    async def get_panel(jobId: str, context: Context) -> HTMLResponse:
        return HTMLResponse(render_operational_panel(await api.get_context.execute(jobId, context)))

    return router
