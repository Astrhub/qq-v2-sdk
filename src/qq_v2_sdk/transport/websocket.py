"""Maintain QQ WebSocket sessions across disconnects."""

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import replace

import aiohttp

from .._timeout import timeout
from ..diagnostics import GatewayDiagnostics, snapshot_failure
from ..errors import V2Error
from ..protocol import RawEnvelope, openapi_base
from .http import HTTPTransport, retry_after_seconds
from .shards import IdentifyBudget, ShardIngress

logger = logging.getLogger(__name__)

FATAL_CLOSES = {4001, 4002, 4010, 4011, 4012, 4013, 4014, 4914, 4915}
# QQ close code 4009 expires the connection but permits Resume with the same session.
FRESH_CLOSES = {4006, 4007, *range(4900, 4914)}

MAX_RECONNECT_DELAY = 900


def reconnect_delay(
    failures: int,
    retry_after: str | float | None = None,
    *,
    jitter: Callable[[], float] = random.random,
) -> float:
    """Compute the reconnect delay in seconds, honoring a longer Retry-After."""
    base = min(MAX_RECONNECT_DELAY / 1.25, 2 ** min(max(0, failures - 1), 10))
    spread = jitter()
    delay = min(MAX_RECONNECT_DELAY, base * (1 + 0.25 * spread))
    suggested = retry_after_seconds(retry_after)
    return (
        max(delay, suggested + min(5, suggested * 0.05) * spread)
        if suggested is not None
        else delay
    )


class GatewayClosed(V2Error):
    """Report a WebSocket closure with the close code supplied by QQ."""

    def __init__(self, close_code: int | None) -> None:
        """Expose the WebSocket close code as the business code."""
        super().__init__(
            "gateway_closed",
            "QQ gateway closed the connection.",
            status=503,
            business_code=close_code,
        )


