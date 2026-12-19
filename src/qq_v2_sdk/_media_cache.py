"""Share in-flight uploads and retain bounded, expiring media receipts."""

import asyncio
from collections import OrderedDict
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from .errors import V2Error
from .protocol import RobotKey
from .responses import MediaUpload

MediaKey = tuple[RobotKey, str, str, str, str, str]


@dataclass(slots=True)
class _Flight:
    task: asyncio.Task[MediaUpload]
    waiters: int = 0


class MediaCache:
    """Store completed receipts separately from active upload jobs."""

    def __init__(
        self, capacity: int, max_pending: int, clock: Callable[[], float]
    ) -> None:
        self._capacity = capacity
        self._max_pending = max_pending
        self._clock = clock
        self._entries: OrderedDict[MediaKey, tuple[float, MediaUpload]] = OrderedDict()
        self._flights: dict[MediaKey, _Flight] = {}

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

        flight = self._flights.get(key)
        if flight is None:
            if len(self._flights) >= self._max_pending:
                raise V2Error("media_busy", "Too many active uploads.", status=429)
            task = asyncio.create_task(upload(), name="qq-v2-media-upload")
            flight = self._flights[key] = _Flight(task)
        flight.waiters += 1
        try:
            # Waiting for completion does not transfer a caller's cancellation.
            await asyncio.wait((flight.task,))
            result = flight.task.result()
            if self._flights.get(key) is flight:
                del self._flights[key]
                self._entries[key] = self._clock(), result
                if len(self._entries) > self._capacity:
                    self._entries.popitem(last=False)
            return result
        finally:
            flight.waiters -= 1
            if not flight.waiters and self._flights.get(key) is flight:
                del self._flights[key]
                if not flight.task.done():
                    flight.task.cancel()
                await asyncio.gather(flight.task, return_exceptions=True)

    def close(self) -> set[asyncio.Task[MediaUpload]]:
        """Detach outstanding jobs for the transport to cancel and drain."""
        tasks = {flight.task for flight in self._flights.values()}
        self._flights.clear()
        self._entries.clear()
        return tasks
