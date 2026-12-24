"""Classifies attempt failures and decides between a retry and the dead letter queue."""

from dataclasses import dataclass

from ..kernel.constants import MAX_RETRY_ATTEMPTS, RETRY_DELAYS_MS, ErrorCode
from ..kernel.errors import ApplicationError

_RETRYABLE = (ErrorCode.TIMEOUT, ErrorCode.TRANSIENT_FAILURE)


@dataclass(frozen=True, slots=True)
class Retry:
    delay_ms: int
    next_attempt_number: int


@dataclass(frozen=True, slots=True)
class MoveToDeadLetter:
    reason_code: ErrorCode


def classify_attempt_failure(error: BaseException) -> ErrorCode:
    """TIMEOUT, TRANSIENT_FAILURE or FATAL_FAILURE; anything unknown is fatal."""
    if isinstance(error, ApplicationError) and error.error_code in _RETRYABLE:
        return error.error_code
    return ErrorCode.FATAL_FAILURE


def retry_delay_ms(attempt_number: int) -> int:
    return RETRY_DELAYS_MS[min(attempt_number, len(RETRY_DELAYS_MS)) - 1]


def decide_after_failure(attempt_number: int, classification: ErrorCode) -> Retry | MoveToDeadLetter:
    if classification == ErrorCode.FATAL_FAILURE:
        return MoveToDeadLetter(ErrorCode.FATAL_FAILURE)
    if attempt_number < MAX_RETRY_ATTEMPTS:
        return Retry(retry_delay_ms(attempt_number), attempt_number + 1)
    return MoveToDeadLetter(ErrorCode.TIMEOUT if classification == ErrorCode.TIMEOUT else ErrorCode.DLQ_ERROR)
