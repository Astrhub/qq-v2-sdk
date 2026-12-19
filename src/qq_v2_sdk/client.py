"""Connect a QQ bot and dispatch events to async handlers."""

from __future__ import annotations

import asyncio
import copy
import ssl
from collections.abc import Awaitable, Callable
from dataclasses import replace
from types import TracebackType
from typing import Any, Literal, TypeVar

from .api import QQAPI
from .catalog import EVENT_NAMES
from .errors import V2Error
from .events import _is_async_callback, _UnsafeEventPayload
from .intents import Intents
from .models import GenericEvent, parse_event
from .models.parser import _parse_unhandled
from .protocol import RawEnvelope, RobotKey, TransportIdentity
from .replies import ReplySequenceStore
from .transport import (
    MAX_AUTO_SHARDS,
    GatewayGroup,
    HTTPTransport,
    IdentifyBudget,
    TransportConfig,
    Webhook,
)

_ClientT = TypeVar("_ClientT", bound="Client")
_Handler = TypeVar("_Handler", bound=Callable[[Any], Awaitable[None]])
_HANDLERS = {name: f"on_{name.lower()}" for name in EVENT_NAMES}


def _copy_payload(payload: dict) -> dict:
    """Isolate the raw hook without recursing through deeply nested JSON."""
    result = payload.copy()
    copies: dict[int, Any] = {id(payload): result}
    pending: list[Any] = [result]
    while pending:
        target = pending.pop()
        items = target.items() if isinstance(target, dict) else enumerate(target)
        for key, value in items:
            if type(value) in (str, int, float, bool, type(None)):
                continue
            if type(value) not in (dict, list):
                target[key] = copy.deepcopy(value, copies)
                continue
            identity = id(value)
            if identity not in copies:
                copies[identity] = value.copy()
                pending.append(copies[identity])
            target[key] = copies[identity]
    return result


