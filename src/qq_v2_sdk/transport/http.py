"""Send QQ API requests and share Access Token refreshes across callers."""

import asyncio
import io
import json
import logging
import math
import ssl
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from importlib import import_module

import aiohttp

from .. import errors
from .._media_cache import MediaCache
from .._timeout import timeout
from .._upload import UploadPreparations
from ..diagnostics import (
    DiagnosticFailure,
    HTTPDiagnostics,
    bounded_increment,
    snapshot_failure,
)
from ..errors import (
    APIError,
    NetworkError,
    V2Error,
    ValidationError,
)
from ..media_types import MAX_DIRECT_FILE_BYTES, FilePart, _DirectFileBody
from ..protocol import (
    ACCESS_TOKEN_INVALID,
    SERVER_ERROR_CODE_MAX,
    SERVER_ERROR_CODE_MIN,
    RequestSpec,
    TransportIdentity,
    decode_response,
    extract_trace_id,
    openapi_base,
    validate_openapi_url,
)
from .config import TransportConfig

logger = logging.getLogger(__name__)

TOKEN_URL = "https://api.bot.qq.com/app/getAppAccessToken"
READ_METHODS = {"GET", "HEAD"}
retry_after_seconds = errors.retry_after_seconds


def _token_error(exc: V2Error, *, refresh: bool) -> V2Error:
    """Re-wrap a token failure with the delivery phase for the caller's request."""
    error_type = type(exc)
    if error_type.__init__ is not V2Error.__init__:
        error_type = V2Error
    return error_type(
        "token_refresh_failed" if refresh else exc.code,
        "QQ rejected the message authentication and token refresh failed."
        if refresh
        else str(exc),
        retcode=1400 if refresh else exc.retcode,
        status=exc.status,
        business_code=exc.business_code,
        trace_id=exc.trace_id,
        retry_after=exc.retry_after,
        phase="rejected" if refresh else "not_sent",
        http_status=exc.http_status,
        operation_id=exc.operation_id,
        details=exc.details,
    )


def resolve_ssl_context(ssl_context: ssl.SSLContext | None) -> ssl.SSLContext:
    """Use the supplied TLS context or load trust roots from certifi or the system."""
    if ssl_context is not None:
        return ssl_context
    try:
        certifi = import_module("certifi")
    except ModuleNotFoundError as exc:
        if exc.name != "certifi":
            raise
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


@dataclass(frozen=True)
class HTTPResult:
    """Pair the decoded QQ response with its HTTP status, trace ID and delivery phase."""

    data: object
    status: int
    trace_id: str | None
    phase: str = "response_received"


def retry_delay(
    value: str | float | None, attempt: int, *, wall: Callable[[], float] = time.time
) -> float | None:
    """Return the retry delay in seconds, or None if it exceeds five seconds."""
    if isinstance(value, str):
        try:
            delay = float(value)
        except ValueError:
            try:
                delay = parsedate_to_datetime(value).timestamp() - wall()
            except (ValueError, TypeError, AttributeError, OverflowError):
                delay = 0.25 * 2**attempt
    else:
        delay = 0.25 * 2**attempt if value is None else float(value)
    return max(0, delay) if math.isfinite(delay) and delay <= 5 else None


