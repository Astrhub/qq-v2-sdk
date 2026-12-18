"""Injection boundaries for transport, ledger and profile services."""

from collections.abc import AsyncIterator, Callable, Mapping
from typing import Any, Protocol

from .protocol import RawEnvelope


class EventReceiver(Protocol):
    """Receive an event before advancing a shard or acknowledging a callback."""

    async def accept(self, envelope: RawEnvelope) -> object: ...


class StreamingRequest(Protocol):
    """Request surface used by ASGI Webhook handlers."""

    @property
    def method(self) -> str: ...

    @property
    def headers(self) -> Mapping[str, str]: ...

    def stream(self) -> AsyncIterator[bytes]: ...


class HTTPPort(Protocol):
    async def request(self, spec: Any, *, before_send: Callable | None = None) -> Any: ...


class ProfilePort(Protocol):
    def get_member(self, robot: Any, scene: str, scope: str, user_id: str) -> dict: ...
    def merge(self, robot: Any, scene: str, scope: str, user_id: str,
              fields: dict, *, source: str, as_of: float | None, received: float) -> bool: ...


class LifecyclePort(Protocol):
    def check(self) -> None: ...
    async def close(self) -> None: ...
