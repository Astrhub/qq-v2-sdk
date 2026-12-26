"""Expose immutable runtime diagnostics without request payloads or credentials."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

__all__ = (
    "ClientDiagnostics",
    "DiagnosticFailure",
    "GatewayDiagnostics",
    "GatewayGroupDiagnostics",
    "HTTPDiagnostics",
)


MAX_DIAGNOSTIC_COUNT = 2**63 - 1


@dataclass(frozen=True, slots=True)
class DiagnosticFailure:
    """Describe a failure using fields that contain no request or response body."""

    code: str | None = None
    status: int | None = None
    http_status: int | None = None
    business_code: int | None = None
    phase: str | None = None
    trace_id: str | None = None
    operation_id: str | None = None


@dataclass(frozen=True, slots=True)
class HTTPDiagnostics:
    """Describe HTTP activity and authentication state without credentials."""

    closed: bool
    active_requests: int
    upload_tasks: int
    token_cached: bool
    token_refreshing: bool
    request_count: int
    retry_count: int
    token_refresh_count: int
    last_error: DiagnosticFailure | None = None

    @property
    def last_failure(self) -> DiagnosticFailure | None:
        """Return the latest sanitized HTTP failure."""
        return self.last_error


@dataclass(frozen=True, slots=True)
class GatewayDiagnostics:
    """Describe one WebSocket shard without exposing its session identifier."""

    state: str
    online: bool
    connected: bool
    shard: tuple[int, int]
    session_id_present: bool
    attempts: int
    heartbeat_ack_age: float | None
    last_failure: DiagnosticFailure | None = None


@dataclass(frozen=True, slots=True)
class GatewayGroupDiagnostics:
    """Describe the gateway group and its immutable per-shard snapshots."""

    state: str
    online: bool
    connected: int
    shard: tuple[int, int] | None
    session_id_present: bool
    attempts: int
    heartbeat_ack_age: float | None
    shards: tuple[GatewayDiagnostics, ...]
    last_failure: DiagnosticFailure | None = None


@dataclass(frozen=True, slots=True)
class ClientDiagnostics:
    """Describe client lifecycle state and its HTTP and gateway snapshots."""

    closed: bool
    ready: bool
    setup_in_progress: bool
    http: HTTPDiagnostics
    gateway: GatewayGroupDiagnostics


def bounded_increment(value: int) -> int:
    """Increment a diagnostic counter without allowing it to grow forever."""
    return value if value >= MAX_DIAGNOSTIC_COUNT else value + 1


def snapshot_failure(
    failure: object, *, forbidden: tuple[str, ...] = ()
) -> DiagnosticFailure | None:
    """Copy only safe scalar failure fields into an immutable snapshot."""
    if failure is None:
        return None

    def value(name: str) -> object:
        if isinstance(failure, Mapping):
            return failure.get(name)
        return getattr(failure, name, None)

    def integer(name: str) -> int | None:
        item = value(name)
        return item if type(item) is int else None

    def text(name: str) -> str | None:
        item = value(name)
        if not isinstance(item, str) or not 1 <= len(item) <= 128:
            return None
        if not all(32 <= ord(char) < 127 for char in item):
            return None
        if any(secret and secret in item for secret in forbidden):
            return None
        return item

    return DiagnosticFailure(
        code=text("code"),
        status=integer("status"),
        http_status=integer("http_status"),
        business_code=integer("business_code"),
        phase=text("phase"),
        trace_id=text("trace_id"),
        operation_id=text("operation_id"),
    )
