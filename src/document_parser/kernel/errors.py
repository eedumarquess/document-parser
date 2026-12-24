"""Application errors: each one knows its error code and HTTP status."""

from collections.abc import Mapping
from typing import Any

from .constants import ErrorCode


class ApplicationError(Exception):
    def __init__(
        self,
        error_code: ErrorCode,
        message: str,
        http_status: int,
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.http_status = http_status
        self.metadata = None if metadata is None else dict(metadata)


class ValidationError(ApplicationError):
    def __init__(self, message: str, metadata: Mapping[str, Any] | None = None) -> None:
        super().__init__(ErrorCode.VALIDATION_ERROR, message, 400, metadata)


class AuthorizationError(ApplicationError):
    def __init__(self, message: str = "Actor is not allowed to perform this action") -> None:
        super().__init__(ErrorCode.AUTHORIZATION_ERROR, message, 403)


class NotFoundError(ApplicationError):
    def __init__(self, message: str, metadata: Mapping[str, Any] | None = None) -> None:
        super().__init__(ErrorCode.NOT_FOUND, message, 404, metadata)


class ConflictError(ApplicationError):
    def __init__(self, message: str, metadata: Mapping[str, Any] | None = None) -> None:
        super().__init__(ErrorCode.CONFLICT, message, 409, metadata)


class TransientFailureError(ApplicationError):
    def __init__(self, message: str, metadata: Mapping[str, Any] | None = None) -> None:
        super().__init__(ErrorCode.TRANSIENT_FAILURE, message, 503, metadata)


class FatalFailureError(ApplicationError):
    def __init__(self, message: str, metadata: Mapping[str, Any] | None = None) -> None:
        super().__init__(ErrorCode.FATAL_FAILURE, message, 500, metadata)


class TimeoutFailureError(ApplicationError):
    def __init__(self, message: str, metadata: Mapping[str, Any] | None = None) -> None:
        super().__init__(ErrorCode.TIMEOUT, message, 504, metadata)


def error_message(error: BaseException, fallback: str = "Unexpected failure") -> str:
    return str(error) or fallback
