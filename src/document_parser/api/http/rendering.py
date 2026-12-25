"""Responses and the single error envelope: {errorCode, message, metadata?}."""

from collections.abc import Sequence
from typing import Any

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.responses import Response

from ...kernel.constants import ErrorCode
from ...kernel.errors import ApplicationError, ValidationError
from ...kernel.serialization import Record, to_json
from ..responses import ErrorResponse


class JsonResponse(Response):
    """camelCase JSON, with dates in ISO-8601 and without the empty optional fields."""

    media_type = "application/json"

    def __init__(self, content: Record | Sequence[Record], status_code: int = 200) -> None:
        super().__init__(content, status_code)

    def render(self, content: Any) -> bytes:
        return to_json(content).encode()


def render_error(error: Exception) -> JsonResponse:
    if not isinstance(error, ApplicationError):
        # The message may hold internal details; the log has it, under the same trace id.
        body = ErrorResponse(error_code=ErrorCode.FATAL_FAILURE, message="Internal server error")
        return JsonResponse(body, 500)
    # The metadata of fatal failures has internal details, such as command lines.
    metadata = None if error.error_code == ErrorCode.FATAL_FAILURE else error.metadata
    body = ErrorResponse(error_code=error.error_code, message=error.message, metadata=metadata)
    return JsonResponse(body, error.http_status)


async def handle_application_error(_: Request, error: Exception) -> Response:
    return render_error(error)


async def handle_invalid_request(_: Request, error: Exception) -> Response:
    assert isinstance(error, RequestValidationError)
    issues = [
        {"location": ".".join(map(str, issue["loc"])), "message": issue["msg"]} for issue in error.errors()
    ]
    return render_error(ValidationError("Invalid request", {"issues": issues}))


async def handle_http_exception(_: Request, error: Exception) -> Response:
    """Raised by the framework itself: unknown route, method not allowed, malformed upload."""
    assert isinstance(error, HTTPException)
    code = ErrorCode.NOT_FOUND if error.status_code == 404 else ErrorCode.VALIDATION_ERROR
    return JsonResponse(ErrorResponse(error_code=code, message=str(error.detail)), error.status_code)
