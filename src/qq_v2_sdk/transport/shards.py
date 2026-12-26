"""Coordinate WebSocket shards under a shared QQ Identify rate limit."""

import asyncio
import logging
import random
import ssl
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import aiohttp

from ..diagnostics import GatewayGroupDiagnostics, snapshot_failure
from ..errors import V2Error
from ..ports import EventReceiver
from ..protocol import RawEnvelope, RequestSpec, openapi_base
from .http import HTTPTransport, resolve_ssl_context, retry_after_seconds

logger = logging.getLogger(__name__)
MAX_AUTO_SHARDS = 32


def gateway_info(data: dict) -> dict:
    """Check the gateway URL, shard count and session limits returned by QQ."""
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("url"), str)
        or not data["url"]
    ):
        raise V2Error("invalid_gateway", "QQ gateway response lacks a URL.", status=502)
    limits = data.get("session_start_limit")
    if (
        type(data.get("shards")) is not int
        or not 1 <= data["shards"] <= 1024
        or not isinstance(limits, dict)
        or any(
            type(limits.get(k)) is not int
            for k in ("total", "remaining", "reset_after", "max_concurrency")
        )
        or not 0 <= limits["remaining"] <= limits["total"]
        or not 1 <= limits["reset_after"] <= 86400000
        or limits["max_concurrency"] < 1
    ):
        raise V2Error(
            "invalid_gateway",
            "QQ gateway shard count or session limits are invalid.",
            status=502,
        )
    return data


