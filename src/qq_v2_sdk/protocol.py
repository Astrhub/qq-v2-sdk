"""Parse QQ events, build API requests and interpret responses."""

import json
import time
from collections import OrderedDict
from dataclasses import dataclass
from urllib.parse import quote, urlencode, urlsplit

from .errors import (
    APIError,
    AuthError,
    BadRequestError,
    ForbiddenError,
    NotFoundError,
    PassiveReplyError,
    RateLimitError,
    ServerError,
    V2Error,
    ValidationError,
    WakeupError,
)
from .identifiers import text_id


@dataclass(frozen=True)
class RobotKey:
    """Identify a bot by application ID and environment."""

    appid: str
    environment: str = "production"

    def __post_init__(self):
        text_id(self.appid)
        if self.environment not in ("production", "sandbox"):
            raise ValidationError("invalid_environment", "Use production or sandbox.")


@dataclass(frozen=True)
class TransportIdentity:
    """Bind a bot to its WebSocket intents and shard assignment."""

    robot: RobotKey
    intents: int = 0
    shard: tuple[int, int] = (0, 1)
    shard_mode: str = "manual"

    def __post_init__(self):
        if type(self.intents) is not int or not 0 <= self.intents < 2**32:
            raise ValidationError("invalid_intents", "Expected a uint32 intents mask.")
        if self.shard_mode not in ("manual", "auto"):
            raise ValidationError("invalid_shard", "Shard mode must be auto or manual.")
        if (
            not isinstance(self.shard, tuple)
            or len(self.shard) != 2
            or any(type(n) is not int for n in self.shard)
            or not 0 <= self.shard[0] < self.shard[1] <= 1024
            or self.shard_mode == "auto"
            and self.shard != (0, 1)
        ):
            raise ValidationError(
                "invalid_shard",
                "Only manual mode accepts a shard pair with count up to 1024.",
            )


@dataclass(frozen=True)
class RawEnvelope:
    """Preserve the QQ payload and the connection details at receipt.

    Use `message_id` for message replies and `event_id` for event replies.
    """

    payload: dict
    received_at: float
    transport: str | None = None
    shard: tuple[int, int] | None = None
    session_id: str | None = None
    generation: str | None = None

    @classmethod
    def parse(cls, raw: bytes, *, now=None):
        """Decode a QQ envelope of at most 1 MiB and validate its header fields."""
        if len(raw) > 1024 * 1024:
            raise V2Error("event_too_large", "Event exceeds 1 MiB.")
        try:
            payload = json.loads(raw)
            if not isinstance(payload, dict) or type(payload.get("op")) is not int:
                raise ValueError
            if payload.get("id") is not None:
                text_id(payload["id"])
            if payload.get("s") is not None and type(payload["s"]) is not int:
                raise ValueError
            if payload.get("t") is not None and not isinstance(payload["t"], str):
                raise ValueError
        except (ValueError, UnicodeError, RecursionError) as exc:
            raise V2Error("invalid_event", "Invalid QQ event envelope.") from exc
        return cls(payload, time.time() if now is None else now)

    @property
    def event_id(self):
        """Return the outer event ID when QQ supplies one."""
        return self.payload.get("id")

    @property
    def message_id(self):
        """Return the message ID from the body of a recognized chat event."""
        data = self.payload.get("d")
        return (
            data.get("id")
            if isinstance(data, dict) and self.payload.get("t") in CHAT_EVENTS
            else None
        )


CHAT_EVENTS = {
    "GROUP_AT_MESSAGE_CREATE": ("member_openid", "group", "member_openid"),
    "GROUP_MESSAGE_CREATE": ("member_openid", "group", "member_openid"),
    "C2C_MESSAGE_CREATE": ("user_openid", "c2c", "user_openid"),
    "AT_MESSAGE_CREATE": ("channel_user_id", "channel", "id"),
    "MESSAGE_CREATE": ("channel_user_id", "channel", "id"),
    "DIRECT_MESSAGE_CREATE": ("channel_user_id", "dm", "id"),
}


