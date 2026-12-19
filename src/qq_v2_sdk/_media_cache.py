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


async def share(
    flights: dict[_Key, Flight[_Result]],
    key: _Key,
    work: Callable[[], Coroutine[Any, Any, _Result]],
    *,
    limit: int,
    name: str,
) -> _Result:
    """Release capacity before waiters resume, even on failure."""

    async def run() -> _Result:
        try:
            return await work()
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
            return task.result()
        flight = flights[key] = Flight(task)
    flight.waiters += 1
    try:
        # Waiting for completion does not transfer a caller's cancellation.
        await asyncio.wait((flight.task,))
        return flight.task.result()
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


class MediaCache:
    """Store completed receipts separately from active upload jobs."""

    def __init__(
        self, capacity: int, max_pending: int, clock: Callable[[], float]
    ) -> None:
        self._capacity = capacity
        self._max_pending = max_pending
        self._clock = clock
        self._entries: OrderedDict[MediaKey, tuple[float, MediaUpload]] = OrderedDict()
        self._flights: dict[MediaKey, Flight[MediaUpload]] = {}

    async def get(
        self, key: MediaKey, upload: Callable[[], Coroutine[Any, Any, MediaUpload]]
    ) -> MediaUpload:
        entry = self._entries.get(key)
        if entry is not None:
            created, receipt = entry
            if not receipt.ttl or self._clock() - created < receipt.ttl:
                self._entries.move_to_end(key)
                return receipt
            del self._entries[key]

        async def store() -> MediaUpload:
            result = await upload()
            self._entries[key] = self._clock(), result
            if len(self._entries) > self._capacity:
                self._entries.popitem(last=False)
            return result

        return await share(
            self._flights,
            key,
            store,
            limit=self._max_pending,
            name="qq-v2-media-upload",
        )

    def close(self) -> set[asyncio.Task[MediaUpload]]:
        """Detach outstanding jobs for the transport to cancel and drain."""
        tasks = {flight.task for flight in self._flights.values()}
        self._flights.clear()
        self._entries.clear()
        return tasks