class IdentifyBudget:
    """Share QQ session limits across WebSocket connections for one bot."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        """Track session resets and the five-second Identify window."""
        self.clock, self.sleep = clock, sleep
        self.lock = asyncio.Lock()
        self.info = None
        self.last_refresh_at = None
        self.refresh_not_before = 0
        self.reset_at = 0
        self.remaining = 0
        self.starts = deque()

    async def _discover(self, http, *, refresh=False):
        if refresh or self.info is None or self.clock() >= self.reset_at:
            response = await http.request(
                RequestSpec(http.identity.robot.environment, "GET", "/gateway/bot")
            )
            data = gateway_info(response.data)
            remaining = data["session_start_limit"]["remaining"]
            if refresh and self.info is not None and self.clock() < self.reset_at:
                remaining = min(self.remaining, remaining)
            self.info = data
            self.remaining = remaining
            self.reset_at = (
                self.clock() + data["session_start_limit"]["reset_after"] / 1000
            )
            self.last_refresh_at = self.clock()
            self.refresh_not_before = 0
        return self.info

    async def discover(self, http: HTTPTransport, *, refresh: bool = False) -> dict:
        """Reuse gateway details until the session limit resets or a refresh is due."""
        openapi_base(http.identity.robot.environment)
        async with self.lock:
            if refresh and self.info is not None:
                now = self.clock()
                if (
                    self.last_refresh_at is not None and now - self.last_refresh_at < 60
                ) or now < self.refresh_not_before:
                    return self.info
                self.last_refresh_at = now
                try:
                    return await self._discover(http, refresh=True)
                except V2Error as exc:
                    delay = retry_after_seconds(exc.retry_after)
                    if delay is not None:
                        self.refresh_not_before = max(
                            self.refresh_not_before, self.clock() + delay
                        )
                    raise
            return await self._discover(http, refresh=refresh)

    async def acquire(self, http: HTTPTransport, guard: Callable[[], None]) -> dict:
        """Reserve one Identify slot and return the gateway details."""
        async with self.session_start(http, guard) as data:
            return data

    @asynccontextmanager
    async def session_start(
        self, http: HTTPTransport, guard: Callable[[], None], *, resume: bool = False
    ) -> AsyncIterator[dict]:
        """Reserve an Identify slot for the duration of a handshake.

        Resume bypasses the Identify limit because it reuses an existing session.
        """
        openapi_base(http.identity.robot.environment)
        if resume:
            yield self.info if self.info is not None else await self.discover(http)
            return
        while True:
            guard()
            await self.lock.acquire()
            try:
                data = await self._discover(http)
                now = self.clock()
                while self.starts and self.starts[0] <= now - 5:
                    self.starts.popleft()
                if self.remaining == 0:
                    delay = self.reset_at - now
                elif len(self.starts) >= data["session_start_limit"]["max_concurrency"]:
                    delay = self.starts[0] + 5 - now
                else:
                    guard()
                    self.remaining -= 1
                    break
            except BaseException:
                self.lock.release()
                raise
            self.lock.release()
            await self.sleep(max(0.001, delay))
        try:
            # Hold the lock through Identify so delayed handshakes cannot exceed the rate limit.
            yield data
        finally:
            self.starts.append(self.clock())
            self.lock.release()


class _DispatchFailure(Exception):
    """Carry a failed business event handler out of a shard connection."""

    def __init__(self, original: Exception) -> None:
        super().__init__(original)
        self.original = original


class ShardIngress:
    """Track the last accepted WebSocket sequence for one shard."""

    def __init__(self, ingress: EventReceiver) -> None:
        """Give a shared event receiver an independent sequence cursor."""
        self.ingress = ingress
        self.last_sequence = None
        self._epoch = 0

    def _invalidate(self) -> None:
        self._epoch += 1

    async def accept(self, envelope: RawEnvelope) -> object:
        """Advance the cursor only after the receiver accepts the event."""
        seq = envelope.payload.get("s")
        epoch = self._epoch
        result = await self.ingress.accept(envelope)
        # A receiver may suppress cancellation while its socket is closing.
        if epoch != self._epoch:
            raise asyncio.CancelledError
        if type(seq) is int and (
            self.last_sequence is None or seq > self.last_sequence
        ):
            self.last_sequence = seq
        return result


class _GroupIngress(ShardIngress):
    """Distinguish application exceptions from gateway and transport errors."""

    async def accept(self, envelope: RawEnvelope) -> object:
        if envelope.payload.get("op") != 0:
            return await super().accept(envelope)
        try:
            return await super().accept(envelope)
        except Exception as exc:
            raise _DispatchFailure(exc) from exc


class GatewayGroup:
    """Manage a single manual shard or an automatically sized WebSocket group."""

    def __init__(
        self,
        http: HTTPTransport,
        ingress: EventReceiver,
        budget: IdentifyBudget,
        *,
        guard: Callable[[], None] = lambda: None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        jitter: Callable[[], float] = random.random,
        on_fresh: Callable[[], None] = lambda: None,
        ssl_context: ssl.SSLContext | None = None,
        max_auto_shards: int = MAX_AUTO_SHARDS,
    ) -> None:
        """Configure gateway discovery and shard connections.

        Args:
            http: Use a caller-owned transport for discovery and authentication.
            ingress: Deliver events from every shard to the same receiver.
            budget: Share the bot's Identify limits across connections.
            on_fresh: Notify the caller when a session can no longer resume.
            max_auto_shards: Set the automatic shard limit to 1 through 1,024 (default 32).
        """
        if type(max_auto_shards) is not int or not 1 <= max_auto_shards <= 1024:
            raise ValueError("max_auto_shards must be an integer in 1..1024")
        self.max_auto_shards = max_auto_shards
        self.ssl_context = ssl_context
        self.http, self.ingress, self.budget, self.guard = http, ingress, budget, guard
        self.sleep, self.jitter = sleep, jitter
        self.on_fresh = on_fresh
        self.gateways = []
        self.tasks = set()
        self.terminal_failures = {}
        self.discovery_failure = None
        self.next_retry_at = None
        self.session = None
        self.recommended = None
        self.planned = 0
        self._state = "idle"
        self.stopped = False

    def _make_session(self):
        return aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(
                limit=self.max_auto_shards, ssl=resolve_ssl_context(self.ssl_context)
            ),
            cookie_jar=aiohttp.DummyCookieJar(),
            timeout=aiohttp.ClientTimeout(total=None, sock_connect=10),
            trust_env=False,
            proxy=self.http.transport_config.proxy,
        )

    @property
    def online(self) -> bool:
        """Check whether all configured shards are online."""
        return (
            not self.stopped
            and bool(self.gateways)
            and all(g.online for g in self.gateways)
        )

    @property
    def available(self) -> bool:
        """Check whether at least one shard is online."""
        return not self.stopped and any(g.online for g in self.gateways)

    @property
    def state(self) -> str:
        """Report the overall connection state, including partial outages."""
        if self._state in {"failed", "stopped"}:
            return self._state
        if self.online:
            return "online"
        if self.terminal_failures or any(
            g.online or g.state == "backoff" for g in self.gateways
        ):
            return "degraded"
        return self._state

    @property
    def last_failure(self) -> dict | None:
        """Return a recorded failure, giving terminal shard failures priority."""
        if self.terminal_failures:
            return next(reversed(self.terminal_failures.values()))
        return next(
            (g.last_failure for g in self.gateways if g.last_failure),
            self.discovery_failure,
        )

    @property
    def last_error(self) -> str | None:
        """Return the code of the reported failure, if any."""
        failure = self.last_failure
        return failure["code"] if failure else None

    def diagnostics(self) -> GatewayGroupDiagnostics:
        """Return a synchronous snapshot without contacting QQ."""
        shards = tuple(gateway.diagnostics() for gateway in self.gateways)
        ages = tuple(
            shard.heartbeat_ack_age
            for shard in shards
            if shard.heartbeat_ack_age is not None
        )
        return GatewayGroupDiagnostics(
            state=self.state,
            online=self.online,
            connected=sum(gateway.connected for gateway in self.gateways),
            shard=shards[0].shard if len(shards) == 1 else None,
            session_id_present=any(shard.session_id_present for shard in shards),
            attempts=sum(shard.attempts for shard in shards),
            heartbeat_ack_age=max(ages) if ages else None,
            shards=shards,
            last_failure=snapshot_failure(self.last_failure),
        )

    def status(self) -> dict:
        """Summarize discovery, connection counts and per-shard failures."""
        return {
            "mode": self.http.identity.shard_mode,
            "recommended": self.recommended,
            "planned": self.planned,
            "connected": sum(g.online for g in self.gateways),
            "state": self.state,
            "available": self.available,
            "discovery_failure": self.discovery_failure,
            "next_retry_at": self.next_retry_at,
            "shards": [
                {
                    "index": g.shard[0],
                    "count": g.shard[1],
                    "state": "failed"
                    if g.shard[0] in self.terminal_failures
                    else g.state,
                    "online": g.online,
                    "failure": self.terminal_failures.get(g.shard[0], g.last_failure),
                    "cleanup_failure": g.cleanup_failure,
                    "attempts": g.attempts,
                    "consecutive_failures": g.consecutive_failures,
                    "next_retry_at": g.next_retry_at,
                    "recovery": "reload_required"
                    if g.shard[0] in self.terminal_failures
                    else None,
                }
                for g in self.gateways
            ],
        }

    def _record_handler_failure(self, gateway, error: Exception) -> None:
        self.terminal_failures[gateway.shard[0]] = V2Error(
            "handler_failed",
            "QQ event handler failed.",
            status=503,
            details={
                "attempts": gateway.attempts,
                "exception_type": type(error).__name__,
            },
        ).as_dict()
        logger.error(
            f"QQ V2 shard {gateway.shard[0]}/{gateway.shard[1]} stopped after "
            f"event handler failure: {type(error).__name__}"
        )

    async def run(self) -> None:
        """Discover the gateway and supervise the configured shards.

        If QQ recommends more than `max_auto_shards`, fail with `shard_capacity`
        before opening any WebSocket connections.
        """
        from .websocket import Gateway, reconnect_delay

        self._state = "connecting"
        try:
            failures = 0
            while True:
                self.guard()
                try:
                    data = await self.budget.discover(self.http)
                    self.next_retry_at = None
                    self._state = "connecting"
                    if failures:
                        logger.info(
                            f"QQ V2 gateway discovery recovered after {failures} failures"
                        )
                    break
                except V2Error as exc:
                    if exc.code not in {
                        "connect_failed",
                        "network_failure",
                        "request_deadline",
                        "qq_rate_limited",
                    } and exc.http_status not in {408, 409, 429, 500, 502, 503, 504}:
                        raise
                    failures += 1
                    self.discovery_failure = exc.as_dict()
                    self._state = "backoff"
                    delay = reconnect_delay(
                        failures, exc.retry_after, jitter=self.jitter
                    )
                    self.next_retry_at = time.time() + delay
                    if failures in {1, 3, 6} or failures % 10 == 0:
                        logger.warning(
                            f"QQ V2 gateway discovery retry: code={exc.code}, "
                            f"http={exc.http_status}, failures={failures}, delay={delay:.1f}s"
                        )
                    await self.sleep(delay)
            self.guard()
            self.recommended = data["shards"]
            if self.http.identity.shard_mode == "auto":
                if self.recommended > self.max_auto_shards:
                    raise V2Error(
                        "shard_capacity",
                        f"Automatic groups support at most {self.max_auto_shards} shards; none started.",
                        status=409,
                    )
                shards = [(i, self.recommended) for i in range(self.recommended)]
            else:
                shards = [self.http.identity.shard]
            self.planned = len(shards)
            self.session = self._make_session()
            self.gateways = [
                Gateway(
                    self.http,
                    _GroupIngress(self.ingress),
                    guard=self.guard,
                    budget=self.budget,
                    shard=shard,
                    ws_session=self.session,
                    on_fresh=self.on_fresh,
                )
                for shard in shards
            ]
            by_task = {
                asyncio.create_task(g.run(), name=f"qq-v2-shard-{g.shard[0]}"): g
                for g in self.gateways
            }
            self.tasks = set(by_task)
            pending = set(self.tasks)
            while pending:
                done, pending = await asyncio.wait(
                    pending, return_when=asyncio.FIRST_COMPLETED
                )
                for task in done:
                    handler_error: Exception | None = None
                    try:
                        await task
                    except _DispatchFailure as exc:
                        handler_error = exc.original
                    except V2Error as exc:
                        if exc.code not in {"reconnect_exhausted", "ws_close_timeout"}:
                            raise
                        gateway = by_task[task]
                        # A failed shard must not interrupt delivery on healthy shards.
                        self.terminal_failures[gateway.shard[0]] = {
                            **exc.as_dict(),
                            "details": {
                                "attempts": gateway.attempts,
                                "last_transport_failure": gateway.last_failure,
                            },
                        }
                    else:
                        return
                    if handler_error is not None:
                        if self.planned == 1:
                            raise handler_error
                        gateway = by_task[task]
                        self._record_handler_failure(gateway, handler_error)
            code = (
                "reconnect_exhausted"
                if all(
                    f["code"] == "reconnect_exhausted"
                    for f in self.terminal_failures.values()
                )
                else "gateway_group_failed"
            )
            raise V2Error(
                code, "No QQ shards remain runnable; reload to retry.", status=503
            )
        except asyncio.CancelledError:
            self._state = "stopped"
            raise
        except Exception:
            self._state = "failed"
            raise
        finally:
            await self.close()

    async def close(self) -> None:
        """Stop the shard workers and close their shared WebSocket session."""
        self.stopped = True
        tasks, self.tasks = self.tasks, set()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        try:
            await asyncio.gather(*(g.close() for g in self.gateways))
        finally:
            if self.session is not None:
                await self.session.close()
            if self._state != "failed":
                self._state = "stopped"
