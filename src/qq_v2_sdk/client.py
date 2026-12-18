"""One QQ connection lifecycle and dispatch path for async applications."""

from __future__ import annotations

import asyncio
import inspect
import ssl
from collections.abc import Awaitable, Callable
from types import TracebackType
from typing import Literal, TypeVar

from .api import QQAPI
from .catalog import EVENT_NAMES
from .intents import Intents
from .protocol import RawEnvelope, RobotKey, TransportIdentity
from .transport import (
    MAX_AUTO_SHARDS,
    GatewayGroup,
    HTTPTransport,
    IdentifyBudget,
    Webhook,
)

_ClientT = TypeVar("_ClientT", bound="Client")
_Handler = TypeVar("_Handler", bound=Callable[[RawEnvelope], Awaitable[None]])
_HANDLERS = {name: f"on_{name.lower()}" for name in EVENT_NAMES}


class Client:
    """Manage QQ HTTP calls, WebSocket shards and an optional Webhook.

    Args:
        app_id: QQ application ID as a string.
        app_secret: Application secret for HTTP and callback verification.
        intents: WebSocket subscriptions, copied at construction. Defaults to Intents.default().
        shard_mode: Use QQ's shard count or one manually assigned shard.
        shard: Zero-based index and total count in manual mode.
        max_auto_shards: Reject larger automatic shard groups before connecting.
        ssl_context: TLS configuration shared by HTTP and WebSocket connections.
        environment: QQ API environment for this application.
    """

    def __init__(
        self,
        app_id: str,
        app_secret: str,
        *,
        intents: Intents | None = None,
        shard_mode: Literal["auto", "manual"] = "auto",
        shard: tuple[int, int] = (0, 1),
        max_auto_shards: int = MAX_AUTO_SHARDS,
        ssl_context: ssl.SSLContext | None = None,
        environment: Literal["production", "sandbox"] = "production",
    ) -> None:
        mask = Intents.default() if intents is None else intents
        identity = TransportIdentity(RobotKey(app_id, environment), int(mask), shard, shard_mode)
        self._secret = app_secret
        self._http = HTTPTransport(identity, app_secret, ssl_context=ssl_context)
        self._api = QQAPI(self._http)
        self._gateway = GatewayGroup(
            self._http, self, IdentifyBudget(), ssl_context=ssl_context, max_auto_shards=max_auto_shards,
        )
        self._webhook: Webhook | None = None
        self._runner: asyncio.Task[None] | None = None
        self._readers: set[asyncio.Task] = set()
        self._closed = False

    @property
    def http(self) -> HTTPTransport:
        """Return the HTTP transport owned by this client."""
        return self._http

    @property
    def api(self) -> QQAPI:
        """Return the named QQ endpoints bound to this client's transport."""
        return self._api

    def event(self, handler: _Handler) -> _Handler:
        """Register an async handler, replacing the same method on this instance.

        Args:
            handler: Coroutine named on_<event_lower> accepting one RawEnvelope.

        Returns:
            The original function, so it remains callable after decoration.
        """
        if not inspect.iscoroutinefunction(handler):
            raise TypeError("Event handlers must be async functions")
        if handler.__name__ not in _HANDLERS.values():
            raise ValueError(f"Unknown QQ event handler: {handler.__name__}")
        setattr(self, handler.__name__, handler)
        return handler

    async def accept(self, envelope: RawEnvelope) -> None:
        """Await the registered handler before the transport acknowledges delivery.

        Args:
            envelope: Original QQ dispatch. Unknown and unhandled events are ignored.
        """
        self._check_open()
        if envelope.payload.get("op") != 0:
            return
        name = _HANDLERS.get(envelope.payload.get("t"))
        handler = getattr(self, name, None) if name else None
        if handler is None:
            return
        reader = asyncio.current_task() if envelope.transport == "websocket" else None
        if reader is not None:
            self._readers.add(reader)
        try:
            await handler(envelope)
        finally:
            if reader is not None:
                self._readers.discard(reader)

    def _check_open(self) -> None:
        if self._closed:
            raise RuntimeError("Client is closed")

    def create_webhook(self) -> Webhook:
        """Return the client's shared callback verifier without opening a WebSocket."""
        self._check_open()
        if self._webhook is None:
            self._webhook = Webhook(self._http.identity.robot.appid, self._secret, self)
        return self._webhook

    async def __aenter__(self: _ClientT) -> _ClientT:
        """Open HTTP without starting the WebSocket gateway."""
        self._check_open()
        self._http.start()
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None,
    ) -> None:
        """Release all owned resources on context exit."""
        await self.close()

    async def start(self) -> None:
        """Run the gateway until closed, cancelled or stopped by a terminal error."""
        self._check_open()
        if self._runner is not None:
            raise RuntimeError("Client is already running")
        self._runner = asyncio.create_task(self._gateway.run(), name="qq-v2-gateway")
        try:
            await self._runner
        except asyncio.CancelledError:
            if not self._closed:
                raise
        finally:
            await self.close()

    async def close(self) -> None:
        """Stop callbacks, gateway tasks and HTTP. Closing again is safe."""
        self._closed = True
        self._secret = ""
        runner = self._runner
        try:
            if self._webhook is not None:
                await self._webhook.aclose()
        finally:
            try:
                await self._http.close()
            finally:
                if runner is not None and not runner.done():
                    # Cancel last so a reader can finish closing its own client.
                    runner.cancel()
                    if asyncio.current_task() not in self._readers:
                        await asyncio.wait({runner})

    def run(self) -> None:
        """Run the client in a new event loop. Use start() in an existing loop."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            asyncio.run(self.start())
        else:
            raise RuntimeError("Use await client.start() inside an event loop")
