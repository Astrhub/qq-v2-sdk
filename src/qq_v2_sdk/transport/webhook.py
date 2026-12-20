"""Verify QQ Webhook signatures against the original request body."""

import asyncio
import hashlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from aiohttp.web import BaseRequest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .._timeout import timeout
from ..errors import V2Error
from ..ports import EventReceiver, StreamingRequest
from ..protocol import ExpiringSet, RawEnvelope
from .config import TransportConfig

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class _Flight:
    task: asyncio.Task
    waiter_tasks: set[asyncio.Task] = field(default_factory=set)
    observed: bool = False


def signing_key(secret: str) -> Ed25519PrivateKey:
    """Derive the Ed25519 key used for QQ Webhook verification."""
    seed = secret.encode("utf-8")
    if not seed:
        raise V2Error("missing_credentials", "Webhook signing secret is missing.")
    return Ed25519PrivateKey.from_private_bytes(
        (seed * ((32 + len(seed) - 1) // len(seed)))[:32]
    )


async def bounded_body(
    request: BaseRequest | StreamingRequest,
    limit: int = 1024 * 1024,
    timeout_seconds: float = 5.0,
) -> bytes:
    """Read the raw Webhook body within the byte limit and the configured deadline."""
    try:
        length = request.headers.get("content-length")
        if length is not None and (int(length) < 0 or int(length) > limit):
            raise V2Error(
                "request_too_large", "Callback body exceeds the limit.", status=413
            )
    except ValueError:
        raise V2Error("invalid_request", "Invalid Content-Length.") from None
    if isinstance(request, BaseRequest):
        chunks = request.content.iter_chunked(65536)
    else:
        chunks = request.stream()
    body = bytearray()
    async with timeout(timeout_seconds):
        async for chunk in chunks:
            if len(body) + len(chunk) > limit:
                raise V2Error(
                    "request_too_large", "Callback body exceeds the limit.", status=413
                )
            body.extend(chunk)
    return bytes(body)


class Webhook:
    """Verify QQ Webhook requests and acknowledge accepted events."""

    def __init__(
        self,
        appid: str,
        secret: str,
        ingress: EventReceiver,
        *,
        guard: Callable[[], None] = lambda: None,
        clock: Callable[[], float] = time.time,
        transport_config: TransportConfig | None = None,
    ) -> None:
        """Bind the Webhook to one application and its event receiver."""
        self.appid, self.ingress, self.guard, self.clock = appid, ingress, guard, clock
        self._key = signing_key(secret)
        self.replays = ExpiringSet(capacity=4096, ttl=300, clock=clock)
        self.last_authenticated = None
        self.challenge_answered = False
        self.transport_config = transport_config or TransportConfig()
        self.active = 0
        self.stopped = False
        self.tasks = set()
        self.in_flight = {}

    @property
    def online(self) -> bool:
        """Check for an authenticated dispatch in the past five minutes."""
        return (
            not self.stopped
            and self.last_authenticated is not None
            and self.clock() - self.last_authenticated < 300
        )

    def _timestamp(self, value: object) -> str:
        try:
            if (
                not isinstance(value, str)
                or not value.isascii()
                or not value.isdigit()
                or len(value) > 12
            ):
                raise ValueError
            if not self.clock() - 300 <= int(value) <= self.clock() + 60:
                raise ValueError
            return value
        except (ValueError, TypeError):
            raise V2Error(
                "stale_signature",
                "Signature timestamp is outside the accepted window.",
                status=401,
            ) from None

    async def handle(self, request: BaseRequest | StreamingRequest) -> tuple[dict, int]:
        """Answer a Webhook challenge or deliver a verified event.

        Args:
            request: Preserve the original headers and body bytes for signature verification.

        Returns:
            The response body and HTTP status to send back to QQ.
        """
        if self.stopped:
            return {"code": "service_stopped"}, 503
        if self.active >= self.transport_config.webhook_max_concurrency:
            return {"code": "callback_capacity"}, 503
        self.active += 1
        task = asyncio.current_task()
        self.tasks.add(task)
        try:
            self.guard()
            if request.method != "POST":
                raise V2Error(
                    "method_not_allowed", "QQ callbacks require POST.", status=405
                )
            if request.headers.get("X-Bot-Appid") != self.appid:
                raise V2Error(
                    "appid_mismatch",
                    "Callback AppID does not match this instance.",
                    status=401,
                )
            body = await bounded_body(
                request, timeout_seconds=self.transport_config.body_timeout
            )
            self.guard()
            if self.stopped or self._key is None:
                raise V2Error("service_stopped", "Webhook is stopped.", status=503)
            envelope = RawEnvelope.parse(body)
            timestamp = request.headers.get("X-Signature-Timestamp")
            signature = request.headers.get("X-Signature-Ed25519")
            is_challenge = envelope.payload["op"] == 13
            signed_body = None
            if timestamp is not None or signature is not None or not is_challenge:
                signed_body = self._timestamp(timestamp).encode() + body
                try:
                    if not isinstance(signature, str) or len(signature) != 128:
                        raise ValueError
                    sig = bytes.fromhex(signature)
                    if len(sig) != 64 or sig[63] & 224:
                        raise ValueError
                    self._key.public_key().verify(sig, signed_body)
                except (ValueError, InvalidSignature):
                    raise V2Error(
                        "invalid_signature",
                        "Callback signature is invalid.",
                        status=401,
                    ) from None
            self.guard()
            if is_challenge:
                # An unsigned opcode 13 challenge cannot establish Webhook reachability.
                data = envelope.payload.get("d")
                if (
                    not isinstance(data, dict)
                    or not isinstance(data.get("plain_token"), str)
                    or not 1 <= len(data["plain_token"]) <= 1024
                ):
                    raise V2Error("invalid_challenge", "Invalid validation challenge.")
                nonce = data["plain_token"]
                if (
                    timestamp is None
                    and signature is None
                    and (
                        not nonce.isascii()
                        or any(not (c.isalnum() or c in "_-.") for c in nonce)
                    )
                ):
                    # Reject JSON so an unsigned challenge cannot sign a dispatch payload.
                    raise V2Error(
                        "invalid_challenge",
                        "Unsigned validation requires an opaque ASCII nonce.",
                    )
                self._timestamp(data.get("event_ts"))
                signed = self._key.sign(
                    (data["event_ts"] + data["plain_token"]).encode()
                ).hex()
                self.challenge_answered = True
                return {"plain_token": data["plain_token"], "signature": signed}, 200
            if envelope.payload["op"] != 0 or signed_body is None:
                raise V2Error(
                    "unsupported_opcode",
                    "Only dispatch and validation callbacks are supported.",
                )
            replay = hashlib.sha256(signed_body).digest()
            del signed_body
            if self.replays.contains(replay):
                self.last_authenticated = self.clock()
            else:
                await self._deliver(replay, replace(envelope, transport="webhook"))
            # QQ requires a separate response for interactions.
            return {"op": 12}, 200
        except asyncio.CancelledError:
            if self.stopped:
                return {"code": "service_stopped"}, 503
            raise
        except V2Error as exc:
            return {"code": exc.code}, exc.status
        except asyncio.TimeoutError:
            return {"code": "callback_timeout"}, 503
        except (ValueError, TypeError):
            return {"code": "invalid_callback"}, 400
        finally:
            self.active -= 1
            self.tasks.discard(task)

    async def _deliver(self, key: bytes, envelope: RawEnvelope) -> None:
        flight = self.in_flight.get(key)
        if flight is None:
            if len(self.in_flight) >= self.transport_config.webhook_max_concurrency:
                raise V2Error(
                    "callback_capacity",
                    "Too many callbacks are in flight.",
                    status=503,
                )
            task = asyncio.create_task(self._receive(key, envelope))
            flight = self.in_flight[key] = _Flight(task)
            task.add_done_callback(
                lambda done, flight=flight: self._task_done(key, flight)
            )
        waiter = asyncio.current_task()
        assert waiter is not None
        flight.waiter_tasks.add(waiter)
        try:
            # asyncio.wait isolates waiter cancellation and avoids duplicate shield reports on Python 3.14.
            await asyncio.wait({flight.task})
            flight.observed = True
            flight.task.result()
        finally:
            flight.waiter_tasks.discard(waiter)
            self._report_unhandled(flight)

    async def _receive(self, key: bytes, envelope: RawEnvelope) -> None:
        try:
            async with timeout(self.transport_config.handler_timeout):
                await self.ingress.accept(envelope)
            self.guard()
            if self.stopped:
                raise V2Error("service_stopped", "Webhook is stopped.", status=503)
            self.replays.add(key)
            self.last_authenticated = self.clock()
        finally:
            flight = self.in_flight.get(key)
            if flight is not None and flight.task is asyncio.current_task():
                del self.in_flight[key]

    def _task_done(self, key: bytes, flight: _Flight) -> None:
        task = flight.task
        if self.in_flight.get(key) is flight:
            del self.in_flight[key]
        if not task.cancelled():
            task.exception()
        self._report_unhandled(flight)

    def _report_unhandled(self, flight: _Flight) -> None:
        task = flight.task
        if (
            task.done()
            and not task.cancelled()
            and not flight.waiter_tasks
            and not flight.observed
        ):
            exc = task.exception()
            if exc is not None:
                flight.observed = True
                code = exc.code if isinstance(exc, V2Error) else type(exc).__name__
                logger.warning("Webhook delivery failed with no waiter: %s", code)

    def _other_tasks(self) -> set:
        current = asyncio.current_task()
        tasks = self.tasks | {flight.task for flight in self.in_flight.values()}
        tasks.discard(current)
        for flight in self.in_flight.values():
            if flight.task is current:
                tasks.difference_update(flight.waiter_tasks)
                break
        return tasks

    def close(self) -> None:
        """Reject new callbacks and cancel other running handlers."""
        if self.stopped:
            return
        self.stopped = True
        self._key = None
        self.replays.items.clear()
        for task in self._other_tasks():
            task.cancel()

    async def aclose(self) -> None:
        """Stop the Webhook and wait for cancelled callbacks to exit."""
        self.close()
        tasks = self._other_tasks()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
