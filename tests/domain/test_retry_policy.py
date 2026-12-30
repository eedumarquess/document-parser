from functools import partial

import pytest

from document_parser.kernel.constants import ErrorCode
from document_parser.kernel.errors import (
    FatalFailureError,
    NotFoundError,
    TimeoutFailureError,
    TransientFailureError,
)
from document_parser.kernel.records import TemplateChoice
from document_parser.processing.compatibility_key import build_compatibility_key
from document_parser.processing.retry_policy import (
    MoveToDeadLetter,
    Retry,
    classify_attempt_failure,
    decide_after_failure,
    retry_delay_ms,
)


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (TimeoutFailureError("slow"), ErrorCode.TIMEOUT),
        (TransientFailureError("offline"), ErrorCode.TRANSIENT_FAILURE),
        (FatalFailureError("broken"), ErrorCode.FATAL_FAILURE),
        (NotFoundError("missing"), ErrorCode.FATAL_FAILURE),
        (RuntimeError("unknown"), ErrorCode.FATAL_FAILURE),
    ],
)
def test_classifies_failures(error: Exception, expected: ErrorCode) -> None:
    assert classify_attempt_failure(error) == expected


def test_retries_with_backoff_until_the_limit() -> None:
    assert decide_after_failure(1, ErrorCode.TRANSIENT_FAILURE) == Retry(2000, 2)
    assert decide_after_failure(2, ErrorCode.TIMEOUT) == Retry(4000, 3)
    assert [retry_delay_ms(attempt) for attempt in (1, 2, 3, 9)] == [2000, 4000, 8000, 8000]


def test_fatal_or_exhausted_failures_go_to_the_dead_letter_queue() -> None:
    assert decide_after_failure(1, ErrorCode.FATAL_FAILURE) == MoveToDeadLetter(ErrorCode.FATAL_FAILURE)
    assert decide_after_failure(3, ErrorCode.TRANSIENT_FAILURE) == MoveToDeadLetter(ErrorCode.DLQ_ERROR)
    assert decide_after_failure(3, ErrorCode.TIMEOUT) == MoveToDeadLetter(ErrorCode.TIMEOUT)


def test_compatibility_key_format() -> None:
    build_key = partial(
        build_compatibility_key,
        hash="sha256:abc",
        requested_mode="STANDARD",
        pipeline_version="git-sha",
        output_version="1.0.0",
    )
    assert build_key(template=None) == "sha256:abc:STANDARD:git-sha:1.0.0"
    choice = TemplateChoice(template_id="template-1", template_version=2)
    assert build_key(template=choice) == "sha256:abc:STANDARD:git-sha:1.0.0:template-1:2"
