"""Report transport failures and QQ business errors."""

import math
import time
from collections.abc import Callable
from email.utils import parsedate_to_datetime

from .responses import MediaUpload


class V2Error(RuntimeError):
    """Describe a failed operation and its delivery status.

    Check `phase` before retrying a write: `result_unknown` means it may have succeeded.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retcode: int = 1400,
        status: int = 400,
        business_code=None,
        trace_id=None,
        retry_after=None,
        phase="not_sent",
        http_status=None,
        operation_id=None,
        details=None,
    ):
        super().__init__(message)
        self.code = code
        self.retcode = retcode
        self.status = status
        self.http_status = http_status
        self.business_code = business_code
        self.trace_id = trace_id
        self.retry_after = retry_after
        self.phase = phase
        self.operation_id = operation_id
        self.details = details
        self.upload: MediaUpload | None = None

    def as_dict(self):
        """Export the error with its QQ business code, trace ID and delivery phase."""
        return {
            "status": "failed",
            "retcode": self.retcode,
            "data": None,
            "code": self.code,
            "message": str(self),
            "business_code": self.business_code,
            "trace_id": self.trace_id,
            "http_status": self.http_status,
            "retry_after": self.retry_after,
            "phase": self.phase,
            "operation_id": self.operation_id,
            **({"details": self.details} if self.details is not None else {}),
        }

    @property
    def retry_after_seconds(self) -> float | None:
        """Express the Retry-After value as nonnegative seconds."""
        return retry_after_seconds(self.retry_after)


def retry_after_seconds(
    value: str | float | None, *, wall: Callable[[], float] = time.time
) -> float | None:
    """Convert a Retry-After delay or HTTP date to nonnegative seconds."""
    if value is None or isinstance(value, bool):
        return None
    try:
        delay = float(value)
    except (ValueError, TypeError, OverflowError):
        if not isinstance(value, str):
            return None
        try:
            delay = parsedate_to_datetime(value).timestamp() - wall()
        except (ValueError, TypeError, AttributeError, OverflowError):
            return None
    return max(0, delay) if math.isfinite(delay) else None


class APIError(V2Error):
    """Report a QQ API rejection without a more specific classification."""


class AuthError(APIError):
    """Report failed QQ authentication."""


class ForbiddenError(APIError):
    """Report a denied QQ permission or capability."""


class NotFoundError(APIError):
    """Report a missing QQ resource or endpoint."""


class BadRequestError(APIError):
    """Report a rejected QQ request."""


class RateLimitError(APIError):
    """Report a QQ rate limit."""


class PassiveReplyError(APIError):
    """Report a rejected passive reply."""


class WakeupError(APIError):
    """Report a rejected QQ wakeup message."""


class ServerError(APIError):
    """Report a QQ server failure."""


class NetworkError(V2Error):
    """Report a transport failure before a response was received."""


class ValidationError(V2Error):
    """Report invalid local input or an unusable request specification."""


def unsupported(message="This capability is not supported."):
    """Report a capability the SDK does not implement."""
    return V2Error("unsupported", message, retcode=1404, status=501)


def not_ready():
    """Report that no active transport is available."""
    return V2Error(
        "transport_not_ready", "This client has no active QQ transport.", status=503
    )