class Client:
    """Manage HTTP, WebSocket and Webhook resources for one bot.

    Args:
        intents: Choose subscriptions before creating the client; it copies the mask.
        shard_mode: Use `auto` for QQ's recommendation or `manual` for one shard.
        shard: Supply the zero-based index and total count in manual mode.
        max_auto_shards: Refuse the entire group if QQ recommends more shards.
        ssl_context: Share TLS settings between HTTP and WebSocket connections.
        environment: Use `production`; the SDK rejects sandbox requests.
        transport_config: Share concurrency and timeout limits with the HTTP and Webhook transports.
        event_mode: Pass raw envelopes by default or typed models to named handlers.
        reply_sequencer: Share sequence allocation across API views; defaults to in-memory state.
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
        transport_config: TransportConfig | None = None,
        event_mode: Literal["raw", "typed"] = "raw",
        reply_sequencer: ReplySequenceStore | None = None,
    ) -> None:
        if event_mode not in ("raw", "typed"):
            raise ValueError('event_mode must be "raw" or "typed"')
        mask = Intents.default() if intents is None else intents
        identity = TransportIdentity(
            RobotKey(app_id, environment), int(mask), shard, shard_mode
        )
        self._secret = app_secret
        self._http = HTTPTransport(
            identity,
            app_secret,
            ssl_context=ssl_context,
            transport_config=transport_config,
        )
        self._api = QQAPI(self._http, reply_sequencer=reply_sequencer)
        self._gateway = GatewayGroup(
            self._http,
            self,
            IdentifyBudget(),
            ssl_context=ssl_context,
            max_auto_shards=max_auto_shards,
        )
        self._webhook: Webhook | None = None
        self._runner: asyncio.Task[None] | None = None
        self._readers: set[asyncio.Task] = set()
        self._event_mode = event_mode
        self._closed = False

    @property
    def http(self) -> HTTPTransport:
        """Access the HTTP transport managed by this client."""
        return self._http

    @property
    def api(self) -> QQAPI:
        """Call QQ endpoints through the shared HTTP connection pool."""
        return self._api

    def event(self, handler: _Handler) -> _Handler:
        """Register an async handler for a QQ dispatch.

        Name the handler after the event, such as `on_ready` for `READY`.
        It receives one `RawEnvelope` in `raw` mode or one parsed model in `typed` mode,
        and overrides the matching method on this instance. `on_raw_event` always receives a
        `RawEnvelope`; `on_unknown_event` is only available in `typed` mode.
        """
        if not _is_async_callback(handler):
            raise TypeError("Event handlers must be async functions")
        name = handler.__name__
        if (
            name != "on_raw_event"
            and name not in _HANDLERS.values()
            and not (self._event_mode == "typed" and name == "on_unknown_event")
        ):
            raise ValueError(f"Unknown QQ event handler: {handler.__name__}")
        setattr(self, handler.__name__, handler)
        return handler

    async def accept(self, envelope: RawEnvelope) -> None:
        """Wait for the raw hook and matching handler before acknowledging delivery.

        Pass a deep copy of the payload to `on_raw_event` for every `op=0` dispatch.

        Raises:
            V2Error: If a dispatch fails validation for a registered typed handler
                and there is no `on_unknown_event` fallback.
        """
        self._check_open()
        op = envelope.payload.get("op")
        if type(op) is not int or op != 0:
            return
        raw_hook = getattr(self, "on_raw_event", None)
        event_name = envelope.payload.get("t")
        name = _HANDLERS.get(event_name) if isinstance(event_name, str) else None
        handler = getattr(self, name, None) if name else None
        generic_handler = (
            getattr(self, "on_unknown_event", None)
            if self._event_mode == "typed"
            else None
        )
        if raw_hook is None and handler is None and generic_handler is None:
            return
        reader = asyncio.current_task() if envelope.transport == "websocket" else None
        if reader is not None:
            self._readers.add(reader)
        try:
            if raw_hook is not None:
                raw_envelope = replace(
                    envelope, payload=_copy_payload(envelope.payload)
                )
                await raw_hook(raw_envelope)
                # Events skipped here were never handled, so they must stay unacknowledged.
                if self._closed:
                    raise asyncio.CancelledError
            if self._event_mode == "raw":
                if handler is not None:
                    await handler(envelope)
                return
            if handler is None and generic_handler is None:
                return
            try:
                if handler is None:
                    event = _parse_unhandled(envelope, self._api)
                    if event is None:
                        return
                else:
                    event = parse_event(envelope, self._api)
            except _UnsafeEventPayload:
                if generic_handler is None:
                    raise
                event = GenericEvent._limited(envelope, self._api)
            if isinstance(event, GenericEvent):
                if generic_handler is not None:
                    await generic_handler(event)
                else:
                    raise V2Error(
                        "invalid_typed_event",
                        f"Expected a typed model for {name}, got GenericEvent.",
                        status=422,
                        details={
                            "event": event_name,
                            "missing": list(event.schema_missing),
                            "invalid": list(event.schema_invalid),
                        },
                    )
                return
            if handler is not None:
                await handler(event)
        finally:
            if reader is not None:
                self._readers.discard(reader)

    def _check_open(self) -> None:
        if self._closed:
            raise RuntimeError("Client is closed")

    def create_webhook(self) -> Webhook:
        """Return the shared Webhook without opening a WebSocket connection."""
        self._check_open()
        if self._webhook is None:
            self._webhook = Webhook(
                self._http.identity.robot.appid,
                self._secret,
                self,
                transport_config=self._http.transport_config,
            )
        return self._webhook

    async def __aenter__(self: _ClientT) -> _ClientT:
        """Open the HTTP pool without starting the WebSocket gateway."""
        self._check_open()
        self._http.start()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Close the client when the context exits."""
        await self.close()

    async def start(self) -> None:
        """Run the WebSocket gateway until shutdown, cancellation or a terminal failure."""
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
        """Stop the Webhook and gateway and close the HTTP pool."""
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
        """Run the client in a new event loop.

        Use `await client.start()` if an event loop is already running.
        """
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            asyncio.run(self.start())
        else:
            raise RuntimeError("Use await client.start() inside an event loop")
