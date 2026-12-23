"""Deliver read-only QQ events to independent subscribers."""

import asyncio
import copy
import json
import math
import sys
from dataclasses import dataclass
from inspect import iscoroutinefunction as _inspect_iscoroutinefunction
from types import MappingProxyType
from typing import Any, cast

from ._timeout import timeout
from .catalog import EVENT_INTENTS, EVENT_NAMES
from .errors import V2Error, ValidationError
from .event_types import SHAPES, TypedNotice, invalid_fields, missing_fields

_is_async_callback = (
    _inspect_iscoroutinefunction
    if sys.version_info >= (3, 13)
    else asyncio.iscoroutinefunction
)


class _UnsafeEventPayload(ValidationError):
    """Flag an event body that must be omitted from typed dispatch."""


def validate_event(payload):
    """Reject unsupported values and events that exceed nesting or size limits."""
    if not isinstance(payload, dict):
        raise ValidationError("invalid_sdk_event", "SDK dispatch must be an object.")
    pending = [(payload, 0)]
    nodes = 1
    while pending:
        value, depth = pending.pop()
        if isinstance(value, dict):
            children = value.values()
        elif isinstance(value, list):
            children = value
        else:
            if type(value) is float and not math.isfinite(value):
                raise _UnsafeEventPayload(
                    "invalid_sdk_event", "SDK dispatch contains a non-finite number."
                )
            if type(value) not in (str, int, float, bool, type(None)):
                raise ValidationError(
                    "invalid_sdk_event", "SDK dispatch contains an unsupported value."
                )
            continue

        # Count children before extending the work list so wide arrays stay bounded.
        nodes += len(children)
        if nodes > 4096 or (depth >= 32 and children):
            raise _UnsafeEventPayload(
                "invalid_sdk_event", "SDK dispatch structure exceeds its bound."
            )
        pending.extend((item, depth + 1) for item in children)


