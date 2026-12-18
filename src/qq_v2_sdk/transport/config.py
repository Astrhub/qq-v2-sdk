"""Configure per-instance transport capacity, concurrency and timeouts."""

import math
from dataclasses import dataclass


def _positive_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer.")
    return value


def _positive_seconds(value: object, name: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError(f"{name} must be a finite positive number of seconds.")
    return float(value)


@dataclass(frozen=True, slots=True, kw_only=True)
class TransportConfig:
    """Set HTTP and Webhook capacity, concurrency and timeouts for one instance.

    Raises:
        ValueError: A count is not a positive integer, or a timeout is not a finite
            positive number of seconds.
    """

    max_concurrency: int = 6
    connector_limit: int = 8
    max_pending: int = 32
    webhook_max_concurrency: int = 16
    body_timeout: float = 5.0
    handler_timeout: float = 5.0

    def __post_init__(self) -> None:
        counts = (
            "max_concurrency",
            "connector_limit",
            "max_pending",
            "webhook_max_concurrency",
        )
        for name in counts:
            _positive_int(getattr(self, name), name)
        for name in ("body_timeout", "handler_timeout"):
            _positive_seconds(getattr(self, name), name)
        if self.connector_limit <= self.max_concurrency:
            raise ValueError("connector_limit must exceed max_concurrency.")
        if self.max_pending < self.max_concurrency:
            raise ValueError("max_pending must be at least max_concurrency.")
