"""Configure per-instance transport capacity, concurrency and timeouts."""

import math
from dataclasses import dataclass, field
from urllib.parse import urlsplit

_PROXY_ERROR = "proxy must be an absolute http or https URL."


def _positive_int(value: object, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer.")


def _validate_proxy(value: object) -> None:
    if value is None:
        return
    if not isinstance(value, str) or not value:
        raise ValueError(_PROXY_ERROR)
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise ValueError(_PROXY_ERROR) from None
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or any(c.isspace() or ord(c) < 32 for c in value)
    ):
        raise ValueError(_PROXY_ERROR)
    if port is not None and not 1 <= port <= 65535:
        raise ValueError(_PROXY_ERROR)


def _positive_seconds(value: object, name: str) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError(f"{name} must be a finite positive number of seconds.")


@dataclass(frozen=True, slots=True, kw_only=True)
class TransportConfig:
    """Set transport capacity, concurrency and timeouts for one instance.

    Raises:
        ValueError: A count is invalid, or a timeout is not a finite
            positive number of seconds, or the proxy URL is invalid.
    """

    max_concurrency: int = 6
    connector_limit: int = 8
    max_pending: int = 32
    gateway_queue_size: int = 64
    webhook_max_concurrency: int = 16
    upload_concurrency: int = 3
    media_cache_capacity: int = 0
    body_timeout: float = 5.0
    handler_timeout: float = 5.0
    proxy: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        counts = (
            "max_concurrency",
            "connector_limit",
            "max_pending",
            "gateway_queue_size",
            "webhook_max_concurrency",
            "upload_concurrency",
        )
        for name in counts:
            _positive_int(getattr(self, name), name)
        for name in ("body_timeout", "handler_timeout"):
            _positive_seconds(getattr(self, name), name)
        capacity = self.media_cache_capacity
        if type(capacity) is not int or capacity < 0:
            raise ValueError("media_cache_capacity must be a nonnegative integer.")
        _validate_proxy(self.proxy)
        if self.connector_limit <= self.max_concurrency:
            raise ValueError("connector_limit must exceed max_concurrency.")
        if self.max_pending < self.max_concurrency:
            raise ValueError("max_pending must be at least max_concurrency.")