def freeze(value: Any) -> Any:
    """Make nested event mappings and sequences read-only."""
    if isinstance(value, dict):
        return MappingProxyType({key: freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(freeze(item) for item in value)
    return value


@dataclass(frozen=True)
class EventContext:
    """Record where and when an event arrived and whether it was recovered."""

    platform_id: str
    appid: str
    environment: str
    generation: str
    transport: str | None
    shard: tuple[int, int] | None
    session_id: str | None
    received_at: float
    receipt: int
    recovered: bool = False
    core_state: str = "done"
    host_state: str = "pending"


class NativeEvent:
    """Expose a read-only event payload with routing and validation details."""

    def __init__(
        self,
        payload: dict,
        context: EventContext,
        client: Any = None,
        reply_context: Any = None,
        diagnostic=None,
    ):
        validate_event(payload)
        self._payload = freeze(payload)
        self.context = context
        self.diagnostic = diagnostic
        self.client = client
        self.reply_context = reply_context
        self.id = payload.get("id")
        self.key = (
            (context.appid, context.environment, self.id)
            if isinstance(self.id, str) and self.id
            else (
                context.appid,
                context.environment,
                context.platform_id,
                context.generation,
                context.receipt,
            )
        )
        self.op = payload.get("op")
        self.s = payload.get("s")
        self.t = payload.get("t")
        self.d = self._payload.get("d")
        name = self.t if isinstance(self.t, str) and self.op == 0 else None
        self.known = diagnostic is None and name in EVENT_NAMES
        self.intent = EVENT_INTENTS.get(name) if name is not None else None
        self.shape = SHAPES.get(name) if name is not None and self.known else None
        if name is not None and self.shape:
            self.schema_missing = missing_fields(name, payload.get("d"))
            self.schema_invalid = invalid_fields(name, payload.get("d"))
        else:
            self.schema_missing = self.schema_invalid = ()
        self.schema_valid = (
            self.known and not self.schema_missing and not self.schema_invalid
        )

    @property
    def payload(self):
        """Access the original fields without copying or mutating them."""
        return self._payload

    @property
    def typed(self) -> TypedNotice | None:
        """Return a detached dispatch if its fields pass validation, or None otherwise."""
        if not self.schema_valid:
            return None
        payload = self.raw()
        return cast(TypedNotice, {"t": self.t, "d": payload["d"]})

    def raw(self) -> dict[str, Any]:
        """Copy the entire payload into mutable mappings and lists."""
        return thaw(self._payload)


def thaw(value: Any) -> Any:
    """Copy frozen mappings and tuples into mutable mappings and lists."""
    if isinstance(value, MappingProxyType):
        return {key: thaw(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [thaw(item) for item in value]
    return value


_STOP = object()


class Subscription:
    """Consume matching events through a callback or an async iterator."""

    def __init__(
        self, bus, names, callback, owner, capacity, timeout, include_recovered
    ):
        self.bus, self.names, self.callback, self.owner = (
            bus,
            frozenset(names),
            callback,
            owner,
        )
        self.queue = asyncio.Queue(maxsize=capacity)
        self.timeout, self.include_recovered = timeout, include_recovered
        self.closed = False
        self.gap = None
        self.failures = 0
        self.bytes = 0
        self.task: asyncio.Task | None = None

    def _has_capacity(self, size: int) -> bool:
        """Return whether an event of `size` bytes fits in the queue and byte budget."""
        return (
            not self.closed
            and not self.bus.closed
            and not self.queue.full()
            and self.bus.queued_bytes + size <= self.bus.max_bytes
        )

    def _enqueue(self, event, size: int) -> None:
        if self.closed or self.bus.closed:
            return
        if not self._has_capacity(size):
            self._stop("subscription_gap")
            return
        self.queue.put_nowait((event, size))
        self.bytes += size
        self.bus.queued_bytes += size
        if self.callback is not None and self.task is None:
            self.task = asyncio.create_task(self._run(), name="qq-v2-sdk-observer")
            self.bus._tasks.add(self.task)
            self.task.add_done_callback(self.bus._tasks.discard)

    async def _run(self):
        while not self.closed:
            event, size = await self.queue.get()
            self.bytes -= size
            self.bus.queued_bytes -= size
            try:
                async with timeout(self.timeout):
                    await self.callback(event)
            except asyncio.CancelledError:
                if not self.closed and not self.bus.closed:
                    self.failures += 1
                    self.bus.failures += 1
                    self._stop("subscription_gap")
                raise
            except Exception as exc:  # noqa: BLE001 - Isolate subscriber failures without logging callback data.
                self.failures += 1
                self.bus.failures += 1
                self.bus._report(self, exc)
            finally:
                self.queue.task_done()

    def _stop(self, reason=None):
        if self.closed:
            return
        self.closed = True
        self.gap = reason
        self.bus.subscriptions.discard(self)
        while not self.queue.empty():
            _, size = self.queue.get_nowait()
            self.bytes -= size
            self.bus.queued_bytes -= size
            self.queue.task_done()
        if self.callback is None:
            self.queue.put_nowait((_STOP, 0))
        elif self.task is not None and self.task is not asyncio.current_task():
            self.task.cancel()
        if reason:
            self.bus.gaps += 1
            self.bus._report(
                self,
                V2Error(
                    reason,
                    "The event subscription has a delivery gap.",
                    status=503,
                ),
            )

    async def close(self):
        """Discard queued events and stop the subscription worker."""
        self._stop()
        if self.task and self.task is not asyncio.current_task():
            await asyncio.gather(self.task, return_exceptions=True)

    async def __aiter__(self):
        """Yield queued events until the stream closes."""
        if self.callback:
            raise ValidationError(
                "invalid_subscription", "Callback subscriptions are not event streams."
            )
        try:
            while not self.closed:
                event, size = await self.queue.get()
                if event is _STOP:
                    self.queue.task_done()
                    break
                self.bytes -= size
                self.bus.queued_bytes -= size
                self.queue.task_done()
                yield event
        finally:
            await self.close()


class EventBus:
    """Distribute live events without waiting for individual subscribers.

    A full queue or exhausted byte budget closes the affected subscription
    with `subscription_gap` instead of silently dropping an event.
    """

    def __init__(
        self,
        guard=lambda: None,
        *,
        owner_guard=lambda owner: None,
        capacity=32,
        max_bytes=16 * 1024 * 1024,
        progress=None,
    ):
        self.guard, self.owner_guard, self._progress = guard, owner_guard, progress
        self.capacity, self.max_bytes = capacity, max_bytes
        self.subscriptions = set()
        self.queued_bytes = 0
        self.gaps = 0
        self.failures = 0
        self.closed = False
        self._tasks: set[asyncio.Task] = set()

    def _report(self, sub: Subscription, exc: Exception) -> None:
        """Let clients report delivery failures in addition to the counters."""

    def progress(self, receipt):
        """Look up receipt progress using the configured provider."""
        self.guard()
        if self.closed:
            raise V2Error("service_stopped", "SDK observer is closed.", status=503)
        if self._progress is None:
            raise V2Error(
                "progress_unavailable",
                "No raw inbox is attached to this event bus.",
                status=503,
            )
        return self._progress(receipt)

    def subscribe(
        self,
        names,
        *,
        callback=None,
        owner,
        capacity=64,
        timeout: float = 5,
        include_recovered=False,
    ):
        """Subscribe to matching events for one owner.

        Use `*` for all live events and `include_recovered` for restored events.
        Omit `callback` to iterate with `async for`. Set `capacity` to 1 through 64
        events and `timeout` to a positive value of at most 60 seconds.
        """
        self.guard()
        if self.closed:
            raise V2Error("service_stopped", "SDK observer is closed.", status=503)
        if (
            not isinstance(names, (set, frozenset, list, tuple))
            or not names
            or any(
                not isinstance(name, str) or name not in EVENT_NAMES | {"*"}
                for name in names
            )
            or owner is None
            or type(capacity) is not int
            or not 1 <= capacity <= 64
            or type(timeout) not in (int, float)
            or not 0 < timeout <= 60
            or type(include_recovered) is not bool
            or callback is not None
            and not _is_async_callback(callback)
        ):
            raise ValidationError(
                "invalid_subscription",
                "Use an owner, known event names and an async callback.",
            )
        self.owner_guard(owner)
        if len(self.subscriptions) >= self.capacity:
            raise V2Error(
                "subscription_capacity", "SDK subscription limit reached.", status=503
            )
        sub = Subscription(
            self, names, callback, owner, capacity, timeout, include_recovered
        )
        self.subscriptions.add(sub)
        return sub

    def stream(self, names, *, owner, include_recovered=False):
        """Subscribe to an async stream of matching events."""
        return self.subscribe(names, owner=owner, include_recovered=include_recovered)

    def publish(self, event, *, raw_only=False):
        """Queue an event for matching subscribers.

        Set `raw_only` to restrict delivery to wildcard subscriptions.
        """
        self.guard()
        if self.closed:
            return
        if not self.subscriptions:
            return
        size = len(json.dumps(event.raw(), ensure_ascii=False).encode())
        for sub in tuple(self.subscriptions):
            if (
                sub.closed
                or raw_only
                and "*" not in sub.names
                or event.t not in sub.names
                and "*" not in sub.names
                or event.context.recovered
                and not sub.include_recovered
            ):
                continue
            # Check capacity before binding so rejected events never create owner views.
            if not sub._has_capacity(size):
                sub._stop("subscription_gap")
                continue
            delivered = event
            if event.client is not None:
                delivered = copy.copy(event)
                delivered.client = event.client.with_options(owner=sub.owner)
            sub._enqueue(delivered, size)

    def close_owner(self, owner):
        """Stop all subscriptions belonging to the given owner."""
        for sub in tuple(self.subscriptions):
            if sub.owner is owner:
                sub._stop()

    def invalidate(self):
        """Stop accepting events and cancel subscriptions without waiting for workers."""
        self.closed = True
        for sub in tuple(self.subscriptions):
            sub._stop()

    def diagnostics(self):
        """Report subscriber counts, queue usage, delivery gaps and callback failures."""
        return {
            "subscriptions": len(self.subscriptions),
            "queued_bytes": self.queued_bytes,
            "gaps": self.gaps,
            "failures": self.failures,
        }

    async def close(self):
        """Stop delivery and wait for active subscription workers to exit."""
        self.invalidate()
        current = asyncio.current_task()
        tasks = [task for task in self._tasks if task is not current]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
