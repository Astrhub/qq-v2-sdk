"""Report transport failures and QQ business errors."""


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


def unsupported(message="This capability is not implemented in the prototype."):
    """Report a capability the SDK does not implement."""
    return V2Error("unsupported", message, retcode=1404, status=501)


def not_ready():
    """Report that no active transport is available."""
    return V2Error(
        "transport_not_ready", "This client has no active QQ transport.", status=503
    )
