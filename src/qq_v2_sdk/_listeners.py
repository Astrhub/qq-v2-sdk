"""Bridge high-level client listeners onto the event bus."""

import asyncio
import inspect
import json
import logging
from typing import Any

from ._timeout import timeout
from .errors import V2Error
from .events import EventBus, Subscription, _is_async_callback

logger = logging.getLogger(__name__)


class _Listeners(EventBus):
    """Route client listener operations through one event bus."""

    def __init__(self, client: Any) -> None:
        super().__init__()
        self.client = client
        self._reports: set[asyncio.Task] = set()
        self._gap_reports: set[asyncio.Task] = set()

    def matching(self, name: object) -> tuple[Subscription, ...]:
        """Return subscriptions that accept the given event name."""
        if not self.subscriptions:
            return ()
        return tuple(
            sub
            for sub in self.subscriptions
            if "*" in sub.names or (isinstance(name, str) and name in sub.names)
        )

    def registered(self, name: str, callback: Any) -> tuple[Subscription, ...]:
        """Find active registrations by exact name and callback, excluding waiters."""
        if callback is None:
            return ()
        return tuple(
            sub
            for sub in self.subscriptions
            if name in sub.names and sub.callback == callback
        )

    def remove(self, name: str, callback: Any) -> bool:
        """Stop every subscription with the name and matching callback."""
        targets = self.registered(name, callback)
        for sub in targets:
            sub._stop()
        return bool(targets)

    async def wait(self, name: str, check: Any, seconds: float | None) -> Any:
        """Wait for the next matching event, stopping when the client closes."""
        if check is not None and (not callable(check) or _is_async_callback(check)):
            raise TypeError("check must be a synchronous callable")
        sub = self.subscribe([name], owner=self.client)
        try:
            async with timeout(seconds):
                async for event in sub:
                    if check is None:
                        return event
                    matched = check(event)
                    if inspect.isawaitable(matched):
                        if inspect.iscoroutine(matched):
                            matched.close()
                        raise TypeError("check must be a synchronous callable")
                    if matched:
                        return event
            raise V2Error(
                sub.gap or "service_stopped",
                "The event subscription stopped before a matching event arrived.",
                status=503,
            )
        finally:
            await sub.close()

    def deliver(
        self, targets: Any, event: Any, payload: dict, clone: Any = None
    ) -> None:
        """Queue one payload for the given subscriptions without awaiting handlers."""
        if not targets or self.closed:
            return
        try:
            size = len(json.dumps(payload))
        except (TypeError, ValueError, RecursionError, OverflowError):
            size = self.max_bytes + 1
        for sub in targets:
            sub._enqueue(clone(event) if clone is not None else event, size)

    def _report(self, sub: Subscription, exc: Exception) -> None:
        name = next(iter(sub.names))
        handler = getattr(self.client, "on_error", None)
        gap = sub.gap is not None and isinstance(exc, V2Error) and exc.code == sub.gap
        kind = sub.gap if gap else type(exc).__name__
        if not callable(handler):
            logger.warning("QQ V2 event listener failed: name=%s error=%s", name, kind)
            return
        # A burst of ordinary errors must not silence subscription loss notifications.
        reports = self._gap_reports if gap else self._reports
        if len(reports) >= self.capacity:
            logger.warning("QQ V2 event report dropped: name=%s error=%s", name, kind)
            return
        task = asyncio.create_task(
            self._notify(handler, name, exc), name="qq-v2-sdk-report"
        )
        reports.add(task)
        task.add_done_callback(reports.discard)

    async def _notify(self, handler: Any, name: str, exc: Exception) -> None:
        try:
            async with timeout(5):
                await handler(name, exc)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - report the user error handler failure once.
            logger.warning(
                "QQ V2 event error handler failed: name=%s error=%s",
                name,
                type(error).__name__,
            )

    async def close(self) -> None:
        """Close the bus, then cancel and drain pending error reports."""
        try:
            await super().close()
        finally:
            current = asyncio.current_task()
            pending = self._reports | self._gap_reports
            reports = [task for task in pending if task is not current]
            for task in reports:
                task.cancel()
            if reports:
                await asyncio.gather(*reports, return_exceptions=True)