class ExpiringSet:
    """Track recently seen keys within a fixed capacity and lifetime."""

    def __init__(self, *, capacity=4096, ttl=300, clock=time.monotonic):
        if capacity < 1 or ttl <= 0:
            raise ValueError("capacity and ttl must be positive")
        self.capacity, self.ttl, self.clock = capacity, ttl, clock
        self.items = OrderedDict()

    def contains(self, key):
        """Check whether a key is still within its lifetime."""
        expiry = self.items.get(key)
        if expiry is None:
            return False
        if expiry <= self.clock():
            del self.items[key]
            return False
        return True

    def add(self, key):
        """Refresh a key and evict the oldest entry if capacity is exceeded."""
        self.items[key] = self.clock() + self.ttl
        self.items.move_to_end(key)
        while len(self.items) > self.capacity:
            self.items.popitem(last=False)


def avatar_url(robot: RobotKey, openid: str, size=100):
    """Build an avatar URL for a bot-scoped OpenID at size 0, 100, 140 or 640."""
    text_id(openid)
    if type(size) is not int or size not in (0, 100, 140, 640):
        raise ValidationError("invalid_size", "Avatar size must be 0, 100, 140 or 640.")
    return f"https://q.qlogo.cn/qqapp/{quote(robot.appid, safe='')}/{quote(openid, safe='')}/{size}"


OPENAPI_BASE = "https://api.bot.qq.com"


def openapi_base(environment):
    """Return the QQ API origin or reject unsupported sandbox routing."""
    if environment == "sandbox":
        raise V2Error(
            "unsupported_environment",
            "This SDK does not support the sandbox environment, so no request is sent.",
            status=501,
        )
    if environment != "production":
        raise ValidationError("invalid_environment", "Unknown QQ environment.")
    return OPENAPI_BASE


def validate_openapi_url(url, environment):
    """Restrict authenticated requests to the QQ HTTPS origin."""
    base = urlsplit(openapi_base(environment))
    try:
        target = urlsplit(url)
        if (
            target.scheme != "https"
            or target.hostname != base.hostname
            or target.port not in (None, 443)
            or target.username is not None
            or target.password is not None
            or target.fragment
            or "\\" in url
            or any(ord(c) <= 32 for c in url)
        ):
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise ValidationError(
            "invalid_request", "Only the documented QQ HTTPS origin is allowed."
        ) from None


@dataclass(frozen=True)
class RequestSpec:
    """Describe one QQ API request relative to its environment.

    Pass query parameters separately and choose either JSON or multipart data.
    """

    environment: str
    method: str
    path: str
    params: dict | None = None
    json_body: object = None
    multipart: object = None

    @property
    def url(self):
        """Build the request URL after validating the path and body options."""
        base = openapi_base(self.environment)
        if (
            not isinstance(self.path, str)
            or not self.path.startswith("/")
            or self.path.startswith("//")
            or any(x in self.path for x in "?#\\\r\n")
        ):
            raise ValidationError(
                "invalid_request", "Only instance-local QQ API paths are allowed."
            )
        if self.json_body is not None and self.multipart is not None:
            raise ValidationError(
                "invalid_request", "JSON and multipart are mutually exclusive."
            )
        query = urlencode(self.params or {}, doseq=True)
        url = base + self.path + ("?" + query if query else "")
        validate_openapi_url(url, self.environment)
        return url


RATE_LIMIT_CODES = {
    20028,
    304045,
    304049,
    304050,
    304052,
    503004,
    610012,
    610013,
    620006,
    1100100,
    1100308,
    40034100,
}
ACCESS_TOKEN_INVALID = 40011027
SERVER_ERROR_CODE_MIN = 50_000_000
SERVER_ERROR_CODE_MAX = 60_000_000
PASSIVE_REPLY_CODES = {
    304027,
    304103,
    40034024,
    40034025,
    40034005,
    40034026,
    40034027,
    40034128,
}
WAKEUP_CODES = {40034122, 40034123}
AUTH_CODES = {11241, 11243, 11251, 11261, 11275}
PERMISSION_CODES = {
    11253,
    11254,
    11264,
    11265,
    11274,
    11282,
    40034105,
    40034127,
}


def extract_trace_id(headers: dict, data=None, *, forbidden=()):
    """Prefer the trace header and fall back to a checked response field."""
    candidate = headers.get("x-tps-trace-id")
    if not candidate and isinstance(data, dict):
        raw = data.get("trace_id")
        if (
            isinstance(raw, str)
            and 1 <= len(raw) <= 128
            and all(32 <= ord(c) < 127 for c in raw)
            and not any(s and s in raw for s in forbidden)
        ):
            candidate = raw
    return candidate


