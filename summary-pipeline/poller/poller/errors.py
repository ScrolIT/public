"""Typed failures and their classification into a stage and an error_code.

Shared by the local poller and the summarizer Lambda. The metric filters of
GitHub issue #87 match on error_code, so treat the codes as an interface:
renaming one silently empties the metric behind it. The poller's circuit
breaker (breaker.py) opens at once on some of them. The README lists them.
"""

from contextlib import contextmanager
from dataclasses import dataclass

import httpx
from botocore.exceptions import BotoCoreError, ClientError

UNKNOWN = "UNKNOWN"


class KnownFailure(Exception):
    """A failure that carries its own error_code. Subclasses also keep the
    builtin type callers caught before the failure had a type of its own."""

    error_code = UNKNOWN
    http_status = None


class JevHTTPError(KnownFailure, RuntimeError):
    error_code = "JEV_HTTP_ERROR"

    def __init__(self, status, detail):
        super().__init__(f"Jev HTTP {status}: {detail}")
        self.http_status = status


class JevAuthError(JevHTTPError):
    """HTTP 401: the API key is wrong, revoked or expired."""

    error_code = "JEV_AUTH_FAILED"


class JevBillingError(JevHTTPError):
    """HTTP 402: the account or the key has no credit left."""

    error_code = "JEV_BILLING_FAILED"


class JevInvalidResponse(KnownFailure, ValueError):
    error_code = "JEV_INVALID_RESPONSE"


class InvalidGeneration(KnownFailure, ValueError):
    """The model answered, but not with a complete summary in the schema."""

    error_code = "GENERATION_INVALID"


class SummaryAttemptsFailed(KnownFailure, ValueError):
    """No attempt produced a summary. __cause__ is the last attempt's error,
    which decides the error_code."""


class InvalidResult(KnownFailure, ValueError):
    """The result the poller built does not match the summarized schema."""

    error_code = "RESULT_INVALID"


class ModelServerUnhealthy(KnownFailure, RuntimeError):
    error_code = "MODEL_SERVER_UNHEALTHY"

    def __init__(self, message, http_status=None):
        super().__init__(message)
        self.http_status = http_status


@contextmanager
def failure_stage(name):
    """Record on an exception leaving the block which stage it came from. The
    innermost block wins."""
    try:
        yield
    except Exception as e:
        if getattr(e, "failure_stage", None) is None:
            e.failure_stage = name
        raise


@dataclass(frozen=True)
class Failure:
    stage: str
    error_code: str
    http_status: int | None = None
    aws_error_code: str | None = None


def classify_failure(exc, default_stage):
    """The stage and error_code to log for an exception; UNKNOWN when nothing here names it."""
    stage = getattr(exc, "failure_stage", None) or default_stage
    if isinstance(exc, SummaryAttemptsFailed) and exc.__cause__ is not None:
        exc = exc.__cause__
    if isinstance(exc, KnownFailure):
        return Failure(stage, exc.error_code, exc.http_status)
    if isinstance(exc, ClientError):
        response = exc.response
        return Failure(
            stage,
            "AWS_API_ERROR",
            response.get("ResponseMetadata", {}).get("HTTPStatusCode"),
            response.get("Error", {}).get("Code"),
        )
    if isinstance(exc, BotoCoreError):
        return Failure(stage, "AWS_API_ERROR", aws_error_code=type(exc).__name__)
    if isinstance(exc, TimeoutError):
        # Raised by the poller's own deadlines; httpx timeouts are a separate type.
        return Failure(stage, "DEADLINE_EXCEEDED")
    if isinstance(exc, httpx.HTTPError):
        # Jev and the summary model both go through httpx, so the stage tells them apart.
        server = "JEV" if stage == "verification" else "LLM"
        if isinstance(exc, httpx.HTTPStatusError):
            status = exc.response.status_code
            kind = {401: "AUTH_FAILED", 402: "BILLING_FAILED"}.get(status, "HTTP_ERROR")
            return Failure(stage, f"{server}_{kind}", status)
        if isinstance(exc, httpx.TimeoutException):
            return Failure(stage, f"{server}_TIMEOUT")
        if isinstance(exc, httpx.TransportError):
            return Failure(stage, f"{server}_CONNECTION_ERROR")
    return Failure(stage, UNKNOWN)