class Gateway:
    """Manage heartbeats, reconnects and session recovery for one WebSocket shard."""

    def __init__(
        self,
        http: HTTPTransport,
        ingress: ShardIngress,
        *,
        guard: Callable[[], None] = lambda: None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        jitter: Callable[[], float] = random.random,
        attempts: int | None = None,
        hello_timeout: float = 10,
        budget: IdentifyBudget | None = None,
        shard: tuple[int, int] | None = None,
        ws_session: aiohttp.ClientSession | None = None,
        on_fresh: Callable[[], None] = lambda: None,
    ) -> None:
        """Configure a WebSocket connection for one shard.

        Args:
            attempts: Limit consecutive failures, or leave retries unbounded.
            hello_timeout: Limit the handshake and initial dispatch waits in seconds.
            budget: Share Identify limits with other connections for this bot.
            shard: Override the transport's shard index and total count.
            ws_session: Use a caller-owned session instead of the HTTP transport's session.
            on_fresh: Notify the caller when a new session is required.
        """
        self.http, self.ingress, self.guard = http, ingress, guard
        self.budget = budget if budget is not None else IdentifyBudget()
        self.shard = http.identity.shard if shard is None else shard
        self.ws_session = ws_session
        self.on_fresh = on_fresh
        self.clock, self.sleep, self.jitter = clock, sleep, jitter
        self.attempt_limit, self.hello_timeout = attempts, hello_timeout
        self.state = "idle"
        self.connected = False
        self.stopped = False
        self.ws = None
        self.session_id = None
        self.last_error = None
        self.last_failure = None
        self.cleanup_failure = None
        self.attempts = 0
        self.interval = 30
        self.consecutive_failures = 0
        self.next_retry_at = None
        self.last_login = None
        self.ack_pending = False
        self.last_ack = 0
        self._last_ack_at = None
        self.ack_sent_at = 0
        self.tasks = set()

    @property
    def online(self) -> bool:
        """Check that the shard is connected and its heartbeat is current."""
        return (
            self.connected
            and not self.stopped
            and self.clock() - self.last_ack <= self.interval * 2
        )

    def diagnostics(self) -> GatewayDiagnostics:
        """Return a synchronous snapshot without contacting QQ."""
        ack_at = self._last_ack_at
        if ack_at is None and self.last_ack:
            ack_at = self.last_ack
        age = None if ack_at is None else max(0.0, self.clock() - ack_at)
        return GatewayDiagnostics(
            state=self.state,
            online=self.online,
            connected=self.connected,
            shard=self.shard,
            session_id_present=self.session_id is not None,
            attempts=self.attempts,
            heartbeat_ack_age=age,
            last_failure=snapshot_failure(self.last_failure),
        )

    def _fresh(self):
        self.session_id = None
        self.ingress.last_sequence = None
        self.on_fresh()

    async def run(self) -> None:
        """Maintain the connection and resume the session when QQ permits it."""
        failed = False
        try:
            while True:
                self.guard()
                if self.stopped:
                    return
                self.attempts += 1
                self.next_retry_at = None
                self.state = "connecting"
                fatal = False
                retry_after = None
                try:
                    await self._connect()
                    raise V2Error(
                        "gateway_disconnected",
                        "QQ gateway ended without a close reason.",
                        status=503,
                    )
                except asyncio.CancelledError:
                    fatal = True
                    raise
                except V2Error as exc:
                    self.last_error = exc.code
                    self.last_failure = {
                        **exc.as_dict(),
                        "stage": self.state,
                        "login": self.last_login,
                    }
                    retry_after = exc.retry_after
                    code = exc.business_code
                    if (
                        code
                        in FATAL_CLOSES
                        | {
                            10001,
                            10004,
                            100007,
                            100016,
                            11251,
                            11254,
                            11261,
                            11265,
                            11275,
                        }
                        or (
                            exc.http_status is not None
                            and 400 <= exc.http_status < 500
                            and exc.http_status not in {408, 409, 429}
                        )
                        or exc.code
                        in {
                            "invalid_gateway",
                            "stale_generation",
                            "unsupported_environment",
                        }
                    ):
                        fatal = True
                        raise
                    if code in FRESH_CLOSES:
                        self._fresh()
                except aiohttp.WSServerHandshakeError as exc:
                    retry_after = (
                        exc.headers.get("Retry-After")
                        if exc.headers is not None
                        else None
                    )
                    if exc.status not in {404, 408, 409, 410, 429, 500, 502, 503, 504}:
                        fatal = True
                        self.last_error = "gateway_handshake_rejected"
                        self.last_failure = {
                            "code": self.last_error,
                            "http_status": exc.status,
                            "stage": self.state,
                            "login": self.last_login,
                        }
                        raise V2Error(
                            "gateway_handshake_rejected",
                            "QQ gateway rejected the WebSocket handshake.",
                            status=503,
                            http_status=exc.status,
                        ) from None
                    self.last_error = "gateway_handshake_retryable"
                    self.last_failure = {
                        "code": self.last_error,
                        "http_status": exc.status,
                        "retry_after": retry_after_seconds(retry_after),
                        "stage": self.state,
                        "login": self.last_login,
                    }
                except (aiohttp.ClientError, OSError, asyncio.TimeoutError):
                    self.last_error = "gateway_io_failure"
                    self.last_failure = {
                        "code": self.last_error,
                        "stage": self.state,
                        "login": self.last_login,
                    }
                except Exception:
                    fatal = True
                    raise
                finally:
                    self.connected = False
                    await self._disconnect(preserve_error=fatal)
                self.consecutive_failures += 1
                if (
                    self.attempt_limit is not None
                    and self.consecutive_failures >= self.attempt_limit
                ):
                    raise V2Error(
                        "reconnect_exhausted",
                        "QQ reconnect budget exhausted; inspect configuration before reloading.",
                        status=503,
                    )
                self.state = "backoff"
                delay = reconnect_delay(
                    self.consecutive_failures, retry_after, jitter=self.jitter
                )
                if self.last_failure and self.last_failure.get("business_code") == 4008:
                    delay = max(delay, 5)
                self.next_retry_at = time.time() + delay
                reason = self.last_failure or {}
                resumable = (
                    self.session_id is not None
                    and self.ingress.last_sequence is not None
                )
                if (
                    resumable
                    or reason.get("business_code") in FRESH_CLOSES
                    or self.consecutive_failures in {1, 2, 3, 6}
                    or self.consecutive_failures % 10 == 0
                ):
                    log = logger.debug if resumable else logger.warning
                    log(
                        f"QQ V2 shard {self.shard[0]}/{self.shard[1]} reconnecting: "
                        f"code={self.last_error}, close={reason.get('business_code')}, "
                        f"http={reason.get('http_status')}, stage={reason.get('stage')}, "
                        f"login={reason.get('login')}, next={'resume' if resumable else 'identify'}, "
                        f"failures={self.consecutive_failures}, delay={delay:.1f}s"
                    )
                await self.sleep(delay)
        except asyncio.CancelledError:
            failed = True
            self.state = "stopped"
            raise
        except Exception:
            failed = True
            self.state = "failed"
            raise
        finally:
            self.connected = False
            await self._disconnect(preserve_error=failed)

    async def _connect(self):
        openapi_base(self.http.identity.robot.environment)
        self.last_login = None
        if self.consecutive_failures >= 3:
            await self.budget.discover(self.http, refresh=True)
        resume = self.session_id is not None and self.ingress.last_sequence is not None
        self.last_login = "resume" if resume else "identify"
        self.state = "connecting" if resume else "waiting_identify"
        async with self.budget.session_start(
            self.http, self.guard, resume=resume
        ) as data:
            self.guard()
            async with timeout(self.hello_timeout):
                session = (
                    self.ws_session
                    if self.ws_session is not None
                    else self.http.session
                )
                if session is None:
                    self.http.start()
                    session = self.http.session
                if session is None:
                    raise RuntimeError("The gateway requires an HTTP session.")
                self.ws = await session.ws_connect(
                    data["url"],
                    autoping=True,
                    heartbeat=None,
                    max_msg_size=1024 * 1024,
                    headers={"User-Agent": "qq-v2-sdk"},
                )
                hello = await self._receive()
                if hello.payload.get("op") != 10 or not isinstance(
                    hello.payload.get("d"), dict
                ):
                    raise V2Error("invalid_hello", "Expected QQ Hello.", status=502)
                interval = hello.payload["d"].get("heartbeat_interval")
                if type(interval) not in (int, float) or not 10 <= interval <= 300000:
                    raise V2Error(
                        "invalid_hello", "Invalid QQ heartbeat interval.", status=502
                    )
                self.interval = interval / 1000
                self.ack_pending = False
                token = await self.http.token()
                self.guard()
                if resume:
                    await self.ws.send_json(
                        {
                            "op": 6,
                            "d": {
                                "token": f"QQBot {token}",
                                "session_id": self.session_id,
                                "seq": self.ingress.last_sequence,
                            },
                        }
                    )
                else:
                    await self.ws.send_json(
                        {
                            "op": 2,
                            "d": {
                                "token": f"QQBot {token}",
                                "intents": self.http.identity.intents,
                                "shard": list(self.shard),
                                "properties": {},
                            },
                        }
                    )
        self.state = "authenticating"
        queue: asyncio.Queue[RawEnvelope] = asyncio.Queue(
            self.http.transport_config.gateway_queue_size
        )
        consumer = asyncio.create_task(self._consume(queue), name="qq-v2-ws-dispatch")
        reader = asyncio.create_task(self._read(queue, consumer), name="qq-v2-ws-read")
        heartbeat = asyncio.create_task(self._heartbeat(), name="qq-v2-ws-heartbeat")
        self.tasks = {consumer, reader, heartbeat}
        done, _ = await asyncio.wait(self.tasks, return_when=asyncio.FIRST_COMPLETED)
        # Fatal closes apply to the entire shard group, even if a callback also failed.
        if reader in done and not reader.cancelled():
            error = reader.exception()
            if isinstance(error, GatewayClosed) and error.business_code in FATAL_CLOSES:
                raise error
        if consumer in done and not consumer.cancelled():
            await consumer
        elif reader in done:
            await reader
        elif heartbeat in done:
            await heartbeat
        else:
            await consumer

    async def _receive(self):
        self.guard()
        ws = self.ws
        if ws is None:
            raise GatewayClosed(None)
        msg = await ws.receive()
        self.guard()
        if msg.type in (
            aiohttp.WSMsgType.CLOSE,
            aiohttp.WSMsgType.CLOSED,
            aiohttp.WSMsgType.CLOSING,
        ):
            code = msg.data if type(msg.data) is int else ws.close_code
            raise GatewayClosed(code)
        if msg.type not in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY):
            raise GatewayClosed(ws.close_code)
        return RawEnvelope.parse(
            msg.data.encode() if isinstance(msg.data, str) else msg.data
        )

    async def _read(
        self, queue: asyncio.Queue[RawEnvelope], consumer: asyncio.Task[None]
    ) -> None:
        deadline = self.clock() + self.hello_timeout
        authenticated = False
        while True:
            if not authenticated:
                async with timeout(max(0, deadline - self.clock())):
                    envelope = await self._receive()
            else:
                envelope = await self._receive()
            payload = envelope.payload
            op = payload["op"]
            if op == 11:
                self.ack_pending = False
                self.last_ack = self._last_ack_at = self.clock()
                if self.consecutive_failures:
                    log = logger.debug if self.last_login == "resume" else logger.info
                    log(
                        f"QQ V2 shard {self.shard[0]}/{self.shard[1]} recovered after {self.consecutive_failures} failures"
                    )
                self.consecutive_failures = 0
                self.cleanup_failure = None
            elif op == 1:
                await self._send_heartbeat()
            elif op == 7:
                raise GatewayClosed(4009)
            elif op == 9:
                if payload.get("d") is not True:
                    # Reject late commits even if a handler suppresses cancellation.
                    self.ingress._invalidate()
                    consumer.cancel()
                    self._fresh()
                raise GatewayClosed(4009)
            else:
                if op == 0 and payload.get("t") in ("READY", "RESUMED"):
                    authenticated = True
                try:
                    queue.put_nowait(envelope)
                except asyncio.QueueFull:
                    raise V2Error(
                        "gateway_queue_full",
                        "WebSocket dispatch queue is full.",
                        status=503,
                    ) from None
                if queue.qsize() == 1:
                    # Let the consumer start on the first queued frame before reading another.
                    await asyncio.sleep(0)

    async def _consume(self, queue: asyncio.Queue[RawEnvelope]) -> None:
        while True:
            envelope = await queue.get()
            try:
                await self._dispatch(envelope)
            finally:
                queue.task_done()

    async def _dispatch(self, envelope: RawEnvelope) -> None:
        payload = envelope.payload
        if payload["op"] != 0:
            await self.ingress.accept(envelope)
            return
        ready = payload.get("t") == "READY"
        resumed = payload.get("t") == "RESUMED"
        session_id = self.session_id
        if ready:
            data = payload.get("d")
            if (
                not isinstance(data, dict)
                or not isinstance(data.get("session_id"), str)
                or not 1 <= len(data["session_id"]) <= 512
            ):
                raise V2Error(
                    "invalid_ready", "QQ READY lacks a session ID.", status=502
                )
            session_id = data["session_id"]
            self.session_id = None
            self.ingress.last_sequence = None
        if resumed and session_id is None:
            raise V2Error(
                "invalid_resume",
                "QQ resumed without a local session.",
                status=502,
            )
        envelope = replace(
            envelope,
            transport="websocket",
            shard=self.shard,
            session_id=session_id,
            generation=getattr(self.http.identity, "generation", None),
        )
        await self.ingress.accept(envelope)
        if ready:
            self.session_id = envelope.session_id
        if ready or resumed:
            self.connected = True
            self.state = "online"
            self.last_ack = self._last_ack_at = self.clock()

    async def _send_heartbeat(self):
        self.guard()
        if not self.ack_pending:
            ws = self.ws
            if ws is None:
                raise GatewayClosed(None)
            self.ack_pending = True
            self.ack_sent_at = self.clock()
            await ws.send_json({"op": 1, "d": self.ingress.last_sequence})

    async def _heartbeat(self):
        next_tick = self.clock() + self.interval
        while True:
            await self.sleep(max(0, next_tick - self.clock()))
            self.guard()
            if self.ack_pending:
                if self.clock() >= self.ack_sent_at + self.interval:
                    raise V2Error(
                        "heartbeat_ack_timeout",
                        "QQ heartbeat ACK deadline exceeded.",
                        status=503,
                    )
                next_tick = self.ack_sent_at + self.interval
                continue
            await self._send_heartbeat()
            next_tick = self.clock() + self.interval

    async def _disconnect(self, *, preserve_error=False):
        tasks, self.tasks = self.tasks, set()
        if tasks:
            self.ingress._invalidate()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self.ws is not None:
            ws, self.ws = self.ws, None
            try:
                async with timeout(2):
                    await ws.close()
            except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
                # Cancellation can interrupt aiohttp before it releases the underlying response.
                if isinstance(ws, aiohttp.ClientWebSocketResponse):
                    ws._response.close()
                    ws._set_closed()
                if isinstance(exc, asyncio.CancelledError):
                    raise
                error = V2Error(
                    "ws_close_timeout",
                    "QQ socket close deadline exceeded; its response was closed.",
                    status=503,
                )
                self.cleanup_failure = error.as_dict()
                if not preserve_error and not isinstance(
                    ws, aiohttp.ClientWebSocketResponse
                ):
                    raise error from None

    async def close(self) -> None:
        """Stop heartbeats and close the shard's WebSocket."""
        self.stopped = True
        self.connected = False
        await self._disconnect()
        self.state = "stopped"
