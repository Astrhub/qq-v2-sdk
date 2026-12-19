"""Allocate increasing message sequence numbers for passive replies."""

import asyncio
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Protocol

from .errors import V2Error, ValidationError
from .identifiers import text_id
from .protocol import RobotKey

_SEQUENCE_TTL = 3600.0
MAX_SEQUENCE = 2**31 - 1


class ReplySequenceStore(Protocol):
    """Reserve the next sequence number for one reply source."""

    async def reserve(
        self,
        robot: RobotKey,
        msg_id: str,
        *,
        msg_seq: int | None = None,
    ) -> int:
        """Return the sequence number to send, raising before any request is made."""
        raise NotImplementedError


class ReplySequencer:
    """Track reply sequence numbers in memory with a fixed source lifetime.

    Args:
        capacity: Maximum number of distinct reply sources kept at once.
        clock: Monotonic clock used to expire sources one hour after reservation.
    """

    def __init__(
        self,
        *,
        capacity: int = 32_768,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if type(capacity) is not int or capacity <= 0:
            raise ValueError("capacity must be a positive integer")
        self._capacity = capacity
        self._clock = clock
        self._slots: OrderedDict[tuple[RobotKey, str], tuple[float, int]] = (
            OrderedDict()
        )

    def __len__(self) -> int:
        """Report the number of tracked reply sources for capacity diagnostics."""
        return len(self._slots)

    async def reserve(
        self,
        robot: RobotKey,
        msg_id: str,
        *,
        msg_seq: int | None = None,
    ) -> int:
        """Return the next sequence number for a reply source.

        The first reservation fixes an hour-long window for the source. Later
        reservations advance the stored number without refreshing that window.
        """
        text_id(msg_id)
        if msg_seq is not None and (
            type(msg_seq) is not int or not 1 <= msg_seq <= MAX_SEQUENCE
        ):
            raise ValidationError(
                "invalid_sequence", "msg_seq must be a positive integer."
            )
        now = self._clock()
        key = (robot, msg_id)
        self._expire(now)
        entry = self._slots.get(key)
        if entry is None:
            if len(self._slots) >= self._capacity:
                raise V2Error(
                    "reply_capacity",
                    "All reply slots are in use.",
                    status=429,
                    phase="not_sent",
                )
            expires_at, last = now + _SEQUENCE_TTL, 0
        else:
            expires_at, last = entry

        sequence = last + 1 if msg_seq is None else msg_seq
        if sequence > MAX_SEQUENCE:
            raise ValidationError("invalid_sequence", "No reply numbers remain.")
        if sequence <= last:
            raise ValidationError(
                "sequence_conflict", "msg_seq must exceed the last reserved number."
            )
        self._slots[key] = (expires_at, sequence)
        return sequence

    def _expire(self, now: float) -> None:
        while self._slots:
            oldest_key = next(iter(self._slots))
            expires_at, _ = self._slots[oldest_key]
            if expires_at > now:
                break
            del self._slots[oldest_key]


def _write_not_applied(exc: BaseException) -> bool:
    """Allow manual retry only when the transport ruled out a successful write."""
    if not isinstance(exc, (V2Error, asyncio.CancelledError)):
        return False
    return getattr(exc, "phase", None) in ("not_sent", "rejected")


_INTERACTION_ACK_TTL = 300.0


class _InteractionAcks:
    """Bound local records of interaction callback acknowledgements.

    Completed identifiers stay recorded for five minutes; each QQAPI view shares
    one instance so pending and unknown outcomes remain visible.
    """

    def __init__(
        self,
        *,
        capacity: int = 32_768,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if type(capacity) is not int or capacity <= 0:
            raise ValueError("capacity must be a positive integer")
        self._capacity = capacity
        self._clock = clock
        self._pending: set[str] = set()
        self._completed: OrderedDict[str, tuple[float, int | None]] = OrderedDict()

    def _expire(self, now: float) -> None:
        while self._completed:
            oldest = next(iter(self._completed))
            expires_at, _ = self._completed[oldest]
            if expires_at > now:
                break
            del self._completed[oldest]

    @contextmanager
    def claim(
        self, interaction_id: str, code: int, operation_id: str | None
    ) -> Iterator[bool]:
        """Yield whether the caller should send this acknowledgement."""
        if interaction_id in self._pending:
            raise V2Error(
                "interaction_in_progress",
                "An acknowledgement for this interaction is already in flight.",
                status=503,
                operation_id=operation_id,
            )
        self._expire(self._clock())
        entry = self._completed.get(interaction_id)
        if entry is not None:
            _, result = entry
            if result is None:
                raise V2Error(
                    "interaction_ack_unknown",
                    "A previous acknowledgement outcome is unknown.",
                    status=502,
                    phase="result_unknown",
                    operation_id=operation_id,
                )
            if result == code:
                yield False
                return
            raise V2Error(
                "interaction_conflict",
                "This interaction was already acknowledged with a different code.",
                status=409,
                operation_id=operation_id,
            )
        if len(self._pending) + len(self._completed) >= self._capacity:
            raise V2Error(
                "interaction_capacity",
                "All interaction acknowledgement records are in use.",
                status=503,
                operation_id=operation_id,
            )
        self._pending.add(interaction_id)
        try:
            yield True
        except BaseException as exc:
            if not _write_not_applied(exc):
                self._record(interaction_id, None)
            raise
        else:
            self._record(interaction_id, code)
        finally:
            self._pending.discard(interaction_id)

    def _record(self, interaction_id: str, code: int | None) -> None:
        self._completed[interaction_id] = (self._clock() + _INTERACTION_ACK_TTL, code)
