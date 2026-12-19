"""Share in-flight uploads and retain bounded, expiring media receipts."""

import asyncio
from collections import OrderedDict
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

from .errors import V2Error
from .protocol import RobotKey
from .responses import MediaUpload

MediaKey = tuple[RobotKey, str, str, str, str, str]
_Key = TypeVar("_Key")
_Result = TypeVar("_Result")


@dataclass(slots=True)
class Flight(Generic[_Result]):
    task: asyncio.Task[_Result]
    waiters: int = 0
    stopped: bool = False
    phase: str = "not_sent"


def _waiter_result(task: asyncio.Task[_Result], operation_id: str | None) -> _Result:
    try:
        return task.result()
    except V2Error as exc:
        if exc.code != "stale_generation" or operation_id is None:
            raise
        # A shared upload can observe shutdown before the transport cancels it.
        raise V2Error(
            exc.code,
            str(exc),
            retcode=exc.retcode,
            status=exc.status,
            business_code=exc.business_code,
            trace_id=exc.trace_id,
            retry_after=exc.retry_after,
            phase=exc.phase,
            http_status=exc.http_status,
            operation_id=operation_id,
            details=exc.details,
        ) from None


async def share(
    flights: dict[_Key, Flight[_Result]],
    key: _Key,
    work: Callable[[], Coroutine[Any, Any, _Result]],
    *,
    limit: int,
    name: str,
    operation_id: str | None = None,
) -> _Result:
    """Release capacity before waiters resume, even on failure."""

    async def run() -> _Result:
        try:
            return await work()
        except asyncio.CancelledError as exc:
            current = flights.get(key)
            if current is not None and current.task is asyncio.current_task():
                current.phase = getattr(exc, "phase", "result_unknown")
            raise
        finally:
            current = flights.get(key)
            if current is not None and current.task is asyncio.current_task():
                del flights[key]

    flight = flights.get(key)
    if flight is None:
        if len(flights) >= limit:
            raise V2Error("media_busy", "Too many active media jobs.", status=429)
        task = asyncio.create_task(run(), name=name)
        if task.done():
            return _waiter_result(task, operation_id)
        flight = flights[key] = Flight(task)
    flight.waiters += 1
    try:
        # Waiting for completion does not transfer a caller's cancellation.
        await asyncio.wait((flight.task,))
        if flight.stopped and flight.task.cancelled():
            raise V2Error(
                "stale_generation",
                "Transport closed during a shared upload.",
                status=409,
                phase=flight.phase,
                operation_id=operation_id,
            )
        return _waiter_result(flight.task, operation_id)
    finally:
        flight.waiters -= 1
        if not flight.waiters:
            if flights.get(key) is flight:
                del flights[key]
                flight.task.cancel()
                await asyncio.gather(flight.task, return_exceptions=True)
            elif flight.task.done() and not flight.task.cancelled():
                # The last waiter may have been cancelled as the job failed.
                flight.task.exception()


@dataclass(frozen=True, slots=True)
class TimedUpload:
    """Keep the monotonic receipt time local to the transport."""

    receipt: MediaUpload
    received_at: float

    def expired(self, now: float) -> bool:
        return self.receipt.ttl > 0 and now - self.received_at >= self.receipt.ttl


class MediaCache:
    """Store completed receipts separately from active upload jobs."""

    def __init__(
        self, capacity: int, max_pending: int, clock: Callable[[], float]
    ) -> None:
        self._capacity = capacity
        self._max_pending = max_pending
        self._clock = clock
        self._entries: OrderedDict[MediaKey, TimedUpload] = OrderedDict()
        self._flights: dict[MediaKey, Flight[TimedUpload]] = {}

    async def get(
        self,
        key: MediaKey,
        upload: Callable[[], Coroutine[Any, Any, MediaUpload]],
        *,
        operation_id: str | None = None,
    ) -> TimedUpload:
        entry = self._entries.get(key)
        if entry is not None:
            if not entry.expired(self._clock()):
                self._entries.move_to_end(key)
                return entry
            del self._entries[key]

        async def store() -> TimedUpload:
            result = TimedUpload(await upload(), self._clock())
            self._entries[key] = result
            if len(self._entries) > self._capacity:
                self._entries.popitem(last=False)
            return result

        return await share(
            self._flights,
            key,
            store,
            limit=self._max_pending,
            name="qq-v2-media-upload",
            operation_id=operation_id,
        )

    def close(self) -> set[asyncio.Task[TimedUpload]]:
        """Mark jobs for shutdown so their waiters can distinguish caller cancellation."""
        for flight in self._flights.values():
            flight.stopped = True
        self._entries.clear()
        return {flight.task for flight in self._flights.values()}
