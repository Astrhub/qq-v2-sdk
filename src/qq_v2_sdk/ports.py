"""Define interfaces for event delivery, requests and lifecycle management."""

from collections.abc import AsyncIterator, Callable, Mapping
from typing import Any, Protocol

from .protocol import RawEnvelope


class EventReceiver(Protocol):
    """Accept events before the transport acknowledges them."""

    async def accept(self, envelope: RawEnvelope) -> object:
        """Return only after the event is safe to acknowledge."""
        ...


class StreamingRequest(Protocol):
    """Expose the original Webhook request for signature verification."""

    @property
    def method(self) -> str:
        """Return the HTTP method used for the callback."""
        ...

    @property
    def headers(self) -> Mapping[str, str]:
        """Expose the signature and application headers."""
        ...

    def stream(self) -> AsyncIterator[bytes]:
        """Yield the original request body without decoding it."""
        ...


class HTTPPort(Protocol):
    """Send QQ requests through a caller-provided transport."""

    async def request(self, spec: Any, *, before_send: Callable | None = None) -> Any:
        """Run the optional guard before sending the request."""
        ...


class ProfilePort(Protocol):
    """Read and update profiles within a bot and conversation scope."""

    def get_member(self, robot: Any, scene: str, scope: str, user_id: str) -> dict:
        """Look up a member in the specified conversation."""
        ...

    def merge(
        self,
        robot: Any,
        scene: str,
        scope: str,
        user_id: str,
        fields: dict,
        *,
        source: str,
        as_of: float | None,
        received: float,
    ) -> bool:
        """Merge observed fields and record their source and observation time."""
        ...


class LifecyclePort(Protocol):
    """Control access to resources during shutdown."""

    def check(self) -> None:
        """Reject operations once the resource is unavailable."""
        ...

    async def close(self) -> None:
        """Release the resources owned by this component."""
        ...