class HTTPTransport:
    """Manage an HTTP connection pool and Access Token for one bot.

    Concurrent callers share a single refresh unless a custom provider is configured.
    """

    def __init__(
        self,
        identity: TransportIdentity,
        secret: str,
        *,
        guard: Callable[[], None] = lambda: None,
        session_factory: Callable[[], aiohttp.ClientSession] | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        timeout: float = 10,
        max_attempts: int = 3,
        token_provider: Callable[..., Awaitable[str]] | None = None,
        ssl_context: ssl.SSLContext | None = None,
        transport_config: TransportConfig | None = None,
    ) -> None:
        """Configure the HTTP pool and authentication policy.

        Args:
            session_factory: Create a session that the transport will close.
            timeout: Limit each exchange in seconds, not the entire retry sequence.
            max_attempts: Limit attempts for reads and Access Token requests.
            token_provider: Accept `rejected` as a keyword and return a valid Access Token.
            ssl_context: Configure TLS when using the default session factory.
            transport_config: Set pool, concurrency and timeout limits for this instance.
        """
        self.ssl_context = ssl_context
        self.transport_config = transport_config or TransportConfig()
        self.identity, self._secret, self.guard = identity, secret, guard
        self.token_provider = token_provider
        self.clock, self.sleep = clock, sleep
        self.timeout, self.max_attempts = timeout, max_attempts
        self._factory = session_factory or self._make_session
        self.session = None
        self._upload_session = None
        self._token = ""
        self._expires = 0
        self._refresh = None
        self._active = set()
        self._upload_tasks = set()
        self._preparations = UploadPreparations(
            self.transport_config.upload_concurrency, self.transport_config.max_pending
        )
        capacity = self.transport_config.media_cache_capacity
        self._media_cache = (
            MediaCache(capacity, self.transport_config.max_pending, clock)
            if capacity
            else None
        )
        self._upload_slots = asyncio.Semaphore(self.transport_config.upload_concurrency)
        # Reserve pool capacity for WebSocket traffic and Access Token refreshes.
        self._slots = asyncio.Semaphore(self.transport_config.max_concurrency)
        self.closed = False
        self._closing = None
        self.last_outcome = "not_sent"

        self._request_count = 0
        self._retry_count = 0
        self._token_refresh_count = 0
        self._provider_refreshing = False
        self._last_error: DiagnosticFailure | None = None

    def _make_session(self):
        return aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=self.timeout),
            connector=aiohttp.TCPConnector(
                ssl=resolve_ssl_context(self.ssl_context),
                limit=self.transport_config.connector_limit,
            ),
            trust_env=False,
            cookie_jar=aiohttp.DummyCookieJar(),
            auto_decompress=False,
            proxy=self.transport_config.proxy,
        )

    def _get_upload_session(self) -> aiohttp.ClientSession:
        self.check()
        if self._upload_session is None:
            self._upload_session = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(
                    ssl=resolve_ssl_context(self.ssl_context),
                    limit=self.transport_config.connector_limit,
                ),
                cookie_jar=aiohttp.DummyCookieJar(),
                trust_env=False,
                timeout=aiohttp.ClientTimeout(total=30),
                proxy=self.transport_config.proxy,
            )
        return self._upload_session

    async def _put_upload_part(
        self, url: str, data: memoryview | aiohttp.payload.Payload
    ) -> None:
        """Upload one presigned part outside the shared request limits."""
        session = self._get_upload_session()
        task = asyncio.current_task()
        self._upload_tasks.add(task)
        try:
            async with self._upload_slots:
                self.check()
                async with session.put(
                    url, data=data, allow_redirects=False
                ) as response:
                    if not 200 <= response.status < 300:
                        raise APIError(
                            "upload_failed",
                            "Part upload failed.",
                            phase="result_unknown",
                            status=502,
                            http_status=response.status,
                        )
        except V2Error as exc:
            self._remember_failure(exc)
            raise
        except (asyncio.TimeoutError, aiohttp.ClientError, OSError):
            error = NetworkError(
                "upload_failed",
                "Part upload was interrupted.",
                phase="result_unknown",
                status=502,
            )
            self._remember_failure(error)
            raise error from None
        finally:
            self._upload_tasks.discard(task)

    def check(self) -> None:
        """Reject requests after shutdown or when the environment is unsupported."""
        try:
            if self.closed:
                raise V2Error(
                    "stale_generation", "Transport generation is closed.", status=409
                )
            self.guard()
            openapi_base(self.identity.robot.environment)
        except V2Error as exc:
            self._remember_failure(exc)
            raise

    def start(self) -> None:
        """Open the shared session on the running event loop if needed."""
        self.check()
        if self.session is None:
            self.session = self._factory()

    def _remember_failure(self, error: V2Error) -> None:
        self._last_error = snapshot_failure(
            error, forbidden=(self._secret, self._token)
        )

    def diagnostics(self) -> HTTPDiagnostics:
        """Return a synchronous snapshot without contacting QQ."""
        refresh = self._refresh
        return HTTPDiagnostics(
            closed=self.closed,
            active_requests=len(self._active),
            upload_tasks=len(self._upload_tasks),
            token_cached=bool(self._token),
            token_refreshing=self._provider_refreshing
            or (refresh is not None and not refresh.done()),
            request_count=self._request_count,
            retry_count=self._retry_count,
            token_refresh_count=self._token_refresh_count,
            last_error=self._last_error,
        )

    async def _exchange(
        self,
        method,
        url,
        *,
        headers=None,
        json_body=None,
        multipart=None,
        encoded_body: bytes | None = None,
    ):
        validate_openapi_url(url, self.identity.robot.environment)
        self.start()
        session = self.session
        if session is None:
            raise RuntimeError("The HTTP session factory returned no session.")
        # Redirects could forward QQ credentials to a different origin.
        kwargs = {
            "headers": {"Accept-Encoding": "identity", **(headers or {})},
            "allow_redirects": False,
        }
        if encoded_body is not None:
            kwargs["data"] = (
                io.BytesIO(encoded_body)
                if len(encoded_body) > 1024 * 1024
                else encoded_body
            )
            kwargs["headers"]["Content-Type"] = "application/json"
        elif json_body is not None:
            kwargs["json"] = json_body
        if multipart is not None:
            form = aiohttp.FormData()
            total = 0
            for key, value in multipart.items():
                if not isinstance(key, str) or not isinstance(
                    value, (str, bytes, FilePart)
                ):
                    raise ValidationError(
                        "invalid_request",
                        "Multipart fields must be text, bytes or owned media.",
                    )
                if isinstance(value, FilePart):
                    value.check()
                    if value.blob.closed:
                        raise ValidationError(
                            "invalid_media_handle",
                            "Multipart requires an open owned media resource.",
                        )
                    total += value.blob.size
                    form.add_field(key, value.payload(), filename=value.name)
                else:
                    total += len(value.encode() if isinstance(value, str) else value)
                    form.add_field(
                        key,
                        value,
                        **({"filename": key} if isinstance(value, bytes) else {}),
                    )
            limit = (
                20_000_000
                if any(isinstance(v, FilePart) for v in multipart.values())
                else 8 * 1024 * 1024
            )
            if total > limit:
                raise ValidationError(
                    "request_too_large",
                    "Multipart exceeds its bounded request size.",
                    status=413,
                )
            kwargs["data"] = form
        self.check()
        self.last_outcome = "result_unknown"
        try:
            async with (
                timeout(self.timeout),
                session.request(method, url, **kwargs) as response,
            ):
                body = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    body.extend(chunk)
                    if len(body) > 1024 * 1024:
                        safe = self._safe_headers(dict(response.headers))
                        raise APIError(
                            "response_too_large",
                            "QQ response exceeds 1 MiB.",
                            status=502,
                            phase="result_unknown",
                            http_status=response.status,
                            trace_id=safe.get("x-tps-trace-id"),
                            retry_after=safe.get("retry-after"),
                        )
                try:
                    self.check()
                except V2Error as exc:
                    safe = self._safe_headers(dict(response.headers))
                    raise V2Error(
                        exc.code,
                        str(exc),
                        status=exc.status,
                        phase="result_unknown",
                        http_status=response.status,
                        trace_id=safe.get("x-tps-trace-id"),
                    ) from None
                return response.status, bytes(body), dict(response.headers)
        except asyncio.CancelledError:
            raise
        except aiohttp.ClientConnectorError:
            self.last_outcome = "not_sent"
            raise NetworkError(
                "connect_failed",
                "QQ connection could not be established.",
                status=503,
                phase="not_sent",
            ) from None
        except (asyncio.TimeoutError, aiohttp.ClientError, OSError):
            raise NetworkError(
                "network_failure",
                "QQ request interrupted; a write may have reached QQ.",
                status=503,
                phase="result_unknown",
            ) from None

    def _safe_headers(self, headers):
        result = {}
        for name in ("x-tps-trace-id", "retry-after"):
            value = next((v for k, v in headers.items() if k.lower() == name), None)
            if (
                isinstance(value, str)
                and len(value) <= 128
                and all(32 <= ord(c) < 127 for c in value)
                and not any(s and s in value for s in (self._secret, self._token))
            ):
                result[name] = value
        return result

    async def _fetch_token(self):
        for attempt in range(self.max_attempts):
            self.check()
            try:
                status, body, headers = await self._exchange(
                    "POST",
                    TOKEN_URL,
                    json_body={
                        "appId": self.identity.robot.appid,
                        "clientSecret": self._secret,
                    },
                )
                data = decode_response(
                    status,
                    body,
                    self._safe_headers(headers),
                    phase="rejected",
                    path="/app/getAppAccessToken",
                )
                if (
                    not isinstance(data, dict)
                    or not isinstance(data.get("access_token"), str)
                    or not 1 <= len(data["access_token"]) <= 4096
                ):
                    raise APIError(
                        "invalid_token_response",
                        "QQ token response is incomplete.",
                        status=502,
                    )
                if (
                    any(not 33 <= ord(c) < 127 for c in data["access_token"])
                    or type(data.get("expires_in")) is bool
                ):
                    raise APIError(
                        "invalid_token_response",
                        "QQ returned an invalid token or expiry.",
                        status=502,
                    )
                duration = float(data.get("expires_in", 0))
                if not math.isfinite(duration) or not 1 <= duration <= 7200:
                    raise ValueError
                self.check()
                self._token = data["access_token"]
                self._expires = self.clock() + duration - min(60, duration * 0.1)
                return self._token
            except (ValueError, TypeError):
                error = APIError(
                    "invalid_token_response", "QQ token expiry is invalid.", status=502
                )
                self._remember_failure(error)
                raise error from None
            except V2Error as exc:
                retryable = (
                    exc.business_code == 100001
                    if exc.business_code is not None
                    else exc.code in {"connect_failed", "network_failure"}
                    or exc.status in {429, 500, 502, 503, 504}
                )
                self._remember_failure(exc)
                if not retryable or attempt + 1 >= self.max_attempts:
                    raise
                delay = retry_delay(exc.retry_after, attempt)
                if delay is None:
                    raise
                await self.sleep(delay)
                self._retry_count = bounded_increment(self._retry_count)
        raise AssertionError("unreachable")

    async def token(self, *, rejected: str | None = None) -> str:
        """Get an Access Token, refreshing the cached value if QQ rejected it."""
        self.check()
        if self.token_provider is not None:
            self._token_refresh_count = bounded_increment(self._token_refresh_count)
            self._provider_refreshing = True
            try:
                token = await self.token_provider(rejected=rejected)
                self.check()
                self._token = token
                return token
            except V2Error as exc:
                self._remember_failure(exc)
                raise
            finally:
                self._provider_refreshing = False
        if rejected is not None and self._token == rejected:
            self._expires = 0
        if self._token and self.clock() < self._expires:
            return self._token
        if self._refresh is None or self._refresh.done():
            self._refresh = asyncio.create_task(self._fetch_token(), name="qq-v2-token")
            self._token_refresh_count = bounded_increment(self._token_refresh_count)
            self._refresh.add_done_callback(
                lambda task: task.exception() if not task.cancelled() else None
            )
        token = await asyncio.shield(self._refresh)
        self.check()
        return token

    async def request(
        self, spec: RequestSpec, *, before_send: Callable[[], None] | None = None
    ) -> HTTPResult:
        """Send a request without automatically replaying an uncertain write.

        Only an explicit `40011027` business rejection allows one Access Token refresh and retry, even for writes.

        Args:
            before_send: Check caller state immediately before each API attempt.

        Raises:
            V2Error: Inspect `phase` to distinguish rejection from an unknown outcome.
        """
        self.check()
        if spec.environment != self.identity.robot.environment or spec.method not in {
            "GET",
            "HEAD",
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
        }:
            raise ValidationError(
                "invalid_request",
                "Request must use this instance's environment and a supported method.",
            )
        url = spec.url
        validate_openapi_url(url, self.identity.robot.environment)
        direct_upload = isinstance(spec.json_body, _DirectFileBody)
        encoded_body: bytes | None = None
        if spec.json_body is not None and not direct_upload:
            try:
                encoded_body = json.dumps(spec.json_body, allow_nan=False).encode()
                if len(encoded_body) > 1024 * 1024:
                    raise ValueError
            except (TypeError, ValueError):
                raise ValidationError(
                    "invalid_request",
                    "JSON must be finite and no larger than 1 MiB.",
                ) from None
        multipart = spec.multipart
        if multipart is not None:
            if not isinstance(multipart, dict):
                raise ValidationError(
                    "invalid_request", "Multipart requires a finite mapping."
                )
            multipart = multipart.copy()
        if len(self._active) >= self.transport_config.max_pending:
            raise V2Error(
                "request_capacity", "Too many outstanding QQ requests.", status=429
            )
        task = asyncio.current_task()
        self._active.add(task)
        request_phase = "not_sent"
        self._request_count = bounded_increment(self._request_count)
        try:
            async with timeout(self.timeout * 5), self._slots:
                if direct_upload:
                    limit = 1024 * 1024 + 4 * ((MAX_DIRECT_FILE_BYTES + 2) // 3)
                    try:
                        encoded_body = json.dumps(
                            spec.json_body, allow_nan=False
                        ).encode()
                        if len(encoded_body) > limit:
                            raise ValueError
                    except (TypeError, ValueError):
                        raise ValidationError(
                            "invalid_request",
                            "Direct file upload JSON exceeds its size limit.",
                        ) from None
                try:
                    token = await self.token()
                except V2Error as exc:
                    raise _token_error(exc, refresh=False) from None
                refreshed = False
                attempts = 0
                while True:
                    self.check()
                    try:
                        if before_send is not None:
                            before_send()
                        request_phase = "result_unknown"
                        status, body, headers = await self._exchange(
                            spec.method,
                            url,
                            headers={
                                "Authorization": f"QQBot {token}",
                                "X-Union-Appid": self.identity.robot.appid,
                            },
                            encoded_body=encoded_body,
                            multipart=multipart,
                        )
                        safe = self._safe_headers(headers)
                        phase = (
                            "result_unknown"
                            if status >= 500 or status == 408 or 200 <= status < 300
                            else "rejected"
                        )
                        forbidden = (self._secret, self._token)
                        data = decode_response(
                            status,
                            body,
                            safe,
                            phase=phase,
                            path=spec.path,
                            forbidden=forbidden,
                        )
                        self.last_outcome = "response_received"
                        return HTTPResult(
                            data,
                            status,
                            extract_trace_id(safe, data, forbidden=forbidden),
                        )
                    except V2Error as exc:
                        self._remember_failure(exc)
                        self.last_outcome = exc.phase
                        request_phase = exc.phase
                        if exc.business_code == ACCESS_TOKEN_INVALID and not refreshed:
                            request_phase = "rejected"
                            refreshed = True
                            try:
                                token = await self.token(rejected=token)
                            except V2Error as token_exc:
                                raise _token_error(token_exc, refresh=True) from None
                            continue
                        server_retry = (
                            exc.business_code is not None
                            and SERVER_ERROR_CODE_MIN
                            <= exc.business_code
                            < SERVER_ERROR_CODE_MAX
                        )
                        transport_retry = exc.business_code is None and (
                            exc.code in {"network_failure", "connect_failed"}
                            or exc.status in {500, 502, 503, 504}
                        )
                        retryable = server_retry or transport_retry
                        attempts += 1
                        if (
                            spec.method not in READ_METHODS
                            or not retryable
                            or attempts >= self.max_attempts
                        ):
                            if (
                                exc.http_status is not None
                                or exc.business_code is not None
                                or exc.trace_id is not None
                            ):
                                logger.warning(
                                    f"QQ V2 OpenAPI failed: method={spec.method} path={spec.path} code={exc.code} "
                                    f"http={exc.http_status} business_code={exc.business_code} phase={exc.phase} trace_id={exc.trace_id}"
                                )
                            raise
                        delay = retry_delay(exc.retry_after, attempts - 1)
                        if delay is None:
                            if (
                                exc.http_status is not None
                                or exc.business_code is not None
                                or exc.trace_id is not None
                            ):
                                logger.warning(
                                    f"QQ V2 OpenAPI failed: method={spec.method} path={spec.path} code={exc.code} "
                                    f"http={exc.http_status} business_code={exc.business_code} phase={exc.phase} trace_id={exc.trace_id}"
                                )
                            raise
                        await self.sleep(delay)
                        self._retry_count = bounded_increment(self._retry_count)
        except asyncio.CancelledError as exc:
            vars(exc)["phase"] = request_phase
            raise
        except asyncio.TimeoutError:
            error = NetworkError(
                "request_deadline",
                "QQ request deadline exceeded.",
                status=504,
                phase=request_phase,
            )
            self._remember_failure(error)
            raise error from None
        finally:
            self._active.discard(task)

    async def close(self) -> None:
        """Cancel pending requests, clear credentials and close the HTTP pool."""
        if self._closing is None or (
            self._closing.done()
            and (self._closing.cancelled() or self._closing.exception() is not None)
        ):
            self.closed = True
            self._closing = asyncio.create_task(
                self._close_owned(asyncio.current_task()), name="qq-v2-http-close"
            )
            self._closing.add_done_callback(
                lambda task: task.exception() if not task.cancelled() else None
            )
        try:
            await asyncio.shield(self._closing)
        except V2Error as exc:
            self._remember_failure(exc)
            raise

    async def _close_owned(self, caller):
        tasks = self._active | self._upload_tasks
        tasks.update(self._preparations.close())
        if self._media_cache is not None:
            tasks.update(self._media_cache.close())
        if self._refresh is not None:
            tasks.add(self._refresh)
        tasks.discard(caller)
        pending = set()
        for task in tasks:
            task.cancel()
        # Cancelling the caller cannot stop a file operation already running in a thread.
        tasks.update(self._preparations.running)
        try:
            if tasks:
                done, pending = await asyncio.wait(tasks, timeout=1)
                for task in done:
                    if not task.cancelled():
                        task.exception()
        finally:
            self._token = self._secret = ""
            self._expires = 0
            self._refresh = None
            try:
                await self._close_session(self.session)
            finally:
                await self._close_session(self._upload_session)
        if any(not task.done() for task in pending):
            raise V2Error(
                "http_cleanup_incomplete",
                "Some HTTP callers or file operations did not stop within the deadline.",
                status=503,
            )

    @staticmethod
    async def _close_session(session: aiohttp.ClientSession | None) -> None:
        """Close one session within the cleanup deadline."""
        if session is None or session.closed:
            return
        try:
            async with timeout(1):
                await session.close()
        except asyncio.TimeoutError:
            raise V2Error(
                "http_cleanup_timeout",
                "HTTP session close deadline exceeded.",
                status=503,
            ) from None
