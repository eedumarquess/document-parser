"""Health check."""

from fastapi import APIRouter

from ...kernel.serialization import utc_now
from ..bootstrap import Api
from ..responses import HealthResponse
from .rendering import JsonResponse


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

    return router