def _error_class(
    status: int,
    code: int | None,
    path: str | None,
    *,
    is_stream: bool,
    legacy_rate: bool,
) -> type[APIError]:
    """Pick the exception type for an HTTP or QQ business rejection."""
    if code in PASSIVE_REPLY_CODES:
        return PassiveReplyError
    if code in WAKEUP_CODES:
        return WakeupError
    if code == ACCESS_TOKEN_INVALID:
        return AuthError
    if code is not None and SERVER_ERROR_CODE_MIN <= code < SERVER_ERROR_CODE_MAX:
        return ServerError
    token_path = path == "/app/getAppAccessToken"
    if legacy_rate or (token_path and code == 100001):
        return RateLimitError
    if token_path and code in (100007, 100016):
        return AuthError
    if code in AUTH_CODES:
        return AuthError
    if code in PERMISSION_CODES:
        return ForbiddenError
    if code == 12002:
        return BadRequestError
    if code == 50001 and is_stream:
        return ServerError
    if status == 401:
        return AuthError
    if status == 403:
        return ForbiddenError
    if status == 404:
        return NotFoundError
    if 400 <= status < 500:
        return BadRequestError
    if 500 <= status < 600:
        return ServerError
    return APIError


def decode_response(
    status: int,
    body: bytes,
    headers: dict,
    *,
    phase="response_received",
    path=None,
    forbidden=(),
):
    """Decode the QQ response and surface HTTP or business errors.

    A nonzero QQ business code signals rejection even when HTTP reports success.
    """
    headers = {k.lower(): v for k, v in headers.items()}
    try:
        data = json.loads(body) if body else None
    except (ValueError, UnicodeError, RecursionError):
        data = None
        if 200 <= status < 300:
            raise APIError(
                "invalid_response",
                "QQ returned non-JSON content.",
                status=502,
                phase=phase,
                http_status=status,
                trace_id=headers.get("x-tps-trace-id"),
                retry_after=headers.get("retry-after"),
            )
    trace_id = extract_trace_id(headers, data, forbidden=forbidden)
    code = (
        (data.get("code") if "code" in data else data.get("err_code"))
        if isinstance(data, dict)
        else None
    )
    if code is not None and type(code) is not int:
        raise APIError(
            "invalid_response",
            "QQ business code is not an integer.",
            status=502,
            phase=phase,
            http_status=status,
            trace_id=trace_id,
            retry_after=headers.get("retry-after"),
        )
    if not 200 <= status < 300 or code not in (None, 0):
        if code not in (None, 0):
            phase = "rejected"
        is_stream = (
            isinstance(path, str)
            and path.startswith("/v2/users/")
            and path.endswith("/stream_messages")
        )
        # Keep legacy error fields independent of the exception class for Token code 100001.
        legacy_rate = (
            status == 429 or code in RATE_LIMIT_CODES or (code == 50002 and is_stream)
        )
        error_class = _error_class(
            status, code, path, is_stream=is_stream, legacy_rate=legacy_rate
        )
        if code == 40034122:
            error_code, message = (
                "wakeup_quota_exhausted",
                "QQ rejected the wakeup message because its quota is exhausted.",
            )
        elif code == 40034123:
            error_code, message = (
                "wakeup_unsupported",
                "QQ does not support wakeup messages.",
            )
        elif code == 40034128:
            error_code, message = (
                "passive_quota_exhausted",
                "QQ rejected the passive reply time or count.",
            )
        elif legacy_rate:
            error_code, message = "qq_rate_limited", "QQ rate limited the request."
        else:
            error_code = "qq_api_error"
            # Keep unknown QQ codes searchable without exposing the response body.
            message = (
                "QQ API rejected the request."
                if code is None
                else f"QQ API rejected the request (business code {code})."
            )
        error_status = status if status >= 400 else 502
        if error_code != "qq_api_error":
            error_status = 429
        raise error_class(
            error_code,
            message,
            status=error_status,
            business_code=code,
            trace_id=trace_id,
            retry_after=headers.get("retry-after"),
            phase=phase,
            http_status=status,
        )
    return data
